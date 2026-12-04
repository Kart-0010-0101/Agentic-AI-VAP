"""Thread-safe submission, leaderboard, feedback, and photo storage (Neon Free Postgres + JSON fallback)."""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compress_avatar(photo_bytes: bytes, max_side: int = 384) -> tuple[bytes, str]:
    """Validate image magic bytes via Pillow, center-crop square, composite alpha cleanly, compress to JPEG (~20-35 KB)."""
    if len(photo_bytes) > 2 * 1024 * 1024:
        raise ValueError("Photo exceeds 2 MB maximum file size.")
    try:
        im = Image.open(io.BytesIO(photo_bytes))
        im.verify()
        im = Image.open(io.BytesIO(photo_bytes))
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (252, 251, 247, 255))
            im = Image.alpha_composite(bg, rgba).convert("RGB")
        else:
            im = im.convert("RGB")
    except Exception as exc:
        raise ValueError("Uploaded file is not a valid JPG or PNG image.") from exc

    w, h = im.size
    side = min(w, h)
    left, top = (w - side) // 2, (h - side) // 2
    cropped = im.crop((left, top, left + side, top + side)).resize(
        (max_side, max_side), Image.Resampling.LANCZOS
    )
    buf = io.BytesIO()
    cropped.save(buf, format="JPEG", quality=84, optimize=True)
    jpeg_bytes = buf.getvalue()
    return jpeg_bytes, base64.b64encode(jpeg_bytes).decode("ascii")


