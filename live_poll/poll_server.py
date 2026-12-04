"""Serve classroom polls, student repo /upload + auto-evaluation + certificates, /feedback, /scores, and /logs.

Routes and HTTP Basic Auth roles:
- Public health probe: /health
- Student routes (accept student ECE or instructor ECEKART):
    /, /vote, /style.css, /api/state, /api/vote,
    /upload, /api/upload, /api/defect-report, /api/submission/<id>, /api/submission/by-usn/<usn>,
    /certificate/<id>.pdf, /feedback, /api/feedback
- Instructor routes (accept instructor ECEKART only):
    /poll, /present, /qr.png, /api/admin,
    /scores, /api/scores, /api/scores.csv, /api/feedback.csv, /api/scores/toggle-certs, /api/scores/regrade,
    /api/scores/delete, /api/feedback/delete,
    /logs, /logs/<id>, /api/logs, /api/logs/<id>,
    /certificate/winner/<rank>.pdf, /api/backup, /api/restore
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import gc
import hmac
import io
import json
import mimetypes
import os

# Keep glibc malloc arenas compact on 512 MB Linux containers before any C extensions load
os.environ.setdefault("MALLOC_ARENA_MAX", "2")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import re
import socket
import sys
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from evaluator_runner import EvaluationQueueRunner
from submissions_store import SubmissionsStore, compress_avatar, compress_screenshot

# Cap concurrent Pillow image decodes so 20+ simultaneous uploads never spike RAM
_IMG_SEMAPHORE = threading.Semaphore(2)


def _generate_cert_pdf_lazy(**kwargs: Any) -> bytes:
    """Lazy-import reportlab only when a certificate PDF is actually requested (saves ~25-30 MB idle RAM)."""
    from certificate import generate_certificate_pdf

    try:
        return generate_certificate_pdf(**kwargs)
    finally:
        gc.collect()

# Strict input validation regexes (zero special characters in text fields except GitHub URL)
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .\-]{1,79}$")
USN_RE = re.compile(r"^[A-Za-z0-9]{4,20}$")
COLLEGE_RE = re.compile(r"^[A-Za-z0-9 ,.\-]{3,100}$")
FEEDBACK_TEXT_RE = re.compile(r"^[A-Za-z0-9 ,.\-!?\r\n]{0,600}$")
GITHUB_URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git|/tree/[A-Za-z0-9_.\-/]+)?/?$")
TOOL_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")


def _clean_defect_text(value: Any, max_len: int = 2000, *, single_line: bool = False) -> str:
    """Allow full printable text and special characters (code, JSON, quotes, tracebacks) while stripping control bytes."""
    raw = str(value or "")
    if single_line:
        cleaned = "".join(ch for ch in raw if ch >= " " and ch != "\x7f")
    else:
        cleaned = "".join(ch for ch in raw if ch in ("\n", "\r", "\t") or (ch >= " " and ch != "\x7f"))
    return cleaned.strip()[:max_len]


class PollHTTPServer(ThreadingHTTPServer):
    """High-backlog threaded server sized for 100+ concurrent student mobile connections."""

    request_queue_size = 128
    daemon_threads = True
    allow_reuse_address = True


STATIC_DIR = Path(__file__).resolve().parent / "static"

DEFAULT_POLLS = [
    {
        "id": 1,
        "tag": "POLL 1 OF 3",
        "question": "Have you used ChatGPT, Gemini, or Claude for coursework or coding?",
        "options": ["Yes, regularly", "A few times", "Not yet"],
    },
    {
        "id": 2,
        "tag": "POLL 2 OF 3",
        "question": "Have you written a Python script that calls an AI API (Groq, OpenAI, or Gemini)?",
        "options": ["Yes", "Tried, hit errors", "Never"],
    },
    {
        "id": 3,
        "tag": "POLL 3 OF 3",
        "question": (
            "Have you built an AI that executes 4+ independent steps, catches its own error, "
            "consults memory, and finishes without a second prompt?"
        ),
        "options": ["Yes", "Partially", "Not yet"],
    },
]


def detect_lan_ip() -> str:
    """Best-effort LAN IPv4 address for classroom Wi-Fi/hotspot QR scanning."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def render_qr_png(url: str) -> bytes:
    """Render crisp #0F172A-on-#FFFFFF QR PNG bytes for `url`."""
    import qrcode
    from qrcode.constants import ERROR_CORRECT_M

    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_M,
        box_size=12,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F172A", back_color="#FFFFFF")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def verify_public_github_url(url: str) -> tuple[bool, str]:
    """Verify GitHub URL format and check public accessibility (HTTP 200)."""
    clean = url.strip().rstrip("/")
    if not GITHUB_URL_RE.match(clean):
        return False, "Repository URL must match https://github.com/<username>/<repo>"
    check_url = clean[:-4] if clean.endswith(".git") else clean
    try:
        resp = requests.head(check_url, allow_redirects=True, timeout=8)
        if resp.status_code == 405:
            resp = requests.get(check_url, allow_redirects=True, timeout=8, stream=True)
        if resp.status_code != 200:
            return False, f"GitHub repository is not publicly reachable (HTTP {resp.status_code}). Ensure the repo is Public."
        return True, check_url
    except Exception as exc:
        return False, f"Could not reach GitHub URL ({type(exc).__name__}). Check spelling and internet access."


