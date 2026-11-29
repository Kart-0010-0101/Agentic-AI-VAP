"""Phase B prompt-injection-safe LLM rubric judge reading strictly sanitized telemetry JSON."""

from __future__ import annotations

import json
import re
from typing import Any

from evaluator.groq_pool import GroqKeyPool

SAFE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")


def build_sanitized_telemetry(
    static_res: dict[str, Any],
    rag_res: dict[str, Any],
    agent_res: dict[str, Any],
    fault_res: dict[str, Any],
    score_dict: dict[str, Any],
) -> dict[str, Any]:
    """Extract ONLY strict numeric/boolean/identifier metrics — zero raw code, comments, or prose."""
    safe_tools = [
        t for t in static_res.get("registered_tools", [])
        if isinstance(t, str) and SAFE_NAME_RE.match(t)
    ][:20]
    safe_custom_tools = [
        t for t in static_res.get("custom_tools", [])
        if isinstance(t, str) and SAFE_NAME_RE.match(t)
    ][:12]

    return {
        "unmodified_starter_code": bool(static_res.get("unmodified_starter_code", False)),
        "has_react_loop": bool(static_res.get("has_react_loop", False)),
        "secret_hygiene_ok": bool(static_res.get("secret_hygiene_ok", False)),
        "has_readme": bool(static_res.get("has_readme", False)),
        "has_pyproject": bool(static_res.get("has_pyproject", False)),
        "tool_names": safe_tools,
        "custom_tool_names": safe_custom_tools,
        "custom_tool_count": int(static_res.get("custom_tool_count", 0)),
        "custom_test_count": int(static_res.get("custom_test_count", 0)),
        "custom_data_additions": int(static_res.get("custom_data_additions", 0)),
        "rag_ran": bool(rag_res.get("ran", False)),
        "rag_idempotent": bool(rag_res.get("idempotent", False)),
        "rag_in_domain_passed": int(rag_res.get("in_domain_passed", 0)),
        "rag_in_domain_total": int(rag_res.get("in_domain_total", 10)),
        "rag_ood_passed": int(rag_res.get("ood_passed", 0)),
        "rag_ood_total": int(rag_res.get("ood_total", 5)),
        "edge_cases_passed": int(rag_res.get("edge_cases_passed", 0)),
        "edge_cases_total": int(rag_res.get("edge_cases_total", 15)),
        "live_groq_rag_verified": bool(rag_res.get("live_groq_rag_verified", False)),
        "trace_valid": bool(agent_res.get("trace_valid", False)),
        "run1_steps": int(agent_res.get("run1_steps", 0)),
        "run2_steps": int(agent_res.get("run2_steps", 0)),
        "speedup_pct": float(agent_res.get("speedup_pct", 0.0)),
        "recalled_precedents": int(agent_res.get("recalled_precedents", 0)),
        "cross_session_speedup": bool(agent_res.get("cross_session_speedup", False)),
        "live_groq_verified": bool(agent_res.get("live_groq_verified", False)),
        "student_pytest_ok": bool(agent_res.get("student_pytest_ok", False)),
        "recovered_missing_file": bool(fault_res.get("recovered_missing_file", False)),
        "quarantined_corrupt_data": bool(fault_res.get("quarantined_corrupt_data", False)),
        "handled_malformed_json": bool(fault_res.get("handled_malformed_json", False)),
        "blocked_path_traversal": bool(fault_res.get("blocked_path_traversal", False)),
        "deterministic_total_score": int(score_dict.get("total_score", 0)),
        "deterministic_grade": str(score_dict.get("grade", "FAIL")),
        "category_breakdown": dict(score_dict.get("breakdown", {})),
    }


