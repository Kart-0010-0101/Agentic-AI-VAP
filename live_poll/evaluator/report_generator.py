"""Write Markdown and JSON grading reports (including hybrid LLM feedback & failure logs)."""

from __future__ import annotations

import json
from pathlib import Path


def write_evaluation_reports(student_name: str, payload: dict, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{student_name}_evaluation.json"
    md_path = out_dir / f"{student_name}_evaluation.md"

    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    score = payload["score"]
    b = score["breakdown"]
    llm = payload.get("llm_judge", {})
    deductions = "\n".join(f"- {d}" for d in score["deductions"]) or "- None (Full Pass)"
    strengths = "\n".join(f"- {s}" for s in llm.get("strengths", [])) or "- None"
    improvements = "\n".join(f"- {i}" for i in llm.get("improvements", [])) or "- None"
    fail_logs = payload.get("failure_logs", [])
    logs_md = "\n".join(
        f"- `[{row.get('stage')}:{row.get('check')}]` {row.get('detail')}" for row in fail_logs
    ) or "- No failures logged."

    md = (
        f"# Evaluation Report — {student_name}\n\n"
        f"- **Final Score**: **{score['total_score']} / {score['max_score']}** (Grade: **{score['grade']}**)\n"
        f"- **Hidden RAG Edge Cases Passed**: **{score.get('edge_cases_passed', 0)} / {score.get('edge_cases_total', 15)}**\n"
        f"- **AST ReAct Loop Verified**: `{payload['static']['has_react_loop']}`\n"
        f"- **Custom Tools Added**: `{payload['static'].get('custom_tool_count', 0)}`\n"
        f"- **Unmodified Starter Flagged**: `{payload['static'].get('unmodified_starter_code', False)}`\n"
        f"- **Secret Hygiene Clean**: `{payload['static']['secret_hygiene_ok']}`\n\n"
        "## Score Breakdown\n"
        f"- RAG Pipeline (25): **{b['rag_pipeline_25']} / 25**\n"
        f"- ReAct Loop & Custom Tooling (20): **{b['react_loop_20']} / 20**\n"
        f"- Fault Recovery & Quarantine (25): **{b['fault_recovery_25']} / 25**\n"
        f"- Episodic Memory Speedup (20): **{b['episodic_memory_20']} / 20**\n"
        f"- Hygiene, Tests & Docs (10): **{b['hygiene_and_docs_10']} / 10**\n\n"
        f"## Evaluator Feedback ({llm.get('quality_tier', 'N/A')})\n"
        f"{llm.get('summary', '')}\n\n"
        f"### Strengths\n{strengths}\n\n"
        f"### Improvements\n{improvements}\n\n"
        f"## Deductions\n{deductions}\n\n"
        f"## Instructor Failure Logs\n{logs_md}\n"
    )
    md_path.write_text(md, encoding="utf-8")
    return md_path, json_path