class PollStore:
    """Thread-safe in-memory + optional JSON-file state for classroom polls."""

    def __init__(self, state_file: Path | None = None, join_url: str = "http://127.0.0.1:8765/vote"):
        self._lock = threading.Lock()
        self._state_file = state_file
        self.join_url = join_url
        self.polls = [dict(p) for p in DEFAULT_POLLS]
        self.current_idx = 0
        self.reveal_results = True
        self.counts: dict[int, list[int]] = {
            p["id"]: [0] * len(p["options"]) for p in self.polls
        }
        if self._state_file and self._state_file.exists():
            self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
            self.current_idx = max(0, min(int(raw.get("current_idx", 0)), len(self.polls) - 1))
            self.reveal_results = bool(raw.get("reveal_results", True))
            saved_counts = raw.get("counts", {})
            for p in self.polls:
                pid = p["id"]
                vals = saved_counts.get(str(pid), saved_counts.get(pid))
                if isinstance(vals, list) and len(vals) == len(p["options"]):
                    self.counts[pid] = [max(0, int(v)) for v in vals]
        except Exception:
            pass

    def _save(self) -> None:
        if not self._state_file:
            return
        payload = {
            "current_idx": self.current_idx,
            "reveal_results": self.reveal_results,
            "counts": {str(k): v for k, v in self.counts.items()},
        }
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        self._state_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def snapshot(self) -> dict:
        with self._lock:
            poll = self.polls[self.current_idx]
            pid = poll["id"]
            c = list(self.counts[pid])
            return {
                "current_idx": self.current_idx,
                "total_polls": len(self.polls),
                "reveal_results": self.reveal_results,
                "join_url": self.join_url,
                "poll": {
                    "id": pid,
                    "tag": poll["tag"],
                    "question": poll["question"],
                    "options": list(poll["options"]),
                    "counts": c,
                    "total_votes": sum(c),
                },
            }

    def vote(self, poll_id: int, option_idx: int) -> tuple[bool, str, dict]:
        with self._lock:
            target = next((p for p in self.polls if p["id"] == poll_id), None)
            if not target:
                return False, "Unknown poll_id", {}
            if not (0 <= option_idx < len(target["options"])):
                return False, "Invalid option_idx", {}
            self.counts[poll_id][option_idx] += 1
            self._save()
        return True, "Recorded", self.snapshot()

    def admin(self, action: str, poll_idx: int | None = None) -> tuple[bool, str, dict]:
        with self._lock:
            if action == "next":
                self.current_idx = min(len(self.polls) - 1, self.current_idx + 1)
            elif action == "prev":
                self.current_idx = max(0, self.current_idx - 1)
            elif action == "toggle_reveal":
                self.reveal_results = not self.reveal_results
            elif action == "reset":
                pid = self.polls[self.current_idx]["id"]
                self.counts[pid] = [0] * len(self.polls[self.current_idx]["options"])
            elif action == "set_poll" and poll_idx is not None:
                if 0 <= poll_idx < len(self.polls):
                    self.current_idx = poll_idx
                else:
                    return False, "poll_idx out of range", {}
            else:
                return False, f"Unknown admin action: {action}", {}
            self._save()
        return True, "OK", self.snapshot()


def _build_clone_cmd(repo_url: str, usn: str) -> str:
    """Return a clean git clone command for a student submission (supports /tree/<branch>)."""
    clean = str(repo_url).strip().rstrip("/")
    m = re.match(r"^(https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/tree/([A-Za-z0-9_.\-/]+)$", clean)
    safe_usn = re.sub(r"[^A-Za-z0-9_-]", "_", str(usn).strip().upper() or "STUDENT")
    if m:
        return f'git clone --depth 1 --branch "{m.group(2)}" "{m.group(1)}.git" "./submissions/{safe_usn}"'
    return f'git clone --depth 1 "{clean}" "./submissions/{safe_usn}"'