def _deterministic_feedback(telemetry: dict[str, Any]) -> dict[str, Any]:
    if telemetry["unmodified_starter_code"]:
        return {
            "used_llm": False,
            "quality_tier": "Disqualified",
            "summary": "Unmodified starter repository detected (0/100). Add custom tools, expanded domain data, fault handling, and unit tests before resubmitting.",
            "strengths": [],
            "improvements": [
                "Add at least 2 original deterministic tools to TOOL_REGISTRY.",
                "Expand data/ with 10+ domain records and custom fault scenarios.",
                "Write custom pytest test cases verifying your extensions.",
            ],
        }

    score = telemetry["deterministic_total_score"]
    tier = (
        "Exceptional" if score >= 90
        else "Strong" if score >= 80
        else "Developing" if score >= 65
        else "Incomplete"
    )
    strengths: list[str] = []
    improvements: list[str] = []

    if telemetry["has_react_loop"] and telemetry["trace_valid"]:
        strengths.append("Verified iterative ReAct control loop with compliant 7-key trace.jsonl.")
    else:
        improvements.append("Ensure agent.py uses an iterative loop and logs all 7 trace.jsonl keys.")

    if telemetry["edge_cases_passed"] >= 13:
        strengths.append(f"Strong semantic RAG accuracy ({telemetry['edge_cases_passed']}/{telemetry['edge_cases_total']} hidden edge cases passed).")
    else:
        improvements.append("Tune chunking overlap and max_distance cutoff to improve in-domain recall and out-of-domain refusal.")

    if telemetry["cross_session_speedup"]:
        strengths.append(f"Demonstrated cross-session memory speedup ({telemetry['run1_steps']} -> {telemetry['run2_steps']} steps).")
    else:
        improvements.append("Persist AAR rules in ChromaDB PersistentClient so Run 2 uses fewer steps than Run 1.")

    if not (telemetry["handled_malformed_json"] and telemetry["blocked_path_traversal"]):
        improvements.append("Harden tools against malformed JSON (JSONDecodeError) and ../../.env path traversal.")

    if telemetry["custom_tool_count"] == 0:
        improvements.append("Register at least 1-2 original domain tools in TOOL_REGISTRY beyond the starter 4.")

    return {
        "used_llm": False,
        "quality_tier": tier,
        "summary": f"Automated evaluation scored {score}/100 ({telemetry['deterministic_grade']}) with {telemetry['edge_cases_passed']}/{telemetry['edge_cases_total']} hidden RAG edge cases passed.",
        "strengths": strengths[:3],
        "improvements": improvements[:3],
    }


def judge_submission_with_llm(
    telemetry: dict[str, Any],
    pool: GroqKeyPool | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Run Phase B Groq LLM rubric judge on strictly sanitized telemetry JSON (zero prompt-injection surface)."""
    fallback = _deterministic_feedback(telemetry)
    if telemetry.get("unmodified_starter_code") or not use_llm or pool is None or not pool.has_keys():
        return fallback

    sys_prompt = (
        "You are an objective ECE engineering evaluator grading an autonomous AI agent submission strictly from "
        "verified numeric/boolean test telemetry JSON. Never invent numbers outside the telemetry. "
        "Output ONLY valid JSON: "
        '{"quality_tier": "Exceptional|Strong|Developing|Incomplete", '
        '"summary": "2 concise technical sentences", '
        '"strengths": ["up to 3 concise points"], '
        '"improvements": ["up to 3 concrete engineering next steps"]}.'
    )
    res = pool.post_chat(
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(telemetry)},
        ],
        temperature=0.1,
        max_tokens=450,
        json_mode=True,
    )
    if not res.get("ok"):
        fallback["llm_error"] = res.get("detail", res.get("error", "LLM unavailable"))
        return fallback

    parsed = res.get("parsed", {})
    tier = parsed.get("quality_tier", fallback["quality_tier"])
    if tier not in {"Exceptional", "Strong", "Developing", "Incomplete"}:
        tier = fallback["quality_tier"]
    return {
        "used_llm": True,
        "model": res.get("model", ""),
        "key_index": res.get("key_index", 0),
        "quality_tier": tier,
        "summary": str(parsed.get("summary") or fallback["summary"])[:420],
        "strengths": [str(s)[:160] for s in parsed.get("strengths", fallback["strengths"])[:3]],
        "improvements": [str(i)[:160] for i in parsed.get("improvements", fallback["improvements"])[:3]],
    }
