"""Serialized 1-at-a-time evaluation queue (safe for Render 512 MB RAM) with live ETA and Peer Defect replay."""

from __future__ import annotations

import gc
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure bundled live_poll/evaluator is importable whether run from repo root or live_poll/
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from cache_onnx import ensure_onnx_cached, is_cached as onnx_is_cached
from evaluator.batch_grade import evaluate_submission
from evaluator.defect_verifier import verify_peer_defects
from evaluator.groq_pool import GroqKeyPool
from evaluator.repo_loader import load_submission
from submissions_store import SubmissionsStore

VAULT_PATH = _THIS_DIR / "evaluator" / "hidden_cases.enc"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_TEMP_PREFIXES = ("vap_eval_", "rag_probe_", "agent_probe_", "fault_probe_", "live_probe_", "vap_pyt_", "vap_site_")


def _cleanup_stale_temp_dirs() -> int:
    """Remove orphan temp folders left in /tmp after prior OOM kills or restarts."""
    tmp_root = Path(tempfile.gettempdir())
    removed = 0
    try:
        for entry in tmp_root.iterdir():
            if entry.is_dir() and entry.name.startswith(_TEMP_PREFIXES):
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
    except Exception:
        pass
    return removed


class EvaluationQueueRunner:
    """Serialize all repo evaluations through 1 worker thread to keep RAM <= 512 MB and show live ETA."""

    def __init__(
        self,
        store: SubmissionsStore,
        *,
        vault_key: str | None = None,
        use_llm_judge: bool | None = None,
        run_live_probe: bool | None = None,
        allow_reference: bool = False,
        eval_fn: Any = None,
    ) -> None:
        self.store = store
        self.vault_key = vault_key if vault_key is not None else os.environ.get("EVAL_SECRET_KEY", "")
        self.pool = GroqKeyPool()
        self.use_llm_judge = self.pool.has_keys() if use_llm_judge is None else use_llm_judge
        self.run_live_probe = self.pool.has_keys() if run_live_probe is None else run_live_probe
        self.allow_reference = allow_reference
        self._eval_fn = eval_fn

        self._queue: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._exec_lock = threading.Lock()  # Hard mutex: NEVER >1 ChromaDB/Python eval subprocess at once!
        self._pending_ids: list[str] = []
        self._active_id: str | None = None
        self._requeue_after_active: set[str] = set()
        self._durations: list[float] = [18.0]  # rolling average seconds per repo
        self._stop_event = threading.Event()

        cleaned = _cleanup_stale_temp_dirs()
        if cleaned:
            print(f"[EVAL] Cleaned {cleaned} orphan temp dir(s) on startup", flush=True)
        self._recover_interrupted()

        self._worker = threading.Thread(target=self._run_loop, name="vap-eval-worker", daemon=True)
        self._worker.start()

    def _safe_update(self, sid: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        """Persist submission status with retries so transient Postgres blips never kill the worker."""
        for attempt in range(3):
            try:
                return self.store.update_submission_result(sid, updates)
            except Exception as exc:
                print(f"[EVAL] WARN store update failed for {sid} (try {attempt + 1}/3): {type(exc).__name__}: {exc}", flush=True)
                time.sleep(0.5 * (attempt + 1))
        return None

    def _recover_interrupted(self) -> None:
        """Re-enqueue queued/evaluating rows after server restart while breaking OOM poison-pill loops."""
        rows = sorted(self.store.list_leaderboard(), key=lambda r: str(r.get("submitted_at", "")))
        recovered = 0
        aborted = 0
        for rec in rows:
            sid = rec.get("submission_id", "")
            status = rec.get("status", "")
            if not sid:
                continue
            if self.store.eval_paused and status in ("evaluating", "queued"):
                self._safe_update(
                    sid,
                    {
                        "status": "collected",
                        "status_message": "Upload saved! Live grading paused on 512 MB tier — ready for local batch sync.",
                        "eval_attempts": 0,
                    },
                )
                recovered += 1
                continue
            if status == "evaluating":
                attempts = int(rec.get("eval_attempts", 0))
                if attempts >= 2:
                    msg = (
                        "Aborted after repeated container restarts (Render 512 MB RAM limit). "
                        "Use the local batch clone script on /logs to grade locally, or click Regrade."
                    )
                    logs = list(rec.get("failure_logs", []))
                    logs.append({
                        "stage": "runner",
                        "check": "oom_guard",
                        "detail": f"Interrupted {attempts} times mid-evaluation (Render container restart / OOM).",
                    })
                    self._safe_update(
                        sid,
                        {
                            "status": "failed",
                            "status_message": "Aborted after repeated restarts (memory limit)",
                            "total_score": 0,
                            "grade": "FAIL",
                            "deductions": [msg],
                            "failure_logs": logs,
                            "evaluated_at": _utc_now(),
                        },
                    )
                    aborted += 1
                    print(f"[EVAL] OOM-GUARD marked {sid} ({rec.get('usn')}) failed after {attempts} interrupted attempts", flush=True)
                else:
                    self._safe_update(sid, {"status": "queued", "status_message": "Recovered after server restart; re-queued"})
                    self.enqueue(sid)
                    recovered += 1
            elif status == "queued":
                self.enqueue(sid)
                recovered += 1
        if recovered or aborted:
            print(f"[EVAL] Startup recovery: re-queued={recovered}, aborted_oom_loop={aborted}", flush=True)

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait("__STOP__")
        except Exception:
            pass

    @property
    def avg_seconds(self) -> float:
        with self._lock:
            return round(sum(self._durations[-8:]) / max(1, len(self._durations[-8:])), 1)

    def queue_info(self, submission_id: str) -> dict[str, Any]:
        with self._lock:
            avg = sum(self._durations[-8:]) / max(1, len(self._durations[-8:]))
            if self._active_id == submission_id:
                return {"queue_position": 0, "queue_length": len(self._pending_ids) + 1, "eta_seconds": max(5, int(avg * 0.6))}
            if submission_id in self._pending_ids:
                pos = self._pending_ids.index(submission_id) + 1
                offset = 1 if self._active_id else 0
                return {
                    "queue_position": pos,
                    "queue_length": len(self._pending_ids) + offset,
                    "eta_seconds": max(10, int((pos + offset) * avg)),
                }
            return {"queue_position": 0, "queue_length": len(self._pending_ids) + (1 if self._active_id else 0), "eta_seconds": 0}

    @property
    def queue_length(self) -> int:
        with self._lock:
            return len(self._pending_ids) + (1 if self._active_id else 0)

    def enqueue(self, submission_id: str, *, force: bool = False) -> dict[str, Any]:
        if self.store.eval_paused and not force:
            self._safe_update(
                submission_id,
                {
                    "status": "collected",
                    "status_message": "Upload saved! Live grading is paused — instructor will grade in batch.",
                },
            )
            return {"queue_position": 0, "queue_length": self.queue_length, "eta_seconds": 0}
        with self._lock:
            if submission_id == self._active_id:
                self._requeue_after_active.add(submission_id)
            elif submission_id not in self._pending_ids:
                self._pending_ids.append(submission_id)
                self._queue.put(submission_id)
        return self.queue_info(submission_id)

    def resume_collected(self) -> int:
        """Re-enqueue all collected/queued submissions in chronological FIFO order when grading resumes."""
        rows = sorted(self.store.list_leaderboard(), key=lambda r: str(r.get("submitted_at", "")))
        count = 0
        for rec in rows:
            sid = rec.get("submission_id", "")
            if sid and rec.get("status") in ("collected", "queued"):
                self._safe_update(sid, {"status": "queued", "status_message": "Queued for automated evaluation"})
                self.enqueue(sid, force=True)
                count += 1
        return count

    def remove_pending(self, submission_id: str) -> None:
        with self._lock:
            if submission_id in self._pending_ids:
                self._pending_ids.remove(submission_id)
            self._requeue_after_active.discard(submission_id)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                sid = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if sid == "__STOP__":
                break

            with self._lock:
                if sid in self._pending_ids:
                    self._pending_ids.remove(sid)
                self._active_id = sid

            t0 = time.perf_counter()
            try:
                if self.store.eval_paused:
                    self._safe_update(
                        sid,
                        {
                            "status": "collected",
                            "status_message": "Upload saved! Live grading is paused — instructor will grade in batch.",
                        },
                    )
                else:
                    with self._exec_lock:
                        self._ensure_onnx_once()
                        self._process_one(sid)
            except Exception as exc:
                print(f"[EVAL] UNHANDLED worker error for {sid}: {type(exc).__name__}: {exc}", flush=True)
                traceback.print_exc()
            finally:
                elapsed = max(2.0, time.perf_counter() - t0)
                with self._lock:
                    self._active_id = None
                    self._durations.append(elapsed)
                    if len(self._durations) > 20:
                        self._durations = self._durations[-20:]
                    if sid in self._requeue_after_active:
                        self._requeue_after_active.discard(sid)
                        if sid not in self._pending_ids and not self._stop_event.is_set():
                            self._pending_ids.append(sid)
                            self._queue.put(sid)
                gc.collect()
                time.sleep(0.4)  # Give Linux kernel time to reclaim child pages before next queued repo
                self._queue.task_done()

    def _ensure_onnx_once(self) -> None:
        """Ensure all-MiniLM-L6-v2 is extracted once into .onnx_cache (~20 MB RAM, never re-downloaded)."""
        if self._eval_fn is not None or onnx_is_cached():
            return
        try:
            ensure_onnx_cached()
            gc.collect()
        except Exception as exc:
            print(f"[EVAL] WARN pre-cache ONNX failed (ChromaDB will fallback): {exc}", flush=True)

    def _process_one(self, sid: str) -> None:
        rec = self.store.get_submission(sid)
        if not rec:
            return
        attempts = int(rec.get("eval_attempts", 0)) + 1
        usn = rec.get("usn", sid)
        print(f"[EVAL] START {sid} ({usn}) attempt=#{attempts} repo={rec.get('repo_url')}", flush=True)
        self._safe_update(
            sid,
            {
                "status": "evaluating",
                "status_message": "Cloning repository and running automated evaluation...",
                "eval_attempts": attempts,
            },
        )
        t0 = time.perf_counter()
        try:
            if self._eval_fn is not None:
                res = self._eval_fn(rec["repo_url"], rec["usn"])
            else:
                res = evaluate_submission(
                    rec["repo_url"],
                    student_name=rec["usn"],
                    allow_reference=self.allow_reference,
                    use_llm_judge=self.use_llm_judge,
                    run_live_probe=self.run_live_probe,
                    vault_path=VAULT_PATH,
                    vault_key=self.vault_key or None,
                    groq_pool=self.pool,
                )
            sc = res["score"]
            static_res = res.get("static", {})
            agent_res = res.get("agent", {})
            self._safe_update(
                sid,
                {
                    "status": "completed",
                    "status_message": "Evaluation completed",
                    "total_score": int(sc.get("total_score", 0)),
                    "grade": str(sc.get("grade", "FAIL")),
                    "edge_cases_passed": int(sc.get("edge_cases_passed", 0)),
                    "edge_cases_total": int(sc.get("edge_cases_total", 15)),
                    "custom_tool_count": int(static_res.get("custom_tool_count", 0)),
                    "speedup_pct": float(agent_res.get("speedup_pct", 0.0)),
                    "unmodified_starter": bool(static_res.get("unmodified_starter_code", False)),
                    "breakdown": dict(sc.get("breakdown", {})),
                    "deductions": list(sc.get("deductions", [])),
                    "llm_judge": dict(res.get("llm_judge", {})),
                    "failure_logs": list(res.get("failure_logs", [])),
                    "evaluated_at": _utc_now(),
                },
            )
            print(
                f"[EVAL] DONE {sid} ({usn}) score={sc.get('total_score', 0)}/100 in {time.perf_counter() - t0:.1f}s",
                flush=True,
            )
        except Exception as exc:
            print(f"[EVAL] ERROR {sid} ({usn}) after {time.perf_counter() - t0:.1f}s: {type(exc).__name__}: {exc}", flush=True)
            self._safe_update(
                sid,
                {
                    "status": "failed",
                    "status_message": f"Evaluation error: {type(exc).__name__}",
                    "total_score": 0,
                    "grade": "FAIL",
                    "deductions": [f"Repository could not be cloned or evaluated: {exc}"],
                    "failure_logs": [{"stage": "runner", "check": "clone_or_eval", "detail": f"{type(exc).__name__}: {exc}"}],
                    "evaluated_at": _utc_now(),
                },
            )

    def evaluate_peer_defects(self, reporter_usn: str, partner_source: str, defects: list[dict[str, Any]]) -> dict[str, Any]:
        """Inspect partner repo source code and invoke Groq Qwen to grade the real peer faults reported."""
        reporter_rec = self.store.get_submission_by_usn(reporter_usn)
        prior_reports = list((reporter_rec or {}).get("peer_defect_reports", []))
        workspace: Path | None = None
        is_temp = False
        try:
            try:
                workspace, is_temp = load_submission(partner_source)
            except Exception as exc:
                print(f"[DEFECT] WARN could not clone partner repo {partner_source}: {exc}", flush=True)
                workspace, is_temp = None, False
            res = verify_peer_defects(
                workspace,
                defects,
                pool=self.pool,
                prior_reports=prior_reports,
                partner_source=partner_source,
            )
        finally:
            if is_temp and workspace is not None:
                shutil.rmtree(workspace, ignore_errors=True)
            gc.collect()
        report = {
            "partner_source": partner_source,
            "submitted_at": _utc_now(),
            **res,
        }
        updated = self.store.record_peer_defects(reporter_usn, report)
        return {
            "report": report,
            "reporter_total_faults_found": updated["peer_faults_found"] if updated else res["verified_faults_found"],
        }

    def regrade_existing_peer_defects(self, submission_id: str | None = None) -> dict[str, Any]:
        """Re-analyze existing peer_defect_reports with Groq Qwen (fixes reports that previously scored 0)."""
        targets = (
            [self.store.get_submission(submission_id)]
            if submission_id
            else self.store.list_leaderboard()
        )
        updated_students: list[dict[str, Any]] = []
        repo_cache: dict[str, tuple[Path | None, bool]] = {}
        try:
            for rec in targets:
                if not rec:
                    continue
                old_reports = list(rec.get("peer_defect_reports", []))
                if not old_reports:
                    continue
                new_reports: list[dict[str, Any]] = []
                for rep in old_reports:
                    partner_source = str(rep.get("partner_source", "")).strip()
                    old_items = list(rep.get("results", []))
                    if not old_items:
                        new_reports.append(rep)
                        continue
                    defects_payload = [
                        {
                            "category": it.get("category", "other"),
                            "target_tool": it.get("target_tool", ""),
                            "payload": it.get("payload", ""),
                            "description": it.get("description", ""),
                            "screenshot_b64": it.get("screenshot_b64", ""),
                        }
                        for it in old_items
                    ]
                    if partner_source not in repo_cache:
                        try:
                            repo_cache[partner_source] = load_submission(partner_source) if partner_source else (None, False)
                        except Exception:
                            repo_cache[partner_source] = (None, False)
                    workspace, _ = repo_cache[partner_source]
                    res = verify_peer_defects(
                        workspace,
                        defects_payload,
                        pool=self.pool,
                        prior_reports=new_reports,
                        partner_source=partner_source,
                    )
                    new_reports.append({
                        "partner_source": partner_source,
                        "submitted_at": rep.get("submitted_at") or _utc_now(),
                        **res,
                    })
                saved = self.store.replace_peer_defect_reports(rec["submission_id"], new_reports)
                if saved:
                    updated_students.append({
                        "usn": saved["usn"],
                        "name": saved["name"],
                        "peer_faults_found": saved["peer_faults_found"],
                        "reports_regraded": len(new_reports),
                    })
        finally:
            for ws, is_temp in repo_cache.values():
                if is_temp and ws is not None:
                    shutil.rmtree(ws, ignore_errors=True)
            gc.collect()
        return {"ok": True, "regraded_count": len(updated_students), "students": updated_students}
