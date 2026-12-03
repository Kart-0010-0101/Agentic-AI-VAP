"""Serialized 1-at-a-time evaluation queue (safe for Render 512 MB RAM) with live ETA and Peer Defect replay."""

from __future__ import annotations

import gc
import os
import queue
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure bundled live_poll/evaluator is importable whether run from repo root or live_poll/
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from evaluator.batch_grade import evaluate_submission
from evaluator.defect_verifier import verify_peer_defects
from evaluator.groq_pool import GroqKeyPool
from evaluator.repo_loader import load_submission
from submissions_store import SubmissionsStore

VAULT_PATH = _THIS_DIR / "evaluator" / "hidden_cases.enc"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
        self._pending_ids: list[str] = []
        self._active_id: str | None = None
        self._durations: list[float] = [18.0]  # rolling average seconds per repo
        self._stop_event = threading.Event()
        self._worker = threading.Thread(target=self._run_loop, name="vap-eval-worker", daemon=True)
        self._worker.start()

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

    def enqueue(self, submission_id: str) -> dict[str, Any]:
        with self._lock:
            if submission_id != self._active_id and submission_id not in self._pending_ids:
                self._pending_ids.append(submission_id)
                self._queue.put(submission_id)
        return self.queue_info(submission_id)

    def remove_pending(self, submission_id: str) -> None:
        with self._lock:
            if submission_id in self._pending_ids:
                self._pending_ids.remove(submission_id)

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
                self._process_one(sid)
            finally:
                elapsed = max(2.0, time.perf_counter() - t0)
                with self._lock:
                    self._active_id = None
                    self._durations.append(elapsed)
                    if len(self._durations) > 20:
                        self._durations = self._durations[-20:]
                gc.collect()
                self._queue.task_done()

    def _process_one(self, sid: str) -> None:
        rec = self.store.get_submission(sid)
        if not rec:
            return
        self.store.update_submission_result(sid, {"status": "evaluating", "status_message": "Cloning repository and running automated evaluation..."})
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
            self.store.update_submission_result(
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
        except Exception as exc:
            self.store.update_submission_result(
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
        """Clone/load partner repo safely, replay submitted adversarial inputs, and credit verified faults."""
        workspace, is_temp = load_submission(partner_source)
        try:
            res = verify_peer_defects(workspace, defects)
        finally:
            if is_temp:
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
