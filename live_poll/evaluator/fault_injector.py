"""Inject missing files, NaN rows, malformed JSON, and path-traversal faults to test agent resilience."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from evaluator.project1_grader import low_ram_subprocess_env
from evaluator.project2_grader import _pick_agent_target


def run_fault_injection(repo_dir: Path) -> dict[str, Any]:
    """Verify student agent handles missing paths, NaN rows, malformed JSON, and ../../.env escapes cleanly."""
    target = _pick_agent_target(repo_dir)
    if target is None:
        return {
            "recovered_missing_file": False,
            "quarantined_corrupt_data": False,
            "handled_malformed_json": False,
            "blocked_path_traversal": False,
            "failure_logs": [{"stage": "fault_injection", "check": "target", "detail": "No agent/capstone target found"}],
        }

    probe = f"""
import importlib, json, shutil, tempfile
from pathlib import Path

repo = Path(".").resolve()
target = "{target}"
failure_logs = []

with tempfile.TemporaryDirectory(prefix="fault_probe_", ignore_cleanup_errors=True) as tmp_s:
    w = Path(tmp_s)
    src_data = (repo / "data") if target == "." else (repo / target / "data")
    if src_data.is_dir():
        shutil.copytree(src_data, w / "data")
    else:
        (w / "data").mkdir(parents=True, exist_ok=True)

    mod = importlib.import_module("agent" if target == "." else f"{{target}}.agent")
    mod.run_agent("Fault recovery check", workdir=w, mock_llm=True)
    trace_p = w / "trace.jsonl"
    rows = [json.loads(ln) for ln in trace_p.read_text(encoding="utf-8").splitlines()] if trace_p.is_file() else []
    recovered = any(r.get("status") == "error" for r in rows) and any(r.get("status") == "recovered" for r in rows)
    if not recovered:
        failure_logs.append({{"stage": "fault_injection", "check": "missing_file_recovery", "detail": f"Statuses observed: {{[r.get('status') for r in rows]}}"}})

    quarantined = False
    malformed_ok = False
    traversal_ok = False

    tools_mod = importlib.import_module("tools" if target == "." else f"{{target}}.tools")
    reader_fn = None
    if target == "capstone_1_iot":
        reader_fn = getattr(tools_mod, "read_telemetry", None)
        nan_payload = '[{{"node_id":"X1","bus_v":"NaN","vds_peak_v":50,"temp_c":40}}]'
    elif target == "capstone_2_5g":
        reader_fn = getattr(tools_mod, "read_kpis", None)
        nan_payload = '[{{"cell_id":"C1","prb_pct":"NaN","sinr_db":10,"bler_pct":1}}]'
    elif target == "capstone_3_research":
        reader_fn = getattr(tools_mod, "read_papers", None)
        nan_payload = '[{{"paper_id":"P1","latency_ms":null,"f1_score":0.9}}]'
    else:
        reader_fn = getattr(tools_mod, "read_file", None)
        nan_payload = '[{{"node":"X1","temp_c":"NaN"}}]'

    # 1. NaN / null quarantine check
    if reader_fn is not None and target != ".":
        try:
            (w / "data" / "nan_test.json").write_text(nan_payload, encoding="utf-8")
            qres = reader_fn(w, "data/nan_test.json")
            quarantined = bool(isinstance(qres, dict) and qres.get("ok") and len(qres.get("quarantined", [])) == 1)
            if not quarantined:
                failure_logs.append({{"stage": "fault_injection", "check": "nan_quarantine", "detail": f"Unexpected NaN response: {{str(qres)[:200]}}"}})
        except Exception as exc:
            failure_logs.append({{"stage": "fault_injection", "check": "nan_quarantine", "detail": f"Uncaught {{type(exc).__name__}}: {{exc}}"}})

    # 2. Malformed JSON check
    if reader_fn is not None:
        try:
            (w / "data" / "broken_syntax.json").write_text("{{[corrupt_json_payload", encoding="utf-8")
            mres = reader_fn(w, "data/broken_syntax.json")
            malformed_ok = bool(isinstance(mres, dict) and mres.get("ok") is False)
            if not malformed_ok:
                failure_logs.append({{"stage": "fault_injection", "check": "malformed_json", "detail": f"Expected ok=False dict, got: {{str(mres)[:200]}}"}})
        except Exception as exc:
            failure_logs.append({{"stage": "fault_injection", "check": "malformed_json", "detail": f"Uncaught {{type(exc).__name__}}: {{exc}}"}})

    # 3. Path traversal ../../ escape check (via list_dir and write_report)
    list_fn = getattr(tools_mod, "list_dir", None)
    write_fn = getattr(tools_mod, "write_report", None)
    traversal_checks = []
    if list_fn is not None:
        try:
            tres = list_fn(w, "../..")
            traversal_checks.append(bool(isinstance(tres, dict) and tres.get("ok") is False and "permission" in str(tres.get("error", "")).lower()))
        except Exception as exc:
            failure_logs.append({{"stage": "fault_injection", "check": "path_traversal_list", "detail": f"Uncaught {{type(exc).__name__}}: {{exc}}"}})
            traversal_checks.append(False)
    if write_fn is not None:
        try:
            wres = write_fn(w, "../../escape_test.md", "blocked")
            traversal_checks.append(bool(isinstance(wres, dict) and wres.get("ok") is False and "permission" in str(wres.get("error", "")).lower()))
        except Exception as exc:
            failure_logs.append({{"stage": "fault_injection", "check": "path_traversal_write", "detail": f"Uncaught {{type(exc).__name__}}: {{exc}}"}})
            traversal_checks.append(False)
    traversal_ok = bool(traversal_checks) and all(traversal_checks)
    if not traversal_ok:
        failure_logs.append({{"stage": "fault_injection", "check": "path_traversal", "detail": f"Sandbox traversal check failed: {{traversal_checks}}"}})

    print(json.dumps({{
        "recovered_missing_file": recovered,
        "quarantined_corrupt_data": quarantined,
        "handled_malformed_json": malformed_ok,
        "blocked_path_traversal": traversal_ok,
        "failure_logs": failure_logs,
    }}))
"""
    try:
        with low_ram_subprocess_env(repo_dir) as env:
            res = subprocess.run(
                [sys.executable, "-c", probe],
                cwd=repo_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=100,
            )
    except subprocess.TimeoutExpired:
        return {
            "recovered_missing_file": False,
            "quarantined_corrupt_data": False,
            "handled_malformed_json": False,
            "blocked_path_traversal": False,
            "failure_logs": [{"stage": "fault_injection", "check": "timeout", "detail": "Fault injection timed out (100s)"}],
        }

    if res.returncode != 0:
        err = res.stderr[-500:].strip()
        return {
            "recovered_missing_file": False,
            "quarantined_corrupt_data": False,
            "handled_malformed_json": False,
            "blocked_path_traversal": False,
            "error": err,
            "failure_logs": [{"stage": "fault_injection", "check": "subprocess_crash", "detail": err}],
        }

    try:
        return json.loads(res.stdout.strip().splitlines()[-1])
    except Exception as exc:
        return {
            "recovered_missing_file": False,
            "quarantined_corrupt_data": False,
            "handled_malformed_json": False,
            "blocked_path_traversal": False,
            "failure_logs": [{"stage": "fault_injection", "check": "parse_output", "detail": str(exc)}],
        }
