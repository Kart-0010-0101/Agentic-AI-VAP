"""Grade one submission (hybrid deterministic + LLM judge) or a full cohort folder into CSV."""

from __future__ import annotations

import csv
import gc
import shutil
from pathlib import Path
from typing import Any

from evaluator.crypto_vault import DEFAULT_VAULT_PATH, load_hidden_vault
from evaluator.fault_injector import run_fault_injection
from evaluator.groq_pool import GroqKeyPool
from evaluator.llm_judge import build_sanitized_telemetry, judge_submission_with_llm
from evaluator.project1_grader import grade_project1
from evaluator.project2_grader import grade_project2
from evaluator.repo_loader import load_submission
from evaluator.report_generator import write_evaluation_reports
from evaluator.rubric import compute_score
from evaluator.static_audit import audit_repository


def _try_load_vault(vault_path: Path | None = None, vault_key: str | None = None) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    try:
        return load_hidden_vault(enc_path=vault_path or DEFAULT_VAULT_PATH, secret_key=vault_key), []
    except Exception as exc:
        return None, [{"stage": "vault", "check": "hidden_cases", "detail": f"Vault unavailable ({exc}); using fallback single RAG check"}]


def evaluate_submission(
    source: str | Path,
    student_name: str | None = None,
    out_dir: Path | None = None,
    *,
    allow_reference: bool = False,
    use_llm_judge: bool = False,
    run_live_probe: bool = False,
    vault_path: Path | None = None,
    vault_key: str | None = None,
    groq_pool: GroqKeyPool | None = None,
) -> dict[str, Any]:
    workspace, is_temp = load_submission(source)
    name = student_name or Path(str(source).rstrip("/\\")).name

    try:
        vault, vault_logs = _try_load_vault(vault_path=vault_path, vault_key=vault_key)
        pool = groq_pool if groq_pool is not None else (GroqKeyPool() if (use_llm_judge or run_live_probe) else None)
        print(f"[EVAL] {name}: static audit...", flush=True)
        static_res = audit_repository(workspace, vault=vault)
        if static_res.get("unmodified_starter_code") and not allow_reference:
            # Fast-fail unmodified starter code (0/100) without spawning heavy ChromaDB/ONNX subprocesses!
            print(f"[EVAL] {name}: unmodified starter detected -> fast-fail 0/100 (skipping heavy probes)", flush=True)
            rag_res = {
                "ran": False,
                "idempotent": False,
                "retrieval_ok": False,
                "in_domain_passed": 0,
                "in_domain_total": 10,
                "ood_passed": 0,
                "ood_total": 5,
                "edge_cases_passed": 0,
                "edge_cases_total": 15,
                "failure_logs": [],
            }
            agent_res = {
                "ran": False,
                "trace_valid": False,
                "cross_session_speedup": False,
                "recalled_precedents": 0,
                "run1_steps": 0,
                "run2_steps": 0,
                "speedup_pct": 0.0,
                "live_groq_verified": False,
                "student_pytest_ok": False,
                "failure_logs": [],
            }
            fault_res = {
                "recovered_missing_file": False,
                "quarantined_corrupt_data": False,
                "handled_malformed_json": False,
                "blocked_path_traversal": False,
                "failure_logs": [],
            }
        else:
            print(f"[EVAL] {name}: project1 RAG...", flush=True)
            rag_res = grade_project1(workspace, vault=vault, pool=pool, run_live_probe=run_live_probe)
            gc.collect()
            print(f"[EVAL] {name}: project2 agent/pytest...", flush=True)
            agent_res = grade_project2(workspace, pool=pool, run_live_probe=run_live_probe)
            gc.collect()
            print(f"[EVAL] {name}: fault injection...", flush=True)
            fault_res = run_fault_injection(workspace)
            gc.collect()
        score = compute_score(static_res, rag_res, agent_res, fault_res, allow_reference=allow_reference)

        telemetry = build_sanitized_telemetry(static_res, rag_res, agent_res, fault_res, score)
        llm_eval = judge_submission_with_llm(telemetry, pool=pool, use_llm=use_llm_judge)

        # Aggregate all instructor-facing failure logs across every stage
        failure_logs: list[dict[str, Any]] = []
        failure_logs.extend(vault_logs)
        for part in (static_res, rag_res, agent_res, fault_res):
            failure_logs.extend(part.get("failure_logs", []))

        payload = {
            "student": name,
            "score": score,
            "telemetry": telemetry,
            "llm_judge": llm_eval,
            "static": static_res,
            "rag": rag_res,
            "agent": agent_res,
            "fault": fault_res,
            "failure_logs": failure_logs,
        }
        if out_dir is not None:
            write_evaluation_reports(name, payload, out_dir)
        return payload
    finally:
        if is_temp:
            shutil.rmtree(workspace, ignore_errors=True)


def batch_grade_directory(
    submissions_root: Path,
    out_csv: Path,
    reports_dir: Path | None = None,
    *,
    allow_reference: bool = False,
    use_llm_judge: bool = False,
    run_live_probe: bool = False,
    vault_path: Path | None = None,
    vault_key: str | None = None,
) -> Path:
    pool = GroqKeyPool() if (use_llm_judge or run_live_probe) else None
    results = []
    for sub in sorted(submissions_root.iterdir()):
        if sub.is_dir() and not sub.name.startswith("."):
            results.append(
                evaluate_submission(
                    sub,
                    student_name=sub.name,
                    out_dir=reports_dir or out_csv.parent,
                    allow_reference=allow_reference,
                    use_llm_judge=use_llm_judge,
                    run_live_probe=run_live_probe,
                    vault_path=vault_path,
                    vault_key=vault_key,
                    groq_pool=pool,
                )
            )

    results.sort(
        key=lambda r: (
            r["score"]["total_score"],
            r["agent"].get("speedup_pct", 0.0),
            r["static"].get("custom_tool_count", 0),
        ),
        reverse=True,
    )
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "rank",
            "student",
            "total_score",
            "grade",
            "edge_cases",
            "custom_tools",
            "react_loop",
            "secret_clean",
            "unmodified_starter",
            "llm_tier",
            "top_deduction",
        ])
        for rank, r in enumerate(results, start=1):
            sc = r["score"]
            writer.writerow([
                rank,
                r["student"],
                sc["total_score"],
                sc["grade"],
                f"{sc['edge_cases_passed']}/{sc['edge_cases_total']}",
                r["static"].get("custom_tool_count", 0),
                r["static"]["has_react_loop"],
                r["static"]["secret_hygiene_ok"],
                r["static"].get("unmodified_starter_code", False),
                r["llm_judge"].get("quality_tier", ""),
                sc["deductions"][0] if sc["deductions"] else "None",
            ])
    return out_csv
