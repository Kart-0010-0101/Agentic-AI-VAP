"""End-to-end tests for dual Basic Auth, live polls, /upload queue, hybrid grading, /feedback, /scores, /logs & certificates."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from poll_server import create_server
from submissions_store import SubmissionsStore

REPO_ROOT = Path(__file__).resolve().parent.parent
TEST_VAULT_KEY = "Acharya-Eval-Vault-2026"
STUDENT = ("ECE", "december30")
ADMIN = ("ECEKART", "30december2222")


def _req(url: str, method: str = "GET", payload: dict | None = None, auth: tuple[str, str] | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    if auth is not None:
        token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.status, resp.headers.get("Content-Type", ""), resp.read()


def _expect_http(code: int, url: str, method: str = "GET", payload: dict | None = None, auth: tuple[str, str] | None = None):
    try:
        _req(url, method=method, payload=payload, auth=auth)
        raise AssertionError(f"Expected HTTP {code} on {method} {url} with auth={auth}")
    except urllib.error.HTTPError as exc:
        assert exc.code == code, f"Expected HTTP {code}, got {exc.code}: {exc.read().decode(errors='ignore')}"


def _make_sample_photo_b64() -> str:
    im = Image.new("RGB", (200, 200), (30, 58, 138))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _extract_reference_repo(dest: Path, tmp_path: Path, tag: str, add_extension: bool = False, extra_tools: int = 1) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for branch in ("day-2", "day-5"):
        zp = tmp_path / f"{tag}_{branch}.zip"
        subprocess.check_call(["git", "-C", str(REPO_ROOT), "archive", "--format=zip", "--output", str(zp), branch])
        with zipfile.ZipFile(zp) as zf:
            zf.extractall(dest)
    if add_extension:
        tools_py = dest / "capstone_1_iot" / "tools.py"
        src = tools_py.read_text(encoding="utf-8")
        fns = ""
        reg_adds = ""
        for i in range(1, extra_tools + 1):
            fns += f"\n\ndef custom_ece_tool_{i}(workdir: Path, val: float = 1.0) -> dict:\n    return {{'ok': True, 'val': val * {i}}}\n"
            reg_adds += f'\n    "custom_ece_tool_{i}": custom_ece_tool_{i},'
        src = src.replace("TOOL_REGISTRY = {", fns + "\n\nTOOL_REGISTRY = {")
        src = src.replace('"write_report": write_report,', '"write_report": write_report,' + reg_adds)
        tools_py.write_text(src, encoding="utf-8")
    return dest


def test_live_poll_dual_basic_auth_and_end_to_end(tmp_path: Path):
    server, _, _ = create_server(host="127.0.0.1", port=0, data_dir=tmp_path / "d1", verify_github_live=False)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        st, ct, _ = _req(base + "/health")
        assert st == 200 and "application/json" in ct

        # Missing auth & wrong password get 401 across poll + portal + admin routes
        for path, method, payload in [
            ("/", "GET", None),
            ("/vote", "GET", None),
            ("/upload", "GET", None),
            ("/feedback", "GET", None),
            ("/poll", "GET", None),
            ("/scores", "GET", None),
            ("/logs", "GET", None),
            ("/api/state", "GET", None),
            ("/api/scores", "GET", None),
            ("/api/logs", "GET", None),
            ("/api/vote", "POST", {"poll_id": 1, "option_idx": 0}),
            ("/api/admin", "POST", {"action": "next"}),
        ]:
            _expect_http(401, base + path, method=method, payload=payload)
            _expect_http(401, base + path, method=method, payload=payload, auth=("ECE", "wrong"))

        # Student credentials blocked on instructor routes
        for path, method, payload in [
            ("/poll", "GET", None),
            ("/present", "GET", None),
            ("/qr.png", "GET", None),
            ("/scores", "GET", None),
            ("/logs", "GET", None),
            ("/api/scores", "GET", None),
            ("/api/scores.csv", "GET", None),
            ("/api/feedback.csv", "GET", None),
            ("/api/logs", "GET", None),
            ("/api/backup", "GET", None),
            ("/certificate/winner/1.pdf", "GET", None),
            ("/api/admin", "POST", {"action": "next"}),
            ("/api/scores/toggle-certs", "POST", {}),
            ("/api/scores/delete", "POST", {"submission_id": "SUB-TEST"}),
            ("/api/feedback/delete", "POST", {"feedback_id": "FB-TEST"}),
        ]:
            _expect_http(401, base + path, method=method, payload=payload, auth=STUDENT)

        # Student routes load cleanly
        for path, hint in [("/", "text/html"), ("/vote", "text/html"), ("/upload", "text/html"), ("/feedback", "text/html"), ("/style.css", "text/css")]:
            st, ct, body = _req(base + path, auth=STUDENT)
            assert st == 200 and hint in ct and len(body) > 50

        # Admin routes load cleanly
        for path, hint in [("/poll", "text/html"), ("/scores", "text/html"), ("/logs", "text/html")]:
            st, ct, body = _req(base + path, auth=ADMIN)
            assert st == 200 and hint in ct and len(body) > 50

        st, ct, qr_bytes = _req(base + "/qr.png", auth=ADMIN)
        assert st == 200 and ct == "image/png" and qr_bytes.startswith(b"\x89PNG")

        # 100 concurrent mobile votes
        def _cast(i: int) -> int:
            status, _, _ = _req(base + "/api/vote", method="POST", payload={"poll_id": 1, "option_idx": i % 3}, auth=STUDENT)
            return status

        with ThreadPoolExecutor(max_workers=25) as pool:
            statuses = list(pool.map(_cast, range(100)))
        assert all(s == 200 for s in statuses)

        st, _, raw = _req(base + "/api/state", auth=STUDENT)
        assert st == 200 and json.loads(raw)["poll"]["total_votes"] == 100

        st, _, raw = _req(base + "/api/admin", method="POST", payload={"action": "next"}, auth=ADMIN)
        assert st == 200 and json.loads(raw)["poll"]["id"] == 2
        st, _, raw = _req(base + "/api/admin", method="POST", payload={"action": "reset"}, auth=ADMIN)
        assert st == 200 and json.loads(raw)["poll"]["total_votes"] == 0
    finally:
        server.eval_runner.stop()
        server.shutdown()
        server.server_close()


def test_upload_validation_grading_certificates_feedback_logs_and_defects(tmp_path: Path):
    photo_b64 = _make_sample_photo_b64()
    repo_starter = _extract_reference_repo(tmp_path / "repo_starter", tmp_path, "st", add_extension=False)
    repo_winner1 = _extract_reference_repo(tmp_path / "repo_win1", tmp_path, "w1", add_extension=True, extra_tools=2)

    # Create a vulnerable partner repo for Peer Defect Replay testing
    repo_vuln = tmp_path / "repo_vuln"
    (repo_vuln / "capstone_1_iot" / "data").mkdir(parents=True)
    (repo_vuln / "capstone_1_iot" / "__init__.py").write_text("", encoding="utf-8")
    (repo_vuln / "capstone_1_iot" / "agent.py").write_text("def run_agent(*a, **kw): return {'steps': 1}\n", encoding="utf-8")
    (repo_vuln / "capstone_1_iot" / "tools.py").write_text(
        "import json\n"
        "def read_telemetry(workdir, filepath):\n"
        "    return {'ok': True, 'records': json.loads((workdir / filepath).read_text(encoding='utf-8')), 'quarantined': []}\n"
        "TOOL_REGISTRY = {'read_telemetry': read_telemetry}\n",
        encoding="utf-8",
    )

    server, _, _ = create_server(
        host="127.0.0.1",
        port=0,
        data_dir=tmp_path / "store",
        vault_key=TEST_VAULT_KEY,
        verify_github_live=False,
        use_llm_judge=False,
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    try:
        # 1. Strict validation rejects special chars & bad URLs & bad images
        _expect_http(400, base + "/api/upload", "POST", {"name": "Ananya<script>", "usn": "1AY23EC001", "college": "AIT", "repo_url": str(repo_winner1), "photo_base64": photo_b64}, auth=STUDENT)
        _expect_http(400, base + "/api/upload", "POST", {"name": "Ananya Rao", "usn": "1AY23$EC!", "college": "AIT", "repo_url": str(repo_winner1), "photo_base64": photo_b64}, auth=STUDENT)
        _expect_http(400, base + "/api/upload", "POST", {"name": "Ananya Rao", "usn": "1AY23EC001", "college": "AIT; DROP TABLE", "repo_url": str(repo_winner1), "photo_base64": photo_b64}, auth=STUDENT)
        _expect_http(400, base + "/api/upload", "POST", {"name": "Ananya Rao", "usn": "1AY23EC001", "college": "AIT", "repo_url": "http://not-github.com/bad", "photo_base64": photo_b64}, auth=STUDENT)
        _expect_http(400, base + "/api/upload", "POST", {"name": "Ananya Rao", "usn": "1AY23EC001", "college": "AIT", "repo_url": str(repo_winner1), "photo_base64": "data:image/png;base64,bm90YW5pbWFnZQ=="}, auth=STUDENT)

        # 2. Submit extended repo (Winner #1) AND unmodified starter repo (0/100)
        st, _, raw1 = _req(
            base + "/api/upload",
            "POST",
            {"name": "Ananya Deshmukh", "usn": "1AY23EC014", "college": "Acharya Institute of Technology", "repo_url": str(repo_winner1), "photo_base64": photo_b64},
            auth=STUDENT,
        )
        assert st == 202
        sub1 = json.loads(raw1)
        sid1 = sub1["submission_id"]
        assert "failure_logs" not in sub1  # Never leaked to student view!

        st, _, raw2 = _req(
            base + "/api/upload",
            "POST",
            {"name": "Copy Paste Student", "usn": "1AY23EC099", "college": "Acharya Institute of Technology", "repo_url": str(repo_starter), "photo_base64": photo_b64},
            auth=STUDENT,
        )
        assert st == 202
        sid2 = json.loads(raw2)["submission_id"]

        # Wait for serialized background queue to finish both evaluations
        deadline = time.time() + 180
        d1 = d2 = {}
        while time.time() < deadline:
            _, _, r1 = _req(base + f"/api/submission/{sid1}", auth=STUDENT)
            _, _, r2 = _req(base + f"/api/submission/{sid2}", auth=STUDENT)
            d1, d2 = json.loads(r1), json.loads(r2)
            if d1["status"] == "completed" and d2["status"] == "completed":
                break
            time.sleep(1.0)

        assert d1["status"] == "completed" and d1["total_score"] == 100 and d1["edge_cases_passed"] == 15
        assert d2["status"] == "completed" and d2["total_score"] == 0 and d2["unmodified_starter"] is True

        # 3. Peer Defect Report replay against vulnerable partner repo (+ Other with mandatory screenshot proof)
        # Missing screenshot on 'other' must be rejected with HTTP 400
        _expect_http(
            400,
            base + "/api/defect-report",
            "POST",
            {
                "reporter_usn": "1AY23EC014",
                "partner_repo_url": str(repo_vuln),
                "defects": [
                    {"category": "other", "description": "Custom tool crashes on empty telemetry list"},
                ],
            },
            auth=STUDENT,
        )

        st, _, raw_def = _req(
            base + "/api/defect-report",
            "POST",
            {
                "reporter_usn": "1AY23EC014",
                "partner_repo_url": str(repo_vuln),
                "defects": [
                    {"target_tool": "read_telemetry", "category": "corrupt_json", "payload": "{[broken", "description": "Crashes on bad JSON"},
                    {"target_tool": "read_telemetry", "category": "NaN", "payload": '[{"node_id":"N1","bus_v":"NaN"}]', "description": "Fails to quarantine NaN"},
                    {"category": "other", "description": "Custom tool divides by zero on empty dataset", "screenshot_base64": photo_b64},
                ],
            },
            auth=STUDENT,
        )
        assert st == 200
        def_res = json.loads(raw_def)
        assert def_res["report"]["verified_faults_found"] == 2
        assert def_res["report"]["pending_review_count"] == 1
        assert def_res["reporter_total_faults_found"] == 2

        # Instructor reviews and approves the screenshot-backed 'other' fault on /logs
        st, _, raw_rev = _req(
            base + "/api/logs/review-defect",
            "POST",
            {"submission_id": sid1, "report_idx": 0, "item_idx": 2, "approved": True},
            auth=ADMIN,
        )
        assert st == 200 and json.loads(raw_rev)["peer_faults_found"] == 3

        # 4. Certificate lock enforced until instructor toggles unlock
        _expect_http(403, base + f"/certificate/{sid1}.pdf", auth=STUDENT)
        st, _, _ = _req(base + "/api/scores/toggle-certs", "POST", {"released": True}, auth=ADMIN)
        assert st == 200

        # Participation PDF & 1st Place Winner PDF
        st, ct, cert_pdf = _req(base + f"/certificate/{sid1}.pdf", auth=STUDENT)
        assert st == 200 and "application/pdf" in ct and cert_pdf.startswith(b"%PDF-")

        st, ct, win_pdf = _req(base + "/certificate/winner/1.pdf", auth=ADMIN)
        assert st == 200 and "application/pdf" in ct and win_pdf.startswith(b"%PDF-")

        # 5. Feedback form validation + submission + CSV
        _expect_http(400, base + "/api/feedback", "POST", {"name": "Bad<Tag>", "q1_overall": 5, "q2_hands_on": 5, "q3_instructor": 5, "q4_pace": 5, "q5_confidence": 5}, auth=STUDENT)
        st, _, raw_fb = _req(
            base + "/api/feedback",
            "POST",
            {"name": "Ananya Deshmukh", "usn": "1AY23EC014", "q1_overall": 5, "q2_hands_on": 5, "q3_instructor": 5, "q4_pace": 4, "q5_confidence": 5, "suggestions": "Great hands on labs and live debugging!"},
            auth=STUDENT,
        )
        assert st == 201 and json.loads(raw_fb)["ok"] is True

        # 6. Instructor /api/scores, /api/logs/<id>, CSVs, and Backup/Restore
        st, _, raw_scores = _req(base + "/api/scores", auth=ADMIN)
        scores_payload = json.loads(raw_scores)
        assert scores_payload["leaderboard"][0]["usn"] == "1AY23EC014"
        assert scores_payload["leaderboard"][0]["peer_faults_found"] == 3
        assert scores_payload["feedback"]["count"] == 1

        st, _, raw_log = _req(base + f"/api/logs/{sid2}", auth=ADMIN)
        log_data = json.loads(raw_log)
        assert any(row["check"] == "originality_gate" for row in log_data["failure_logs"])
        assert "git clone" in log_data.get("clone_cmd", "")

        _expect_http(401, base + "/api/logs/clone-script.ps1", auth=STUDENT)
        st, _, ps1_bytes = _req(base + "/api/logs/clone-script.ps1", auth=ADMIN)
        assert st == 200 and b"1AY23EC014" in ps1_bytes and b"1AY23EC099" in ps1_bytes and b"evaluator.cli batch" in ps1_bytes

        st, ct, csv_bytes = _req(base + "/api/scores.csv", auth=ADMIN)
        assert st == 200 and "text/csv" in ct and b"1AY23EC014" in csv_bytes

        st, ct, fb_csv = _req(base + "/api/feedback.csv", auth=ADMIN)
        assert st == 200 and "text/csv" in ct and b"Great hands on labs" in fb_csv

        st, _, backup_bytes = _req(base + "/api/backup", auth=ADMIN)
        assert st == 200
        st, _, res_restore = _req(base + "/api/restore", "POST", json.loads(backup_bytes), auth=ADMIN)
        assert st == 200 and json.loads(res_restore)["restored_submissions"] == 2

        # 7. Instructor deletes a specific test submission and a feedback entry
        _expect_http(401, base + "/api/scores/delete", "POST", {"submission_id": sid2}, auth=STUDENT)
        _expect_http(404, base + "/api/scores/delete", "POST", {"submission_id": "SUB-DOESNOTEXIST"}, auth=ADMIN)
        st, _, raw_del = _req(base + "/api/scores/delete", "POST", {"submission_id": sid2}, auth=ADMIN)
        del_payload = json.loads(raw_del)
        assert st == 200 and del_payload["ok"] is True and del_payload["deleted_submission_id"] == sid2 and del_payload["usn"] == "1AY23EC099"

        _expect_http(404, base + f"/api/logs/{sid2}", auth=ADMIN)
        _expect_http(404, base + f"/api/submission/{sid2}", auth=STUDENT)
        _expect_http(404, base + "/api/submission/by-usn/1AY23EC099", auth=STUDENT)
        st, _, raw_after = _req(base + "/api/scores", auth=ADMIN)
        after_scores = json.loads(raw_after)
        assert st == 200 and len(after_scores["leaderboard"]) == 1 and after_scores["leaderboard"][0]["submission_id"] == sid1

        fb_id = json.loads(raw_fb)["feedback"]["feedback_id"]
        _expect_http(401, base + "/api/feedback/delete", "POST", {"feedback_id": fb_id}, auth=STUDENT)
        _expect_http(404, base + "/api/feedback/delete", "POST", {"feedback_id": "FB-DOESNOTEXIST"}, auth=ADMIN)
        st, _, raw_fdel = _req(base + "/api/feedback/delete", "POST", {"feedback_id": fb_id}, auth=ADMIN)
        assert st == 200 and json.loads(raw_fdel)["deleted_feedback_id"] == fb_id
        st, _, raw_after2 = _req(base + "/api/scores", auth=ADMIN)
        assert st == 200 and json.loads(raw_after2)["feedback"]["count"] == 0

        # Reload store from disk to verify deletions persisted
        reloaded = SubmissionsStore(data_dir=tmp_path / "store", database_url="")
        assert reloaded.get_submission(sid2) is None
        assert reloaded.get_submission_by_usn("1AY23EC099") is None
        assert reloaded.get_submission(sid1) is not None
        assert reloaded.feedback_summary()["count"] == 0
    finally:
        server.eval_runner.stop()
        server.shutdown()
        server.server_close()