def _build_batch_clone_ps1(board: list[dict[str, Any]], server_base: str = "https://agentic-ai-vap.onrender.com") -> str:
    """Generate a ready-to-run PowerShell script to clone all repos, grade locally at full RAM/CPU, and sync scores back to Render."""
    lines = [
        "# ======================================================================",
        "# Agentic AI VAP — Local Batch Clone, Full 100-Pt Grading & Render Sync",
        "# Run this inside your unlocked auto-evaluator folder in PowerShell.",
        "# 1. Clones every submitted student repo into ./submissions/<USN>",
        "# 2. Runs the FULL 100-pt hybrid auto-evaluator locally (no 512 MB limit!)",
        "# 3. Pushes all scores, edge cases, LLM summaries & logs back to Render",
        "# ======================================================================",
        "$ErrorActionPreference = 'Continue'",
        'New-Item -ItemType Directory -Force -Path "./submissions", "./reports" | Out-Null',
        "",
        "# Vault key for the 15 hidden encrypted RAG edge cases:",
        'if (-not $env:EVAL_SECRET_KEY) { $env:EVAL_SECRET_KEY = "Acharya-Eval-Vault-2026" }',
        "",
        f'Write-Host "Cloning {len(board)} submitted repositories into ./submissions/ ..." -ForegroundColor Cyan',
        "",
    ]
    total = len(board)
    for idx, r in enumerate(board, start=1):
        safe_usn = re.sub(r"[^A-Za-z0-9_-]", "_", str(r.get("usn", f"SUB_{idx}")).strip().upper())
        name = str(r.get("name", "")).replace('"', "")
        cmd = _build_clone_cmd(str(r.get("repo_url", "")), safe_usn)
        lines.extend([
            f'Write-Host "[{idx}/{total}] {safe_usn} ({name})" -ForegroundColor Yellow',
            f'if (Test-Path "./submissions/{safe_usn}") {{ Remove-Item -Recurse -Force "./submissions/{safe_usn}" }}',
            cmd,
            "",
        ])
    lines.extend([
        'Write-Host "`nAll repositories cloned. Running FULL local hybrid batch evaluation..." -ForegroundColor Green',
        'uv run python -m evaluator.cli batch ./submissions --out ./reports/leaderboard.csv',
        "",
        'Write-Host "`nSyncing graded scores & logs back to live portal..." -ForegroundColor Cyan',
        f'$syncUrl = "{server_base.rstrip("/")}/api/scores/push-results"',
        "$syncPy = @'",
        'import json, sys, requests',
        'from pathlib import Path',
        'url = sys.argv[1]',
        'reports = sorted(Path("reports").glob("*.json"))',
        'items = []',
        'for p in reports:',
        '    try:',
        '        d = json.loads(p.read_text(encoding="utf-8"))',
        '        if "score" in d and "student" in d:',
        '            items.append(d)',
        '    except Exception as e:',
        '        print("Skip", p.name, e)',
        'r = requests.post(url, auth=("ECEKART", "30december2222"), json={"results": items}, timeout=90)',
        'print("Sync HTTP", r.status_code, r.text[:400])',
        "'@",
        'Set-Content -Path "./sync_results.py" -Value $syncPy -Encoding UTF8',
        'uv run --with requests python ./sync_results.py $syncUrl',
        'Write-Host "`nDone! Open /scores on Render — every student score, Edge Cases, logs & certificates are updated!" -ForegroundColor Green',
        "",
    ])
    return "\n".join(lines)


def _student_view(rec: dict[str, Any], q_info: dict[str, Any], certs_released: bool) -> dict[str, Any]:
    """Return student-safe submission view (hides hidden edge-case details & instructor failure_logs)."""
    return {
        "submission_id": rec["submission_id"],
        "verification_id": rec["verification_id"],
        "name": rec["name"],
        "usn": rec["usn"],
        "college": rec["college"],
        "repo_url": rec["repo_url"],
        "photo_b64": rec.get("photo_b64", ""),
        "status": rec["status"],
        "status_message": rec.get("status_message", ""),
        "queue_position": q_info.get("queue_position", 0),
        "queue_length": q_info.get("queue_length", 0),
        "eta_seconds": q_info.get("eta_seconds", 0),
        "total_score": rec.get("total_score", 0),
        "grade": rec.get("grade", "PENDING"),
        "edge_cases_passed": rec.get("edge_cases_passed", 0),
        "edge_cases_total": rec.get("edge_cases_total", 15),
        "peer_faults_found": rec.get("peer_faults_found", 0),
        "custom_tool_count": rec.get("custom_tool_count", 0),
        "unmodified_starter": rec.get("unmodified_starter", False),
        "breakdown": rec.get("breakdown", {}),
        "deductions": rec.get("deductions", []),
        "llm_judge": rec.get("llm_judge", {}),
        "certs_released": certs_released,
        "certificate_url": f"/certificate/{rec['submission_id']}.pdf",
        "submitted_at": rec.get("submitted_at"),
        "evaluated_at": rec.get("evaluated_at"),
    }


