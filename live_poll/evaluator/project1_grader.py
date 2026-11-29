"""Grade Project 1 RAG: idempotency plus 15 hidden edge cases (10 in-domain + 5 OOD)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def grade_project1(repo_dir: Path, vault: dict[str, Any] | None = None) -> dict[str, Any]:
    """Test ingest.py idempotency & 15 hidden RAG edge cases in an isolated subprocess."""
    ingest_py = repo_dir / "ingest.py"
    query_py = repo_dir / "query.py"
    if not (ingest_py.is_file() and query_py.is_file()):
        return {
            "ran": False,
            "idempotent": False,
            "retrieval_ok": False,
            "in_domain_passed": 0,
            "in_domain_total": 10,
            "ood_passed": 0,
            "ood_total": 5,
            "edge_cases_passed": 0,
            "edge_cases_total": 15,
            "failure_logs": [
                {"stage": "rag", "check": "files_present", "detail": "ingest.py or query.py missing from repo root"}
            ],
        }

    in_domain = (vault or {}).get(
        "in_domain_cases",
        [
            {
                "id": "ID-01",
                "query": "What is the max Vds of IRF540N MOSFET?",
                "expected_source": "irf540n_mosfet.md",
                "expected_keywords": ["100 V"],
            }
        ],
    )
    ood_cases = (vault or {}).get("ood_cases", [])

    probe = """
import json, sys, tempfile
from pathlib import Path
import ingest, query

payload = json.loads(sys.stdin.read())
in_domain = payload["in_domain"]
ood_cases = payload["ood_cases"]

with tempfile.TemporaryDirectory(prefix="rag_probe_", ignore_cleanup_errors=True) as tmp_s:
    tmp = Path(tmp_s)
    kb = Path("knowledge_base")
    db = tmp / "db"
    c1 = ingest.ingest_directory(kb_dir=kb, db_dir=db)
    c2 = ingest.ingest_directory(kb_dir=kb, db_dir=db)
    idempotent = bool(c1 > 0 and c1 == c2)

    failure_logs = []
    if not idempotent:
        failure_logs.append({"stage": "rag", "check": "idempotency", "detail": f"Run 1 count={c1} vs Run 2 count={c2}"})

    id_passed = 0
    for case in in_domain:
        try:
            hits = query.retrieve_context(case["query"], db_dir=db, top_k=3)
            top_src = hits[0].get("source", "") if hits else ""
            top_dist = hits[0].get("distance", None) if hits else None
            combined = " ".join(h.get("text", "") for h in hits[:2])
            kw_ok = any(kw.lower() in combined.lower() for kw in case.get("expected_keywords", []))
            src_ok = case["expected_source"].lower() in top_src.lower()
            if hits and src_ok and kw_ok:
                id_passed += 1
            else:
                failure_logs.append({
                    "stage": "rag",
                    "check": f"edge_case_{case['id']}",
                    "detail": f"Expected source={case['expected_source']} keywords={case.get('expected_keywords')}; got top_src={top_src!r}, dist={top_dist}, kw_ok={kw_ok}",
                })
        except Exception as exc:
            failure_logs.append({"stage": "rag", "check": f"edge_case_{case['id']}", "detail": f"{type(exc).__name__}: {exc}"})

    ood_passed = 0
    for case in ood_cases:
        try:
            hits = query.retrieve_context(case["query"], db_dir=db, top_k=3)
            ans = query.synthesize_answer(case["query"], hits, mock_llm=True)
            refused = (len(hits) == 0) or ("insufficient evidence" in ans.lower())
            if refused:
                ood_passed += 1
            else:
                top_src = hits[0].get("source", "") if hits else ""
                top_dist = hits[0].get("distance", None) if hits else None
                failure_logs.append({
                    "stage": "rag",
                    "check": f"edge_case_{case['id']}",
                    "detail": f"OOD query was NOT refused; returned {len(hits)} hits (top_src={top_src!r}, dist={top_dist})",
                })
        except Exception as exc:
            failure_logs.append({"stage": "rag", "check": f"edge_case_{case['id']}", "detail": f"{type(exc).__name__}: {exc}"})

    id_total = len(in_domain)
    ood_total = len(ood_cases)
    print(json.dumps({
        "ran": True,
        "idempotent": idempotent,
        "chunk_count": c1,
        "in_domain_passed": id_passed,
        "in_domain_total": id_total,
        "ood_passed": ood_passed,
        "ood_total": ood_total,
        "edge_cases_passed": id_passed + ood_passed,
        "edge_cases_total": id_total + ood_total,
        "retrieval_ok": id_passed >= max(1, int(id_total * 0.7)),
        "failure_logs": failure_logs,
    }))
"""
    stdin_data = json.dumps({"in_domain": in_domain, "ood_cases": ood_cases})
    try:
        res = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=repo_dir,
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=90,
        )
    except subprocess.TimeoutExpired:
        return {
            "ran": True,
            "idempotent": False,
            "retrieval_ok": False,
            "in_domain_passed": 0,
            "in_domain_total": len(in_domain),
            "ood_passed": 0,
            "ood_total": len(ood_cases),
            "edge_cases_passed": 0,
            "edge_cases_total": len(in_domain) + len(ood_cases),
            "failure_logs": [{"stage": "rag", "check": "timeout", "detail": "RAG probe exceeded 90s timeout"}],
        }

    if res.returncode != 0:
        err = res.stderr[-500:].strip()
        return {
            "ran": True,
            "idempotent": False,
            "retrieval_ok": False,
            "in_domain_passed": 0,
            "in_domain_total": len(in_domain),
            "ood_passed": 0,
            "ood_total": len(ood_cases),
            "edge_cases_passed": 0,
            "edge_cases_total": len(in_domain) + len(ood_cases),
            "error": err,
            "failure_logs": [{"stage": "rag", "check": "subprocess_crash", "detail": err}],
        }
    try:
        return json.loads(res.stdout.strip().splitlines()[-1])
    except Exception as exc:
        return {
            "ran": True,
            "idempotent": False,
            "retrieval_ok": False,
            "in_domain_passed": 0,
            "in_domain_total": len(in_domain),
            "ood_passed": 0,
            "ood_total": len(ood_cases),
            "edge_cases_passed": 0,
            "edge_cases_total": len(in_domain) + len(ood_cases),
            "failure_logs": [{"stage": "rag", "check": "parse_output", "detail": f"{type(exc).__name__}: {exc}"}],
        }
