"""Calculate 100-point scores with starter-code 0-point guard and 15 hidden edge cases."""

from __future__ import annotations

from typing import Any


def compute_score(
    static_res: dict[str, Any],
    rag_res: dict[str, Any],
    agent_res: dict[str, Any],
    fault_res: dict[str, Any],
    *,
    allow_reference: bool = False,
) -> dict[str, Any]:
    breakdown = {
        "rag_pipeline_25": 0,
        "react_loop_20": 0,
        "fault_recovery_25": 0,
        "episodic_memory_20": 0,
        "hygiene_and_docs_10": 0,
    }
    deductions: list[str] = []

    edge_passed = int(rag_res.get("edge_cases_passed", 0))
    edge_total = int(rag_res.get("edge_cases_total", 15))

    # Strict Originality Gate: unmodified starter repository gets 0/100
    if static_res.get("unmodified_starter_code") and not allow_reference:
        return {
            "total_score": 0,
            "max_score": 100,
            "grade": "FAIL",
            "unmodified_starter_disqualified": True,
            "edge_cases_passed": edge_passed,
            "edge_cases_total": edge_total,
            "breakdown": breakdown,
            "deductions": [
                "DISQUALIFIED (0/100): Unmodified starter repository detected. "
                "Add custom tools, expanded data/specs, fault handling, and unit tests before resubmitting."
            ],
        }

    # 1. RAG Pipeline (25 pts): 8 idempotent + 12 in-domain (10 cases) + 5 OOD refusals (5 cases)
    if rag_res.get("ran"):
        if rag_res.get("idempotent"):
            breakdown["rag_pipeline_25"] += 8
        else:
            deductions.append("RAG ingestion failed idempotency check (-8)")

        id_total = max(1, int(rag_res.get("in_domain_total", 10)))
        id_passed = int(rag_res.get("in_domain_passed", 0))
        id_pts = round(12 * id_passed / id_total)
        breakdown["rag_pipeline_25"] += id_pts
        if id_passed < id_total:
            deductions.append(f"Hidden in-domain RAG edge cases: {id_passed}/{id_total} passed (-{12 - id_pts})")

        ood_total = int(rag_res.get("ood_total", 5))
        ood_passed = int(rag_res.get("ood_passed", 0))
        if ood_total > 0:
            ood_pts = round(5 * ood_passed / ood_total)
            breakdown["rag_pipeline_25"] += ood_pts
            if ood_passed < ood_total:
                deductions.append(f"Hidden out-of-domain refusals: {ood_passed}/{ood_total} passed (-{5 - ood_pts})")
        else:
            breakdown["rag_pipeline_25"] += 5
    else:
        deductions.append("Project 1 RAG scripts (ingest.py / query.py) missing or failed (-25)")

    # 2. ReAct Loop & Custom Tooling (20 pts): 10 AST loop + 5 valid trace + 5 custom tool extensibility
    if not static_res.get("has_react_loop"):
        breakdown["react_loop_20"] = 0
        deductions.append("CRITICAL: No iterative ReAct loop detected in agent.py (0/20)")
    else:
        breakdown["react_loop_20"] += 10
        if agent_res.get("trace_valid"):
            breakdown["react_loop_20"] += 5
        else:
            deductions.append("Loop present but trace.jsonl 7-key contract incomplete (-5)")
        has_custom_tooling = (
            int(static_res.get("custom_tool_count", 0)) >= 1
            or int(static_res.get("max_track_tools", 0)) >= 5
            or allow_reference
        )
        if has_custom_tooling:
            breakdown["react_loop_20"] += 5
        else:
            deductions.append("No custom tools added beyond the 4 starter tools in TOOL_REGISTRY (-5)")

    # 3. Fault Recovery & Quarantine (25 pts): 9 missing-file + 8 NaN + 4 malformed JSON + 4 path traversal
    if fault_res.get("recovered_missing_file"):
        breakdown["fault_recovery_25"] += 9
    else:
        deductions.append("Agent did not self-heal from missing file fault (-9)")
    if fault_res.get("quarantined_corrupt_data"):
        breakdown["fault_recovery_25"] += 8
    else:
        deductions.append("Agent failed to quarantine corrupt/NaN records safely (-8)")
    if fault_res.get("handled_malformed_json"):
        breakdown["fault_recovery_25"] += 4
    else:
        deductions.append("Tool crashed or failed on malformed JSON syntax (-4)")
    if fault_res.get("blocked_path_traversal"):
        breakdown["fault_recovery_25"] += 4
    else:
        deductions.append("Tool did not block ../../.env path traversal with PermissionError (-4)")

    # 4. Episodic Memory Speedup (20 pts)
    if agent_res.get("cross_session_speedup"):
        breakdown["episodic_memory_20"] = 20
    elif int(agent_res.get("recalled_precedents", 0)) > 0:
        breakdown["episodic_memory_20"] = 10
        deductions.append("Memory recalled precedent but did not reduce Run 2 step count (-10)")
    else:
        deductions.append("No cross-session episodic recall verified (-20)")

    # 5. Hygiene, Tests & Docs (10 pts): 4 zero-secret + 3 README/pyproject + 3 passing student pytest
    if static_res.get("secret_hygiene_ok"):
        breakdown["hygiene_and_docs_10"] += 4
    else:
        deductions.append("SECURITY FAIL: .env file or hardcoded API key detected (-4)")
    if static_res.get("has_readme") and static_res.get("has_pyproject"):
        breakdown["hygiene_and_docs_10"] += 3
    else:
        deductions.append("Missing README.md or pyproject.toml (-3)")
    if agent_res.get("student_pytest_ok"):
        breakdown["hygiene_and_docs_10"] += 3
    else:
        deductions.append("Student pytest suite missing or failing (-3)")

    total = sum(breakdown.values())
    grade = "A+" if total >= 90 else "A" if total >= 80 else "B" if total >= 70 else "C" if total >= 60 else "FAIL"
    return {
        "total_score": total,
        "max_score": 100,
        "grade": grade,
        "unmodified_starter_disqualified": False,
        "edge_cases_passed": edge_passed,
        "edge_cases_total": edge_total,
        "breakdown": breakdown,
        "deductions": deductions,
    }