class PollRequestHandler(BaseHTTPRequestHandler):
    def __init__(
        self,
        *args,
        store: PollStore,
        qr_bytes: bytes,
        submissions_store: SubmissionsStore,
        eval_runner: EvaluationQueueRunner,
        student_user: str,
        student_pass: str,
        admin_user: str,
        admin_pass: str,
        verify_github_live: bool = True,
        **kwargs,
    ):
        self.store = store
        self.qr_bytes = qr_bytes
        self.submissions_store = submissions_store
        self.eval_runner = eval_runner
        self.student_user = student_user
        self.student_pass = student_pass
        self.admin_user = admin_user
        self.admin_pass = admin_pass
        self.verify_github_live = verify_github_live
        self._is_admin_req = False
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args) -> None:
        return  # Keep console clean during live lectures

    def _check_auth(self, allow_student: bool, realm: str) -> bool:
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Basic "):
            self._send_auth_challenge(realm)
            return False
        try:
            decoded = base64.b64decode(auth[6:].strip()).decode("utf-8")
            user, pwd = decoded.split(":", 1)
        except Exception:
            self._send_auth_challenge(realm)
            return False
        is_admin = hmac.compare_digest(user, self.admin_user) and hmac.compare_digest(pwd, self.admin_pass)
        is_student = hmac.compare_digest(user, self.student_user) and hmac.compare_digest(pwd, self.student_pass)
        self._is_admin_req = is_admin
        if not (is_admin or (allow_student and is_student)):
            self._send_auth_challenge(realm)
            return False
        return True

    def _send_auth_challenge(self, realm: str) -> None:
        # Drain small unread POST bodies before closing so Windows clients read the 401 cleanly (no TCP RST)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if 0 < length <= 65536:
                self.rfile.read(length)
        except Exception:
            pass
        body = b"Unauthorized: HTTP Basic Auth required."
        self.send_response(401)
        self.send_header("WWW-Authenticate", f'Basic realm="{realm}"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        body: bytes,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status: int, payload: Any) -> None:
        self._send_bytes(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

    def _read_json_body(self, max_bytes: int = 5 * 1024 * 1024) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > max_bytes:
                return None
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return None

    def _serve_static(self, filename: str) -> None:
        path = (STATIC_DIR / filename).resolve()
        if not path.is_file() or STATIC_DIR.resolve() not in path.parents:
            self._send_json(404, {"error": "Not found"})
            return
        mime, _ = mimetypes.guess_type(str(path))
        self._send_bytes(200, f"{mime or 'text/html'}; charset=utf-8", path.read_bytes())

    def _is_student_get_route(self, route: str) -> bool:
        if route in ("/", "/vote", "/style.css", "/api/state", "/upload", "/feedback"):
            return True
        if route.startswith("/api/submission/"):
            return True
        if route.startswith("/certificate/") and not route.startswith("/certificate/winner/"):
            return True
        return False

    def _is_student_post_route(self, route: str) -> bool:
        return route in ("/api/vote", "/api/upload", "/api/defect-report", "/api/feedback")

    # ---------------- GET ----------------
    def do_GET(self) -> None:
        route = urlparse(self.path).path
        if route == "/health":
            self._send_json(200, {"ok": True})
            return

        if self._is_student_get_route(route):
            if not self._check_auth(allow_student=True, realm="VAP Student Portal"):
                return
        elif not self._check_auth(allow_student=False, realm="VAP Instructor Admin"):
            return

        # Existing Poll Routes
        if route in ("/", "/vote"):
            self._serve_static("vote.html")
        elif route in ("/present", "/poll"):
            self._serve_static("present.html")
        elif route == "/style.css":
            self._serve_static("style.css")
        elif route == "/qr.png":
            self._send_bytes(200, "image/png", self.qr_bytes)
        elif route == "/api/state":
            self._send_json(200, self.store.snapshot())

        # Student Portal Pages & APIs
        elif route == "/upload":
            self._serve_static("upload.html")
        elif route == "/feedback":
            self._serve_static("feedback.html")
        elif route.startswith("/api/submission/by-usn/"):
            usn = route.split("/api/submission/by-usn/", 1)[1].strip().upper()
            if not USN_RE.match(usn):
                self._send_json(400, {"error": "Invalid USN format (alphanumeric only)."})
                return
            rec = self.submissions_store.get_submission_by_usn(usn)
            if not rec:
                self._send_json(404, {"error": f"No submission found for USN {usn}."})
                return
            q = self.eval_runner.queue_info(rec["submission_id"])
            self._send_json(200, _student_view(rec, q, self.submissions_store.certs_released))
        elif route.startswith("/api/submission/"):
            sid = route.split("/api/submission/", 1)[1].strip()
            rec = self.submissions_store.get_submission(sid)
            if not rec:
                self._send_json(404, {"error": "Submission not found."})
                return
            q = self.eval_runner.queue_info(sid)
            self._send_json(200, _student_view(rec, q, self.submissions_store.certs_released))
        elif route.startswith("/certificate/winner/") and route.endswith(".pdf"):
            rank_str = route[len("/certificate/winner/") : -len(".pdf")]
            if rank_str not in ("1", "2", "3"):
                self._send_json(400, {"error": "Winner rank must be 1, 2, or 3."})
                return
            rank = int(rank_str)
            board = [r for r in self.submissions_store.list_leaderboard() if r.get("status") == "completed"]
            if len(board) < rank:
                self._send_json(404, {"error": f"No completed submission ranked #{rank} yet."})
                return
            winner = board[rank - 1]
            photo_raw = base64.b64decode(winner["photo_b64"]) if winner.get("photo_b64") else None
            pdf = _generate_cert_pdf_lazy(
                name=winner["name"],
                usn=winner["usn"],
                college=winner["college"],
                score=int(winner["total_score"]),
                grade=str(winner["grade"]),
                verification_id=f"{winner['verification_id']}-R{rank}",
                photo_bytes=photo_raw,
                rank=rank,
            )
            fname = f"VAP_Winner_Rank{rank}_{winner['usn']}.pdf"
            self._send_bytes(
                200,
                "application/pdf",
                pdf,
                {"Content-Disposition": f'attachment; filename="{fname}"'},
            )
        elif route.startswith("/certificate/") and route.endswith(".pdf"):
            sid = route[len("/certificate/") : -len(".pdf")]
            rec = self.submissions_store.get_submission(sid)
            if not rec:
                self._send_json(404, {"error": "Submission not found."})
                return
            if not self.submissions_store.certs_released and not self._is_admin_req:
                self._send_json(403, {"error": "Certificates will unlock after the Day 5 closing session."})
                return
            if rec.get("status") != "completed":
                self._send_json(409, {"error": "Evaluation is still in progress. Please wait."})
                return
            photo_raw = base64.b64decode(rec["photo_b64"]) if rec.get("photo_b64") else None
            pdf = _generate_cert_pdf_lazy(
                name=rec["name"],
                usn=rec["usn"],
                college=rec["college"],
                score=int(rec["total_score"]),
                grade=str(rec["grade"]),
                verification_id=str(rec["verification_id"]),
                photo_bytes=photo_raw,
                rank=None,
            )
            fname = f"VAP_Certificate_{rec['usn']}.pdf"
            self._send_bytes(
                200,
                "application/pdf",
                pdf,
                {"Content-Disposition": f'attachment; filename="{fname}"'},
            )

        # Instructor Admin Pages & APIs
        elif route == "/scores":
            self._serve_static("scores.html")
        elif route == "/logs" or route.startswith("/logs/"):
            self._serve_static("logs.html")
        elif route == "/api/scores":
            board = self.submissions_store.list_leaderboard()
            self._send_json(
                200,
                {
                    "certs_released": self.submissions_store.certs_released,
                    "eval_paused": self.submissions_store.eval_paused,
                    "queue_length": self.eval_runner.queue_length,
                    "storage_backend": "postgres" if self.submissions_store._use_pg else "json",
                    "avg_eval_seconds": self.eval_runner.avg_seconds,
                    "leaderboard": board,
                    "feedback": self.submissions_store.feedback_summary(),
                },
            )
        elif route == "/api/scores.csv":
            csv_bytes = self.submissions_store.export_scores_csv().encode("utf-8")
            self._send_bytes(
                200,
                "text/csv; charset=utf-8",
                csv_bytes,
                {"Content-Disposition": 'attachment; filename="vap_leaderboard.csv"'},
            )
        elif route == "/api/feedback.csv":
            csv_bytes = self.submissions_store.export_feedback_csv().encode("utf-8")
            self._send_bytes(
                200,
                "text/csv; charset=utf-8",
                csv_bytes,
                {"Content-Disposition": 'attachment; filename="vap_feedback.csv"'},
            )
        elif route == "/api/logs":
            board = self.submissions_store.list_leaderboard()
            items = [
                {
                    "submission_id": r["submission_id"],
                    "name": r["name"],
                    "usn": r["usn"],
                    "repo_url": r["repo_url"],
                    "clone_cmd": _build_clone_cmd(r["repo_url"], r["usn"]),
                    "total_score": r["total_score"],
                    "grade": r["grade"],
                    "status": r["status"],
                    "failure_count": len(r.get("failure_logs", [])),
                }
                for r in board
            ]
            self._send_json(
                200,
                {
                    "submissions": items,
                    "clone_script_ps1": _build_batch_clone_ps1(board),
                    "groq_pool": self.eval_runner.pool.status_summary(),
                },
            )
        elif route == "/api/logs/clone-script.ps1":
            board = self.submissions_store.list_leaderboard()
            ps1_bytes = _build_batch_clone_ps1(board).encode("utf-8")
            self._send_bytes(
                200,
                "text/plain; charset=utf-8",
                ps1_bytes,
                {"Content-Disposition": 'attachment; filename="clone_and_grade_all.ps1"'},
            )
        elif route.startswith("/api/logs/"):
            sid = route.split("/api/logs/", 1)[1].strip()
            rec = self.submissions_store.get_submission(sid)
            if not rec:
                self._send_json(404, {"error": "Submission logs not found."})
                return
            rec["clone_cmd"] = _build_clone_cmd(rec.get("repo_url", ""), rec.get("usn", ""))
            self._send_json(200, rec)
        elif route == "/api/backup":
            backup_bytes = json.dumps(self.submissions_store.export_backup(), indent=2).encode("utf-8")
            self._send_bytes(
                200,
                "application/json; charset=utf-8",
                backup_bytes,
                {"Content-Disposition": 'attachment; filename="vap_platform_backup.json"'},
            )
        else:
            self._send_json(404, {"error": "Route not found"})

    # ---------------- POST ----------------
    def do_POST(self) -> None:
        route = urlparse(self.path).path
        if self._is_student_post_route(route):
            if not self._check_auth(allow_student=True, realm="VAP Student Portal"):
                return
        elif not self._check_auth(allow_student=False, realm="VAP Instructor Admin"):
            return

        data = self._read_json_body()
        if data is None:
            self._send_json(400, {"error": "Invalid JSON payload or exceeds 5 MB limit."})
            return

        if route == "/api/admin":
            action = str(data.get("action", ""))
            poll_idx = data.get("poll_idx")
            ok, msg, snap = self.store.admin(action, int(poll_idx) if poll_idx is not None else None)
            self._send_json(200 if ok else 400, snap if ok else {"error": msg})

        elif route == "/api/vote":
            try:
                poll_id = int(data["poll_id"])
                opt_idx = int(data["option_idx"])
            except (KeyError, TypeError, ValueError):
                self._send_json(400, {"error": "poll_id and option_idx integers required"})
                return
            ok, msg, snap = self.store.vote(poll_id, opt_idx)
            self._send_json(200 if ok else 400, snap if ok else {"error": msg})

        elif route == "/api/upload":
            name = str(data.get("name", "")).strip()
            usn = str(data.get("usn", "")).strip().upper()
            college = str(data.get("college", "Acharya Institute of Technology")).strip()
            repo_url = str(data.get("repo_url", "")).strip().rstrip("/")
            photo_data_url = str(data.get("photo_base64", "")).strip()

            if not NAME_RE.match(name):
                self._send_json(400, {"error": "Invalid Name: use letters, spaces, dots, or hyphens only (no special characters)."})
                return
            if not USN_RE.match(usn):
                self._send_json(400, {"error": "Invalid USN: use 4-20 letters and digits only (no special characters)."})
                return
            if not COLLEGE_RE.match(college):
                self._send_json(400, {"error": "Invalid College Name: no special characters allowed."})
                return

            if self.verify_github_live:
                url_ok, url_or_err = verify_public_github_url(repo_url)
                if not url_ok:
                    self._send_json(400, {"error": url_or_err})
                    return
                clean_url = url_or_err
            else:
                if not (GITHUB_URL_RE.match(repo_url) or Path(repo_url).is_dir()):
                    self._send_json(400, {"error": "Repository URL must match https://github.com/<username>/<repo>"})
                    return
                clean_url = repo_url[:-4] if repo_url.endswith(".git") else repo_url

            photo_b64 = ""
            if photo_data_url:
                try:
                    raw_b64 = photo_data_url.split(",", 1)[1] if "," in photo_data_url else photo_data_url
                    with _IMG_SEMAPHORE:
                        photo_raw = base64.b64decode(raw_b64)
                        _, photo_b64 = compress_avatar(photo_raw)
                        del photo_raw
                        gc.collect()
                except Exception as exc:
                    self._send_json(400, {"error": f"Invalid photo upload: {exc}"})
                    return

            rec = self.submissions_store.upsert_submission(
                name=name,
                usn=usn,
                college=college,
                repo_url=clean_url,
                photo_b64=photo_b64,
            )
            q_info = self.eval_runner.enqueue(rec["submission_id"])
            rec = self.submissions_store.get_submission(rec["submission_id"]) or rec
            self._send_json(202, _student_view(rec, q_info, self.submissions_store.certs_released))

        elif route == "/api/defect-report":
            reporter_usn = str(data.get("reporter_usn", "")).strip().upper()
            partner_usn = str(data.get("partner_usn", "")).strip().upper()
            partner_repo = str(data.get("partner_repo_url", "")).strip().rstrip("/")
            defects = data.get("defects", [])

            if not USN_RE.match(reporter_usn):
                self._send_json(400, {"error": "Invalid Reporter USN (alphanumeric only)."})
                return
            if not self.submissions_store.get_submission_by_usn(reporter_usn):
                self._send_json(404, {"error": f"Submit your own project for USN {reporter_usn} before filing a Peer Defect Report."})
                return

            if partner_usn:
                if not USN_RE.match(partner_usn):
                    self._send_json(400, {"error": "Invalid Partner USN (alphanumeric only)."})
                    return
                partner_rec = self.submissions_store.get_submission_by_usn(partner_usn)
                if not partner_rec:
                    self._send_json(404, {"error": f"Partner USN {partner_usn} has not submitted a repo yet."})
                    return
                partner_source = partner_rec["repo_url"]
            else:
                if self.verify_github_live:
                    ok, url_or_err = verify_public_github_url(partner_repo)
                    if not ok:
                        self._send_json(400, {"error": url_or_err})
                        return
                    partner_source = url_or_err
                elif GITHUB_URL_RE.match(partner_repo) or Path(partner_repo).is_dir():
                    partner_source = partner_repo
                else:
                    self._send_json(400, {"error": "Provide a valid Partner USN or public GitHub Repo URL."})
                    return

            if not isinstance(defects, list) or not (1 <= len(defects) <= 5):
                self._send_json(400, {"error": "Submit between 1 and 5 structured defect test cases."})
                return

            sanitized_defects: list[dict[str, str]] = []
            for d in defects:
                if not isinstance(d, dict):
                    continue
                cat = str(d.get("category", "corrupt_json")).strip()
                tname = _clean_defect_text(d.get("target_tool", ""), max_len=80, single_line=True)
                desc = _clean_defect_text(d.get("description", ""), max_len=2000)
                shot_data_url = str(d.get("screenshot_base64", "")).strip()
                shot_b64 = ""
                if shot_data_url:
                    try:
                        raw_b64 = shot_data_url.split(",", 1)[1] if "," in shot_data_url else shot_data_url
                        shot_b64 = compress_screenshot(base64.b64decode(raw_b64))
                    except Exception as exc:
                        self._send_json(400, {"error": f"Invalid defect screenshot image: {exc}"})
                        return
                if cat == "other":
                    if len(desc) < 10:
                        self._send_json(400, {"error": "For 'Other' custom faults, describe the fault & reproduction steps (at least 10 characters)."})
                        return
                    if not shot_b64:
                        self._send_json(400, {"error": "An error screenshot proof image (PNG/JPG) is required for 'Other' custom fault reports."})
                        return
                sanitized_defects.append({
                    "target_tool": tname,
                    "category": cat,
                    "payload": _clean_defect_text(d.get("payload", ""), max_len=3000),
                    "description": desc,
                    "screenshot_b64": shot_b64,
                })

            try:
                out = self.eval_runner.evaluate_peer_defects(reporter_usn, partner_source, sanitized_defects)
                self._send_json(200, out)
            except Exception as exc:
                self._send_json(400, {"error": f"Qwen peer defect analysis failed: {exc}"})

        elif route == "/api/feedback":
            name = str(data.get("name", "")).strip()
            usn = str(data.get("usn", "")).strip().upper()
            suggestions = str(data.get("suggestions", "")).strip()
            if name and not NAME_RE.match(name):
                self._send_json(400, {"error": "Invalid Name (no special characters)."})
                return
            if usn and not USN_RE.match(usn):
                self._send_json(400, {"error": "Invalid USN (alphanumeric only)."})
                return
            if not FEEDBACK_TEXT_RE.match(suggestions):
                self._send_json(400, {"error": "Suggestions may only use letters, digits, spaces, and basic punctuation (.,-!?)."})
                return

            ratings = {}
            for key in ("q1_overall", "q2_hands_on", "q3_instructor", "q4_pace", "q5_confidence"):
                try:
                    val = int(data[key])
                except (KeyError, TypeError, ValueError):
                    self._send_json(400, {"error": f"Rating {key} (1-5) is required."})
                    return
                if not (1 <= val <= 5):
                    self._send_json(400, {"error": f"Rating {key} must be between 1 and 5."})
                    return
                ratings[key] = val

            saved = self.submissions_store.add_feedback({
                "name": name or "Anonymous",
                "usn": usn,
                **ratings,
                "suggestions": suggestions,
            })
            self._send_json(201, {"ok": True, "feedback": saved})

        elif route == "/api/scores/toggle-certs":
            released = data.get("released")
            new_state = (not self.submissions_store.certs_released) if released is None else bool(released)
            self.submissions_store.set_certs_released(new_state)
            self._send_json(200, {"ok": True, "certs_released": new_state})

        elif route == "/api/scores/toggle-grading":
            paused = data.get("paused")
            new_paused = (not self.submissions_store.eval_paused) if paused is None else bool(paused)
            self.submissions_store.set_eval_paused(new_paused)
            resumed = 0
            if not new_paused:
                resumed = self.eval_runner.resume_collected()
            self._send_json(200, {"ok": True, "eval_paused": new_paused, "resumed_count": resumed})

        elif route == "/api/scores/push-results":
            items = data.get("results", [])
            if not isinstance(items, list):
                self._send_json(400, {"error": "results list is required."})
                return
            updated_usns: list[str] = []
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            for item in items:
                if not isinstance(item, dict):
                    continue
                usn = str(item.get("student", item.get("usn", ""))).strip().upper()
                rec = self.submissions_store.get_submission_by_usn(usn)
                if not rec:
                    continue
                sc = item.get("score", {})
                st = item.get("static", {})
                ag = item.get("agent", {})
                self.submissions_store.update_submission_result(
                    rec["submission_id"],
                    {
                        "status": "completed",
                        "status_message": "Graded via local full auto-evaluator & synced",
                        "total_score": int(sc.get("total_score", 0)),
                        "grade": str(sc.get("grade", "FAIL")),
                        "edge_cases_passed": int(sc.get("edge_cases_passed", 0)),
                        "edge_cases_total": int(sc.get("edge_cases_total", 15)),
                        "custom_tool_count": int(st.get("custom_tool_count", 0)),
                        "speedup_pct": float(ag.get("speedup_pct", 0.0)),
                        "unmodified_starter": bool(st.get("unmodified_starter_code", False)),
                        "breakdown": dict(sc.get("breakdown", {})),
                        "deductions": list(sc.get("deductions", [])),
                        "llm_judge": dict(item.get("llm_judge", {})),
                        "failure_logs": list(item.get("failure_logs", [])),
                        "evaluated_at": now_iso,
                    },
                )
                updated_usns.append(usn)
            self._send_json(200, {"ok": True, "synced_count": len(updated_usns), "usns": updated_usns})

        elif route == "/api/scores/regrade":
            sid = str(data.get("submission_id", "")).strip()
            rec = self.submissions_store.get_submission(sid)
            if not rec:
                self._send_json(404, {"error": "Submission not found."})
                return
            self.submissions_store.update_submission_result(
                sid,
                {"status": "queued", "status_message": "Re-queued by instructor", "eval_attempts": 0},
            )
            q_info = self.eval_runner.enqueue(sid)
            self._send_json(202, {"ok": True, "submission_id": sid, **q_info})

        elif route == "/api/scores/delete":
            sid = str(data.get("submission_id", "")).strip()
            if not sid:
                self._send_json(400, {"error": "submission_id is required."})
                return
            deleted = self.submissions_store.delete_submission(sid)
            if not deleted:
                self._send_json(404, {"error": "Submission not found."})
                return
            self.eval_runner.remove_pending(sid)
            self._send_json(200, {"ok": True, "deleted_submission_id": sid, "usn": deleted.get("usn", "")})

        elif route == "/api/feedback/delete":
            fid = str(data.get("feedback_id", "")).strip()
            if not fid:
                self._send_json(400, {"error": "feedback_id is required."})
                return
            deleted = self.submissions_store.delete_feedback(fid)
            if not deleted:
                self._send_json(404, {"error": "Feedback entry not found."})
                return
            self._send_json(200, {"ok": True, "deleted_feedback_id": fid})

        elif route == "/api/logs/review-defect":
            sid = str(data.get("submission_id", "")).strip()
            try:
                r_idx = int(data["report_idx"])
                i_idx = int(data["item_idx"])
                approved = bool(data["approved"])
            except (KeyError, TypeError, ValueError):
                self._send_json(400, {"error": "submission_id, report_idx, item_idx, and approved are required."})
                return
            updated = self.submissions_store.review_peer_defect(sid, r_idx, i_idx, approved)
            if not updated:
                self._send_json(404, {"error": "Defect report item not found."})
                return
            self._send_json(200, {"ok": True, "peer_faults_found": updated.get("peer_faults_found", 0), "submission": updated})

        elif route == "/api/logs/regrade-defects":
            sid = str(data.get("submission_id", "")).strip() or None
            try:
                res = self.eval_runner.regrade_existing_peer_defects(submission_id=sid)
                self._send_json(200, res)
            except Exception as exc:
                self._send_json(500, {"error": f"Qwen peer defect re-grade failed: {exc}"})

        elif route == "/api/restore":
            s_count, f_count = self.submissions_store.import_backup(data)
            self._send_json(200, {"ok": True, "restored_submissions": s_count, "restored_feedback": f_count})

        else:
            self._send_json(404, {"error": "Route not found"})


def create_server(
    host: str = "0.0.0.0",
    port: int = 8765,
    public_url: str | None = None,
    state_file: Path | None = None,
    admin_user: str | None = None,
    admin_pass: str | None = None,
    student_user: str | None = None,
    student_pass: str | None = None,
    data_dir: Path | None = None,
    database_url: str | None = None,
    vault_key: str | None = None,
    verify_github_live: bool = True,
    use_llm_judge: bool | None = None,
    allow_reference: bool = False,
    eval_fn: Any = None,
) -> tuple[PollHTTPServer, PollStore, bytes]:
    lan_ip = detect_lan_ip()
    env_url = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL")
    base = (public_url or env_url or f"http://{lan_ip}:{port}").rstrip("/")
    join_url = base if base.endswith("/vote") else f"{base}/vote"
    store = PollStore(state_file=state_file, join_url=join_url)
    qr_bytes = render_qr_png(join_url)

    sub_store = SubmissionsStore(data_dir=data_dir, database_url=database_url)
    runner = EvaluationQueueRunner(
        sub_store,
        vault_key=vault_key,
        use_llm_judge=use_llm_judge,
        allow_reference=allow_reference,
        eval_fn=eval_fn,
    )

    s_user = student_user if student_user is not None else os.environ.get("POLL_STUDENT_USER", "ECE")
    s_pass = student_pass if student_pass is not None else os.environ.get("POLL_STUDENT_PASS", "december30")
    a_user = admin_user if admin_user is not None else os.environ.get("POLL_ADMIN_USER", "ECEKART")
    a_pass = admin_pass if admin_pass is not None else os.environ.get("POLL_ADMIN_PASS", "30december2222")
    handler_kwargs = dict(
        store=store,
        qr_bytes=qr_bytes,
        submissions_store=sub_store,
        eval_runner=runner,
        student_user=s_user,
        student_pass=s_pass,
        admin_user=a_user,
        admin_pass=a_pass,
        verify_github_live=verify_github_live,
    )
    server = PollHTTPServer((host, port), partial(PollRequestHandler, **handler_kwargs))
    server.submissions_store = sub_store  # type: ignore[attr-defined]
    server.eval_runner = runner  # type: ignore[attr-defined]

    actual_port = server.server_address[1]
    if port == 0 and not (public_url or env_url):
        join_url = f"http://{lan_ip}:{actual_port}/vote"
        store.join_url = join_url
        qr_bytes = render_qr_png(join_url)
        handler_kwargs["qr_bytes"] = qr_bytes
        server.RequestHandlerClass = partial(PollRequestHandler, **handler_kwargs)
    return server, store, qr_bytes


def main() -> None:
    default_port = int(os.environ.get("PORT", "8765"))
    parser = argparse.ArgumentParser(description="AGENTIC AI VAP Live Poll, Upload, Auto-Evaluator & Leaderboard Server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=default_port)
    parser.add_argument("--public-url", default=None, help="Override base URL for QR (e.g. Render HTTPS URL)")
    parser.add_argument("--state-file", default=None, help="Optional JSON file for vote persistence")
    parser.add_argument("--export-qr", default=None, help="Write QR PNG to path and exit immediately")
    args = parser.parse_args()

    if args.export_qr:
        lan_ip = detect_lan_ip()
        env_url = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL")
        base = (args.public_url or env_url or f"http://{lan_ip}:{args.port}").rstrip("/")
        join_url = base if base.endswith("/vote") else f"{base}/vote"
        out = Path(args.export_qr)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(render_qr_png(join_url))
        print(f"Exported QR code for {join_url} -> {out}")
        return

    sf = Path(args.state_file) if args.state_file else None
    server, store, _ = create_server(args.host, args.port, args.public_url, sf)
    backend = "postgres" if server.submissions_store._use_pg else "json"  # type: ignore[attr-defined]
    sub_count = len(server.submissions_store.submissions)  # type: ignore[attr-defined]
    print(f"Storage Backend: {backend} ({sub_count} submissions loaded)", flush=True)
    print(f"Student Poll   : {store.join_url}", flush=True)
    print(f"Student Upload : http://127.0.0.1:{args.port}/upload (ECE / december30)", flush=True)
    print(f"Feedback Form  : http://127.0.0.1:{args.port}/feedback (ECE / december30)", flush=True)
    print(f"Leaderboard    : http://127.0.0.1:{args.port}/scores (ECEKART)", flush=True)
    print(f"Failure Logs   : http://127.0.0.1:{args.port}/logs (ECEKART)", flush=True)
    print("Press Ctrl+C to stop server.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.eval_runner.stop()  # type: ignore[attr-defined]
        server.shutdown()


if __name__ == "__main__":
    main()
