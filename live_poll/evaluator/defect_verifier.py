"""Replay peer-submitted adversarial defect reports against a partner's repo and handle 'other' screenshot-backed faults."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from evaluator.project1_grader import _low_cpu_env
from evaluator.project2_grader import _pick_agent_target

ALLOWED_CATEGORIES = {
    "NaN",
    "corrupt_json",
    "path_traversal",
    "missing_key",
    "wrong_type",
    "out_of_domain",
    "loop_bug",
    "other",
}


def verify_peer_defects(partner_repo: Path, defects: list[dict[str, Any]]) -> dict[str, Any]:
    """Replay structured adversarial inputs against partner_repo and record 'other' screenshot-backed faults."""
    clean_defects = defects[:5]
    if not clean_defects:
        return {
            "submitted_count": 0,
            "verified_faults_found": 0,
            "pending_review_count": 0,
            "results": [],
            "failure_logs": [],
        }

    # Separate automated sandbox cases from custom 'other' screenshot-backed faults
    auto_items: list[tuple[int, dict[str, Any]]] = []
    other_results: dict[int, dict[str, Any]] = {}
    extra_logs: list[dict[str, Any]] = []

    for idx, d in enumerate(clean_defects, start=1):
        cat = str(d.get("category", "corrupt_json")).strip()
        if cat == "other":
            desc = str(d.get("description", "")).strip()
            shot = str(d.get("screenshot_b64", "")).strip()
            other_results[idx] = {
                "index": idx,
                "category": "other",
                "target_tool": str(d.get("target_tool", "")).strip() or "custom_fault",
                "payload": str(d.get("payload", "")),
                "description": desc,
                "screenshot_b64": shot,
                "verified_fault": False,
                "pending_review": True,
                "review_status": "pending",
                "reason": "Custom fault with error screenshot — awaiting instructor verification on /logs.",
            }
            extra_logs.append({
                "stage": "peer_defect",
                "check": f"defect_{idx}_other_pending",
                "detail": f"Custom fault reported (screenshot attached): {desc[:200]}",
            })
        else:
            auto_items.append((idx, d))

    auto_results: dict[int, dict[str, Any]] = {}
    if auto_items:
        target = _pick_agent_target(partner_repo)
        if target is None:
            for idx, d in auto_items:
                auto_results[idx] = {
                    "index": idx,
                    "category": str(d.get("category", "corrupt_json")),
                    "target_tool": str(d.get("target_tool", "")).strip() or "unknown",
                    "payload": str(d.get("payload", "")),
                    "description": str(d.get("description", "")),
                    "screenshot_b64": str(d.get("screenshot_b64", "")),
                    "verified_fault": False,
                    "pending_review": False,
                    "review_status": "auto_checked",
                    "reason": "Partner repo has no agent/capstone target.",
                }
            extra_logs.append({"stage": "peer_defect", "check": "target", "detail": "Partner repo has no agent/capstone target"})
        else:
            probe = f"""
import importlib, inspect, json, shutil, sys, tempfile
from pathlib import Path

repo = Path(".").resolve()
target = "{target}"
items = json.loads(sys.stdin.read())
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

    for entry in items:
        idx = entry["idx"]
        d = entry["defect"]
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
                sig = inspect.signature(fn)
                if len(sig.parameters) >= 3 or (tool_name == "write_report"):
                    out = fn(w, payload_text or "../../escape_test.md", "peer_red_team_probe")
                else:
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
            "payload": payload_text,
            "description": str(d.get("description", "")),
            "verified_fault": verified,
            "pending_review": False,
            "review_status": "auto_verified" if verified else "not_reproduced",
            "reason": reason,
        }})
        if verified:
            failure_logs.append({{"stage": "peer_defect", "check": f"defect_{{idx}}_{{cat}}", "detail": reason}})

print(json.dumps({{"results": results, "failure_logs": failure_logs}}))
"""
            # Strip screenshot_b64 from stdin passed to subprocess to keep IPC tiny, re-attach afterward
            ipc_items = [
                {
                    "idx": idx,
                    "defect": {k: v for k, v in d.items() if k != "screenshot_b64"},
                }
                for idx, d in auto_items
            ]
            shots_by_idx = {idx: str(d.get("screenshot_b64", "")) for idx, d in auto_items}
            try:
                res = subprocess.run(
                    [sys.executable, "-c", probe],
                    cwd=partner_repo,
                    env=_low_cpu_env(),
                    input=json.dumps(ipc_items),
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                if res.returncode == 0:
                    parsed = json.loads(res.stdout.strip().splitlines()[-1])
                    for r in parsed.get("results", []):
                        r["screenshot_b64"] = shots_by_idx.get(r["index"], "")
                        auto_results[r["index"]] = r
                    extra_logs.extend(parsed.get("failure_logs", []))
                else:
                    err = res.stderr[-400:].strip()
                    extra_logs.append({"stage": "peer_defect", "check": "replay_crash", "detail": err})
            except subprocess.TimeoutExpired:
                extra_logs.append({"stage": "peer_defect", "check": "timeout", "detail": "Peer defect replay timed out (120s)"})
            except Exception as exc:
                extra_logs.append({"stage": "peer_defect", "check": "parse_output", "detail": str(exc)})

    merged: list[dict[str, Any]] = []
    for idx in range(1, len(clean_defects) + 1):
        if idx in auto_results:
            merged.append(auto_results[idx])
        elif idx in other_results:
            merged.append(other_results[idx])

    return {
        "submitted_count": len(clean_defects),
        "verified_faults_found": sum(1 for r in merged if r.get("verified_fault")),
        "pending_review_count": sum(1 for r in merged if r.get("pending_review")),
        "results": merged,
        "failure_logs": extra_logs,
    }