def compress_screenshot(raw_bytes: bytes, max_width: int = 960) -> str:
    """Validate screenshot image magic bytes via Pillow, resize preserving aspect ratio, return base64 JPEG (~40-90 KB)."""
    if len(raw_bytes) > 2 * 1024 * 1024:
        raise ValueError("Screenshot exceeds 2 MB maximum file size.")
    try:
        im = Image.open(io.BytesIO(raw_bytes))
        im.verify()
        im = Image.open(io.BytesIO(raw_bytes))
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            im = Image.alpha_composite(bg, rgba).convert("RGB")
        else:
            im = im.convert("RGB")
    except Exception as exc:
        raise ValueError("Uploaded screenshot is not a valid JPG, PNG, or WebP image.") from exc

    w, h = im.size
    if w > max_width:
        new_h = max(1, int(h * (max_width / w)))
        im = im.resize((max_width, new_h), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=78, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


class SubmissionsStore:
    """Persistent store using Neon Free Postgres (DATABASE_URL) with automatic local JSON fallback."""

    def __init__(self, data_dir: Path | None = None, database_url: str | None = None) -> None:
        self._lock = threading.Lock()
        self.data_dir = data_dir or (Path(__file__).resolve().parent / "data")
        self.database_url = (database_url if database_url is not None else os.environ.get("DATABASE_URL", "")).strip()
        self._use_pg = False

        self.submissions: dict[str, dict[str, Any]] = {}  # keyed by submission_id
        self.usn_to_id: dict[str, str] = {}
        self.feedback: list[dict[str, Any]] = []
        self.certs_released: bool = False
        # Default to Collect-Only mode on Render Free (512 MB RAM) so ChromaDB+ONNX never OOM-kills the web server;
        # instructor can toggle Live Grading ON from /scores or set EVAL_PAUSED=false, or batch-grade locally & auto-sync!
        env_paused = os.environ.get("EVAL_PAUSED", "").strip().lower()
        if env_paused in ("1", "true", "yes"):
            self.eval_paused = True
        elif env_paused in ("0", "false", "no"):
            self.eval_paused = False
        else:
            self.eval_paused = bool(os.environ.get("RENDER", "").strip())

        if self.database_url:
            self._init_pg()
        else:
            self._load_json()

    # ---------------- Postgres Backend (Neon Free Tier) ----------------
    def _pg_connect(self):
        import psycopg

        return psycopg.connect(self.database_url, autocommit=True, connect_timeout=10)

    def _init_pg(self) -> None:
        try:
            with self._pg_connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS vap_submissions (
                            submission_id TEXT PRIMARY KEY,
                            usn TEXT UNIQUE NOT NULL,
                            payload_json TEXT NOT NULL,
                            updated_at TIMESTAMPTZ DEFAULT NOW()
                        );
                        CREATE TABLE IF NOT EXISTS vap_feedback (
                            feedback_id TEXT PRIMARY KEY,
                            payload_json TEXT NOT NULL,
                            created_at TIMESTAMPTZ DEFAULT NOW()
                        );
                        CREATE TABLE IF NOT EXISTS vap_settings (
                            key TEXT PRIMARY KEY,
                            value TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("SELECT submission_id, usn, payload_json FROM vap_submissions")
                    for sid, usn, raw in cur.fetchall():
                        rec = json.loads(raw)
                        self.submissions[sid] = rec
                        self.usn_to_id[usn] = sid
                    cur.execute("SELECT payload_json FROM vap_feedback ORDER BY created_at ASC")
                    self.feedback = [json.loads(r[0]) for r in cur.fetchall()]
                    cur.execute("SELECT value FROM vap_settings WHERE key = 'certs_released'")
                    row = cur.fetchone()
                    self.certs_released = (row[0] == "true") if row else False
                    cur.execute("SELECT value FROM vap_settings WHERE key = 'eval_paused'")
                    prow = cur.fetchone()
                    if prow is not None:
                        self.eval_paused = (prow[0] == "true")
            self._use_pg = True
        except Exception:
            self._use_pg = False
            self._load_json()

    def _persist_submission_pg(self, rec: dict[str, Any]) -> None:
        if not self._use_pg:
            return
        with self._pg_connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO vap_submissions (submission_id, usn, payload_json, updated_at)
                    VALUES (%s, %s, %s, NOW())
                    ON CONFLICT (usn) DO UPDATE
                      SET submission_id = EXCLUDED.submission_id,
                          payload_json = EXCLUDED.payload_json,
                          updated_at = NOW()
                    """,
                    (rec["submission_id"], rec["usn"], json.dumps(rec)),
                )

    def _persist_feedback_pg(self, entry: dict[str, Any]) -> None:
        if not self._use_pg:
            return
        with self._pg_connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO vap_feedback (feedback_id, payload_json) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (entry["feedback_id"], json.dumps(entry)),
                )

    def _persist_setting_pg(self, key: str, value: str) -> None:
        if not self._use_pg:
            return
        with self._pg_connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO vap_settings (key, value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                    (key, value),
                )

    def _delete_submission_pg(self, sid: str) -> None:
        if not self._use_pg:
            return
        with self._pg_connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM vap_submissions WHERE submission_id = %s", (sid,))

    def _delete_feedback_pg(self, feedback_id: str) -> None:
        if not self._use_pg:
            return
        with self._pg_connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM vap_feedback WHERE feedback_id = %s", (feedback_id,))

    # ---------------- Local JSON Fallback Backend ----------------
    def _json_path(self) -> Path:
        return self.data_dir / "platform_state.json"

    def _load_json(self) -> None:
        p = self._json_path()
        if not p.is_file():
            return
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            self.submissions = raw.get("submissions", {})
            self.usn_to_id = {v["usn"]: k for k, v in self.submissions.items() if "usn" in v}
            self.feedback = raw.get("feedback", [])
            self.certs_released = bool(raw.get("certs_released", False))
            if "eval_paused" in raw:
                self.eval_paused = bool(raw["eval_paused"])
        except Exception:
            pass

    def _save_json(self) -> None:
        if self._use_pg:
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "certs_released": self.certs_released,
            "eval_paused": self.eval_paused,
            "submissions": self.submissions,
            "feedback": self.feedback,
        }
        self._json_path().write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # ---------------- Core Operations ----------------
    def upsert_submission(
        self,
        *,
        name: str,
        usn: str,
        college: str,
        repo_url: str,
        photo_b64: str,
    ) -> dict[str, Any]:
        with self._lock:
            usn_key = usn.upper()
            existing_id = self.usn_to_id.get(usn_key)
            prev = self.submissions.get(existing_id) if existing_id else None
            sid = existing_id or f"SUB-{uuid.uuid4().hex[:8].upper()}"

            rec: dict[str, Any] = {
                "submission_id": sid,
                "verification_id": (prev or {}).get("verification_id") or f"VAP-2026-{usn_key[-6:]}",
                "name": name,
                "usn": usn_key,
                "college": college,
                "repo_url": repo_url,
                "photo_b64": photo_b64 or (prev or {}).get("photo_b64", ""),
                "status": "queued",
                "status_message": "Queued for automated evaluation",
                "eval_attempts": 0,
                "total_score": 0,
                "grade": "PENDING",
                "edge_cases_passed": 0,
                "edge_cases_total": 15,
                "custom_tool_count": 0,
                "speedup_pct": 0.0,
                "unmodified_starter": False,
                "peer_faults_found": int((prev or {}).get("peer_faults_found", 0)),
                "peer_defect_reports": list((prev or {}).get("peer_defect_reports", [])),
                "breakdown": {
                    "rag_pipeline_25": 0,
                    "react_loop_20": 0,
                    "fault_recovery_25": 0,
                    "episodic_memory_20": 0,
                    "hygiene_and_docs_10": 0,
                },
                "deductions": [],
                "llm_judge": {},
                "failure_logs": [],
                "submitted_at": _utc_now(),
                "evaluated_at": None,
            }
            self.submissions[sid] = rec
            self.usn_to_id[usn_key] = sid
            self._persist_submission_pg(rec)
            self._save_json()
            return dict(rec)

    def update_submission_result(self, sid: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            rec = self.submissions.get(sid)
            if not rec:
                return None
            rec.update(updates)
            self._persist_submission_pg(rec)
            self._save_json()
            return dict(rec)

    def delete_submission(self, sid: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.submissions.pop(sid, None)
            if not rec:
                return None
            usn_key = str(rec.get("usn", "")).upper()
            if usn_key and self.usn_to_id.get(usn_key) == sid:
                self.usn_to_id.pop(usn_key, None)
            self._delete_submission_pg(sid)
            self._save_json()
            return dict(rec)

    def record_peer_defects(self, reporter_usn: str, report: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            sid = self.usn_to_id.get(reporter_usn.upper())
            if not sid or sid not in self.submissions:
                return None
            rec = self.submissions[sid]
            reports = list(rec.get("peer_defect_reports", []))
            reports.append(report)
            rec["peer_defect_reports"] = reports[-10:]
            rec["peer_faults_found"] = sum(int(r.get("verified_faults_found", 0)) for r in rec["peer_defect_reports"])
            # Append peer defect logs to failure_logs for instructor visibility
            extra_logs = report.get("failure_logs", [])
            if extra_logs:
                rec["failure_logs"] = list(rec.get("failure_logs", [])) + extra_logs
            self._persist_submission_pg(rec)
            self._save_json()
            return dict(rec)

    def review_peer_defect(
        self,
        submission_id: str,
        report_idx: int,
        item_idx: int,
        approved: bool,
    ) -> dict[str, Any] | None:
        """Instructor approve/reject override for any peer defect report item."""
        with self._lock:
            rec = self.submissions.get(submission_id)
            if not rec:
                return None
            reports = list(rec.get("peer_defect_reports", []))
            if not (0 <= report_idx < len(reports)):
                return None
            report = dict(reports[report_idx])
            results = list(report.get("results", []))
            if not (0 <= item_idx < len(results)):
                return None
            item = dict(results[item_idx])
            prev_cnt = int(item.get("real_faults_count") or 0)
            item["verified_fault"] = bool(approved)
            item["real_faults_count"] = max(1, prev_cnt) if approved else 0
            item["pending_review"] = False
            item["review_status"] = "approved" if approved else "rejected"
            item["reason"] = (
                "Approved by instructor after manual review."
                if approved
                else "Rejected by instructor during manual review."
            )
            results[item_idx] = item
            report["results"] = results
            report["verified_faults_found"] = sum(
                int(r.get("real_faults_count", 1 if r.get("verified_fault") else 0)) for r in results
            )
            report["pending_review_count"] = sum(1 for r in results if r.get("pending_review"))
            reports[report_idx] = report
            rec["peer_defect_reports"] = reports
            rec["peer_faults_found"] = sum(int(r.get("verified_faults_found", 0)) for r in reports)
            self._persist_submission_pg(rec)
            self._save_json()
            return dict(rec)

    def replace_peer_defect_reports(
        self,
        submission_id: str,
        reports: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Replace peer_defect_reports (e.g. after Qwen batch re-grading) and recompute peer_faults_found."""
        with self._lock:
            rec = self.submissions.get(submission_id)
            if not rec:
                return None
            clean = list(reports)[-10:]
            rec["peer_defect_reports"] = clean
            rec["peer_faults_found"] = sum(int(r.get("verified_faults_found", 0)) for r in clean)
            self._persist_submission_pg(rec)
            self._save_json()
            return dict(rec)

    def get_submission(self, sid: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.submissions.get(sid)
            return dict(rec) if rec else None

    def get_submission_by_usn(self, usn: str) -> dict[str, Any] | None:
        with self._lock:
            sid = self.usn_to_id.get(usn.upper())
            return dict(self.submissions[sid]) if sid and sid in self.submissions else None

    def list_leaderboard(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = [dict(v) for v in self.submissions.values()]
        rows.sort(
            key=lambda r: (
                -int(r.get("total_score", 0)),
                -int(r.get("peer_faults_found", 0)),
                -float(r.get("speedup_pct", 0.0)),
                -int(r.get("custom_tool_count", 0)),
                str(r.get("submitted_at", "")),
            )
        )
        for idx, r in enumerate(rows, start=1):
            r["rank"] = idx
        return rows

    def set_certs_released(self, released: bool) -> bool:
        with self._lock:
            self.certs_released = bool(released)
            self._persist_setting_pg("certs_released", "true" if self.certs_released else "false")
            self._save_json()
            return self.certs_released

    def set_eval_paused(self, paused: bool) -> bool:
        with self._lock:
            self.eval_paused = bool(paused)
            self._persist_setting_pg("eval_paused", "true" if self.eval_paused else "false")
            self._save_json()
            return self.eval_paused

    def add_feedback(self, entry: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            item = dict(entry)
            item["feedback_id"] = f"FB-{uuid.uuid4().hex[:8].upper()}"
            item["created_at"] = _utc_now()
            self.feedback.append(item)
            self._persist_feedback_pg(item)
            self._save_json()
            return item

    def delete_feedback(self, feedback_id: str) -> dict[str, Any] | None:
        with self._lock:
            idx = next((i for i, f in enumerate(self.feedback) if f.get("feedback_id") == feedback_id), None)
            if idx is None:
                return None
            removed = self.feedback.pop(idx)
            self._delete_feedback_pg(feedback_id)
            self._save_json()
            return dict(removed)

    def feedback_summary(self) -> dict[str, Any]:
        with self._lock:
            items = list(self.feedback)
        q_keys = ["q1_overall", "q2_hands_on", "q3_instructor", "q4_pace", "q5_confidence"]
        avgs = {}
        for k in q_keys:
            vals = [int(i[k]) for i in items if k in i]
            avgs[k] = round(sum(vals) / len(vals), 2) if vals else 0.0
        return {"count": len(items), "averages": avgs, "entries": items}

    def export_scores_csv(self) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "rank", "submission_id", "name", "usn", "college", "repo_url", "status",
            "total_score", "grade", "edge_cases", "peer_faults_found", "custom_tools",
            "rag_25", "react_20", "fault_25", "memory_20", "hygiene_10",
            "unmodified_starter", "submitted_at",
        ])
        for r in self.list_leaderboard():
            b = r.get("breakdown", {})
            writer.writerow([
                r["rank"], r["submission_id"], r["name"], r["usn"], r["college"], r["repo_url"], r["status"],
                r["total_score"], r["grade"],
                f"{r.get('edge_cases_passed', 0)}/{r.get('edge_cases_total', 15)}",
                r.get("peer_faults_found", 0), r.get("custom_tool_count", 0),
                b.get("rag_pipeline_25", 0), b.get("react_loop_20", 0), b.get("fault_recovery_25", 0),
                b.get("episodic_memory_20", 0), b.get("hygiene_and_docs_10", 0),
                r.get("unmodified_starter", False), r.get("submitted_at", ""),
            ])
        return buf.getvalue()

    def export_feedback_csv(self) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["feedback_id", "name", "usn", "q1_overall", "q2_hands_on", "q3_instructor", "q4_pace", "q5_confidence", "suggestions", "created_at"])
        with self._lock:
            items = list(self.feedback)
        for f in items:
            writer.writerow([
                f.get("feedback_id", ""), f.get("name", "Anonymous"), f.get("usn", ""),
                f.get("q1_overall", ""), f.get("q2_hands_on", ""), f.get("q3_instructor", ""),
                f.get("q4_pace", ""), f.get("q5_confidence", ""), f.get("suggestions", ""),
                f.get("created_at", ""),
            ])
        return buf.getvalue()

    def export_backup(self) -> dict[str, Any]:
        with self._lock:
            return {
                "exported_at": _utc_now(),
                "storage_backend": "postgres" if self._use_pg else "json",
                "certs_released": self.certs_released,
                "submissions": dict(self.submissions),
                "feedback": list(self.feedback),
            }

    def import_backup(self, data: dict[str, Any]) -> tuple[int, int]:
        subs = data.get("submissions", {})
        fbs = data.get("feedback", [])
        with self._lock:
            if "certs_released" in data:
                self.certs_released = bool(data["certs_released"])
                self._persist_setting_pg("certs_released", "true" if self.certs_released else "false")
            s_count = 0
            for sid, rec in subs.items():
                if isinstance(rec, dict) and "usn" in rec:
                    rec["submission_id"] = sid
                    self.submissions[sid] = rec
                    self.usn_to_id[rec["usn"].upper()] = sid
                    self._persist_submission_pg(rec)
                    s_count += 1
            f_count = 0
            existing_fb_ids = {f.get("feedback_id") for f in self.feedback}
            for item in fbs:
                if isinstance(item, dict) and item.get("feedback_id") not in existing_fb_ids:
                    self.feedback.append(item)
                    self._persist_feedback_pg(item)
                    existing_fb_ids.add(item.get("feedback_id"))
                    f_count += 1
            self._save_json()
        return s_count, f_count
