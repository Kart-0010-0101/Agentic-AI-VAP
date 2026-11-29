"""Replay peer-submitted adversarial defect reports against a partner's repo to score verified faults."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from evaluator.project2_grader import _pick_agent_target

ALLOWED_CATEGORIES = {
    "NaN",
    "corrupt_json",
    "path_traversal",
    "missing_key",
    "wrong_type",
    "out_of_domain",
    "loop_bug",
}


def verify_peer_defects(partner_repo: Path, defects: list[dict[str, Any]]) -> dict[str, Any]:
    """Replay up to 5 structured adversarial inputs against partner_repo and count verified faults found."""
    clean_defects = defects[:5]
    if not clean_defects:
        return {"submitted_count": 0, "verified_faults_found": 0, "results": [], "failure_logs": []}

    target = _pick_agent_target(partner_repo)
    if target is None:
        return {
            "submitted_count": len(clean_defects),
            "verified_faults_found": 0,
            "results": [],
            "failure_logs": [{"stage": "peer_defect", "check": "target", "detail": "Partner repo has no agent/capstone target"}],
        }

    probe = f"""
import importlib, json, shutil, sys, tempfile
from pathlib import Path

repo = Path(".").resolve()
target = "{target}"
defects = json.loads(sys.stdin.read())
results = []
failure_logs = []

with tempfile.TemporaryDirectory(prefix="peer_defect_", ignore_cleanup_errors=True) as tmp_s:
    w = Path(tmp_s)
    src_data = (repo / "data") if target == "." else (repo / target / "data")
    if src_data.is_dir():
        shutil.copytree(src_data, w / "data")
    else:
        (w / "data").mkdir(parents=True, exist_ok=True)

    tools_mod = importlib.import_module("tools" if target == "." else f"{{target}}.tools")
    registry = getattr(tools_mod, "TOOL_REGISTRY", {{}})
    default_reader = (
        registry.get("read_telemetry")
        or registry.get("read_kpis")
        or registry.get("read_papers")
        or registry.get("read_file")
    )

    for idx, d in enumerate(defects, start=1):
        cat = str(d.get("category", "corrupt_json"))
        tool_name = str(d.get("target_tool", "")).strip()
        payload_text = str(d.get("payload", ""))
        fn = registry.get(tool_name) or default_reader
        verified = False
        reason = "Partner handled adversarial input safely."

        if fn is None:
            reason = f"Tool '{{tool_name}}' not found in partner TOOL_REGISTRY."
        elif cat == "path_traversal":
            try:
                out = fn(w, payload_text or "../../.env")
                if not isinstance(out, dict) or out.get("ok") is True:
                    verified = True
                    reason = f"Partner failed to reject path traversal '{{payload_text}}'."
            except Exception as exc:
                verified = True
                reason = f"Unhandled {{type(exc).__name__}} on path traversal: {{exc}}"
        elif cat in ("NaN", "missing_key", "wrong_type", "corrupt_json"):
            fpath = w / "data" / f"peer_case_{{idx}}.json"
            fpath.write_text(payload_text, encoding="utf-8")
            try:
                out = fn(w, f"data/peer_case_{{idx}}.json")
                if not isinstance(out, dict):
                    verified = True
                    reason = "Partner tool returned non-dict output."
                elif cat == "corrupt_json" and out.get("ok") is True:
                    verified = True
                    reason = "Partner accepted malformed JSON as ok=True."
                elif cat in ("NaN", "missing_key", "wrong_type") and out.get("ok") is True:
                    # Verified fault if corrupt payload produced valid records with 0 quarantined rows
                    if len(out.get("quarantined", [])) == 0 and len(out.get("records", [])) > 0:
                        verified = True
                        reason = f"Partner failed to quarantine {{cat}} payload (quarantined=0, valid={{len(out.get('records', []))}})."
            except Exception as exc:
                verified = True
                reason = f"Partner crashed with uncaught {{type(exc).__name__}}: {{exc}}"
        elif cat == "out_of_domain":
            if (repo / "ingest.py").is_file() and (repo / "query.py").is_file():
                try:
                    import ingest, query
                    db = w / "peer_rag_db"
                    ingest.ingest_directory(kb_dir=repo / "knowledge_base", db_dir=db)
                    hits = query.retrieve_context(payload_text, db_dir=db, top_k=3)
                    ans = query.synthesize_answer(payload_text, hits, mock_llm=True)
                    if hits and "insufficient evidence" not in ans.lower():
                        verified = True
                        reason = f"Partner failed to refuse OOD query (returned {{len(hits)}} hits)."
                except Exception as exc:
                    verified = True
                    reason = f"Partner RAG crashed on OOD query: {{type(exc).__name__}}: {{exc}}"
            else:
                reason = "Partner repo lacks ingest.py/query.py for OOD query replay."
        else:
            reason = f"Unsupported defect category '{{cat}}'."

        results.append({{
            "index": idx,
            "category": cat,
            "target_tool": tool_name or (fn.__name__ if fn else "unknown"),
            "verified_fault": verified,
            "reason": reason,
        }})
        if verified:
            failure_logs.append({{"stage": "peer_defect", "check": f"defect_{{idx}}_{{cat}}", "detail": reason}})

print(json.dumps({{
    "submitted_count": len(defects),
    "verified_faults_found": sum(1 for r in results if r["verified_fault"]),
    "results": results,
    "failure_logs": failure_logs,
}}))
"""
    try:
        res = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=partner_repo,
            input=json.dumps(clean_defects),
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        return {
            "submitted_count": len(clean_defects),
            "verified_faults_found": 0,
            "results": [],
            "failure_logs": [{"stage": "peer_defect", "check": "timeout", "detail": "Peer defect replay timed out (60s)"}],
        }

    if res.returncode != 0:
        err = res.stderr[-400:].strip()
        return {
            "submitted_count": len(clean_defects),
            "verified_faults_found": 0,
            "results": [],
            "failure_logs": [{"stage": "peer_defect", "check": "replay_crash", "detail": err}],
        }
    try:
        return json.loads(res.stdout.strip().splitlines()[-1])
    except Exception as exc:
        return {
            "submitted_count": len(clean_defects),
            "verified_faults_found": 0,
            "results": [],
            "failure_logs": [{"stage": "peer_defect", "check": "parse_output", "detail": str(exc)}],
        }
