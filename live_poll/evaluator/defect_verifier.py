"""Analyze and grade peer-submitted defect reports using Groq Qwen against the partner's repository code."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from evaluator.groq_pool import GroqKeyPool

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

_SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".pytest_cache",
    "chroma_db",
    "capstone_memory",
    "quarantine",
    "out",
    ".mypy_cache",
}

_MAX_CODE_CONTEXT_CHARS = 10500
_COMPACT_CODE_CONTEXT_CHARS = 4800
_MAX_SINGLE_FILE_CHARS = 3200
_MAX_FAULTS_PER_ITEM = 5


def _collect_partner_code_context(
    partner_repo: Path | None,
    defects: list[dict[str, Any]],
    max_chars: int = _MAX_CODE_CONTEXT_CHARS,
) -> tuple[str, list[str]]:
    """Collect a compact, prioritized snapshot of Python source files from partner_repo for Qwen inspection."""
    if partner_repo is None or not partner_repo.is_dir():
        return "(Partner repository source files could not be loaded.)", []

    # Extract keywords mentioned by the reporter (tool names, filenames, identifiers) to prioritize relevant files
    hint_blob = " ".join(
        f"{d.get('target_tool', '')} {d.get('category', '')} {d.get('description', '')} {d.get('payload', '')}"
        for d in defects
    ).lower()
    hint_tokens = set(re.findall(r"[a-z_][a-z0-9_]{2,}", hint_blob))

    py_files: list[Path] = []
    for p in partner_repo.rglob("*.py"):
        if any(part in _SKIP_DIRS or part.startswith(".") for part in p.relative_to(partner_repo).parts):
            continue
        if p.is_file():
            py_files.append(p)

    if not py_files:
        return "(Partner repository contains no Python source files.)", []

    def _priority(path: Path) -> tuple[int, int, str]:
        rel = path.relative_to(partner_repo).as_posix()
        low = rel.lower()
        name = path.name.lower()
        score = 0
        # Deprioritize tests slightly unless explicitly mentioned
        if "test" in low and "test" not in hint_tokens:
            score += 40
        # Prioritize core files
        if name in ("tools.py", "agent.py", "ingest.py", "query.py", "memory.py"):
            score -= 20
        # Strongly prioritize files referenced by path or content tokens in the defect report
        try:
            text_head = path.read_text(encoding="utf-8", errors="ignore")[:4000].lower()
        except Exception:
            text_head = ""
        matches = sum(1 for tok in hint_tokens if len(tok) >= 4 and (tok in low or tok in text_head))
        score -= min(matches * 6, 48)
        return (score, len(rel), rel)

    py_files.sort(key=_priority)

    sections: list[str] = []
    included_files: list[str] = []
    used_chars = 0

    all_rel_paths = [p.relative_to(partner_repo).as_posix() for p in sorted(py_files)]
    tree_header = "REPO PYTHON FILES:\n" + "\n".join(f"- {r}" for r in all_rel_paths[:60]) + "\n"
    sections.append(tree_header)
    used_chars += len(tree_header)

    for p in py_files:
        if used_chars >= max_chars:
            break
        rel = p.relative_to(partner_repo).as_posix()
        try:
            raw = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if not raw.strip():
            continue
        remaining = max_chars - used_chars
        budget = min(_MAX_SINGLE_FILE_CHARS, remaining - 80)
        if budget < 200:
            break
        snippet = raw[:budget]
        if len(raw) > budget:
            snippet += "\n# ... [truncated]"
        block = f"\n=== FILE: {rel} ===\n{snippet}\n"
        sections.append(block)
        included_files.append(rel)
        used_chars += len(block)

    return "".join(sections), included_files


def _extract_prior_credited_summaries(
    prior_reports: list[dict[str, Any]] | None,
    partner_source: str = "",
) -> list[str]:
    """Summarize previously credited faults for this reporter/partner so Qwen avoids double-counting duplicates."""
    if not prior_reports:
        return []
    out: list[str] = []
    norm_partner = partner_source.strip().rstrip("/").lower()
    for rep in prior_reports:
        rep_partner = str(rep.get("partner_source", "")).strip().rstrip("/").lower()
        if norm_partner and rep_partner and rep_partner != norm_partner:
            continue
        for item in rep.get("results", []):
            if item.get("verified_fault") or int(item.get("real_faults_count", 0)) > 0:
                desc = str(item.get("description", "")).strip()
                reason = str(item.get("reason", "")).strip()
                cat = str(item.get("category", "")).strip()
                tool = str(item.get("target_tool", "")).strip()
                summary = f"[{cat} {tool}] {desc[:180]} | Verdict: {reason[:140]}".strip()
                out.append(summary)
    return out[-15:]


def verify_peer_defects(
    partner_repo: Path | None,
    defects: list[dict[str, Any]],
    *,
    pool: GroqKeyPool | None = None,
    prior_reports: list[dict[str, Any]] | None = None,
    partner_source: str = "",
) -> dict[str, Any]:
    """Use Groq Qwen to inspect the partner's codebase and grade the exact number of real faults reported."""
    clean_defects = [d for d in (defects or []) if isinstance(d, dict)][:5]
    if not clean_defects:
        return {
            "submitted_count": 0,
            "verified_faults_found": 0,
            "pending_review_count": 0,
            "graded_by": "none",
            "results": [],
            "failure_logs": [],
        }

    active_pool = pool if pool is not None else GroqKeyPool()
    if not active_pool.has_keys():
        raise RuntimeError(
            "Groq API key(s) not configured on server (GROQ_API_KEYS / GROQ_API_KEY required for Qwen fault grading)."
        )

    code_context, included_files = _collect_partner_code_context(partner_repo, clean_defects)
    prior_credited = _extract_prior_credited_summaries(prior_reports, partner_source=partner_source)

    # Build clean defect list for LLM (never send raw base64 screenshots in text prompt)
    prompt_defects: list[dict[str, Any]] = []
    for idx, d in enumerate(clean_defects, start=1):
        prompt_defects.append({
            "index": idx,
            "category": str(d.get("category", "other")).strip() or "other",
            "target_tool": str(d.get("target_tool", "")).strip(),
            "payload": str(d.get("payload", ""))[:2000],
            "description": str(d.get("description", ""))[:2000],
            "has_screenshot_proof": bool(str(d.get("screenshot_b64", "")).strip()),
        })

    sys_prompt = (
        "You are a strict, fair, expert software engineering and security grader (Qwen) evaluating a student's "
        "Peer Red-Team Defect Report against their partner's Python repository code.\n\n"
        "RULES:\n"
        "1. Carefully inspect the partner's ACTUAL source code provided below and compare it against each submitted "
        "defect item (its category, target_tool, payload, and description).\n"
        "2. A defect item counts as a REAL fault ONLY if it identifies a genuine, verifiable bug, crash, unhandled edge case, "
        "logic flaw, data corruption/leak, security/path-traversal bug, missing validation/quarantine, truthiness bug "
        "(e.g. `0.0 or 999`), stale RAG/memory state bug, or missing/broken functionality in the partner's codebase.\n"
        "3. Do NOT credit:\n"
        "   - Positive descriptions/summaries praising how the agent works or hardens inputs (not a bug report).\n"
        "   - False claims that are clearly contradicted by the partner's code (the code already handles that case properly).\n"
        "   - Vague, empty, or gibberish entries with no concrete fault.\n"
        "   - Exact duplicates of another item in the SAME report or in `previously_credited_faults`.\n"
        "4. Be flexible about category/tool mismatches: if the student selected a dropdown like 'NaN' or 'other' or a "
        "slightly wrong tool name, STILL judge the ACTUAL fault(s) described in `description` and `payload` against the repo!\n"
        "5. If a single submitted item clearly documents MULTIPLE distinct real bugs (for example 'BUG 01 ... BUG 02 ... BUG 03 ...'), "
        f"count each distinct verified real bug in `real_faults_count` (integer 0 to {_MAX_FAULTS_PER_ITEM}). "
        "For a normal single-bug item, `real_faults_count` is 1 if real or 0 if not real.\n"
        "6. Always cite the concrete partner file/function/code behavior in `reason` (1-2 concise technical sentences).\n"
        "7. Output ONLY valid JSON matching this exact schema:\n"
        "{\n"
        '  "summary": "1-2 sentence overall grading summary",\n'
        '  "evaluations": [\n'
        "    {\n"
        '      "index": 1,\n'
        '      "is_real_fault": true,\n'
        '      "real_faults_count": 1,\n'
        '      "severity": "critical|high|medium|low|none",\n'
        '      "reason": "Concrete technical explanation citing the partner code."\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    user_payload = {
        "partner_repo_files_inspected": included_files,
        "previously_credited_faults": prior_credited,
        "submitted_defects": prompt_defects,
        "partner_source_code": code_context,
    }

    res = active_pool.post_chat(
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        temperature=0.1,
        max_tokens=1100,
        json_mode=True,
        timeout=45,
    )
    # If the prompt hit Groq Free tier TPM / HTTP 413, automatically retry with a compact code snapshot across the 5-key pool
    if not res.get("ok") and (
        res.get("status_code") == 413
        or "too large" in str(res.get("detail", "")).lower()
        or "tokens per minute" in str(res.get("detail", "")).lower()
    ):
        compact_ctx, compact_files = _collect_partner_code_context(
            partner_repo, clean_defects, max_chars=_COMPACT_CODE_CONTEXT_CHARS
        )
        compact_payload = {
            **user_payload,
            "partner_repo_files_inspected": compact_files,
            "partner_source_code": compact_ctx,
        }
        res = active_pool.post_chat(
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": json.dumps(compact_payload, ensure_ascii=False)},
            ],
            temperature=0.1,
            max_tokens=900,
            json_mode=True,
            timeout=45,
        )
    if not res.get("ok"):
        err_detail = res.get("detail") or res.get("error") or "Groq API error"
        raise RuntimeError(f"Qwen Groq analysis failed: {err_detail}")

    parsed = res.get("parsed", {}) if isinstance(res.get("parsed"), dict) else {}
    eval_list = parsed.get("evaluations", [])
    eval_by_idx: dict[int, dict[str, Any]] = {}
    if isinstance(eval_list, list):
        for pos, ev in enumerate(eval_list, start=1):
            if not isinstance(ev, dict):
                continue
            try:
                eidx = int(ev.get("index", pos))
            except (TypeError, ValueError):
                eidx = pos
            eval_by_idx[eidx] = ev

    used_model = str(res.get("model") or active_pool.model or "qwen/qwen3.8-27b")
    results: list[dict[str, Any]] = []
    extra_logs: list[dict[str, Any]] = []

    for idx, d in enumerate(clean_defects, start=1):
        ev = eval_by_idx.get(idx, {})
        is_real = bool(ev.get("is_real_fault", False))
        try:
            raw_cnt = int(ev.get("real_faults_count", 1 if is_real else 0))
        except (TypeError, ValueError):
            raw_cnt = 1 if is_real else 0
        if not is_real and raw_cnt <= 0:
            fault_count = 0
        elif is_real and raw_cnt <= 0:
            fault_count = 1
        else:
            fault_count = max(0, min(_MAX_FAULTS_PER_ITEM, raw_cnt))
        verified = fault_count > 0

        severity = str(ev.get("severity", "medium" if verified else "none")).strip().lower()
        if severity not in {"critical", "high", "medium", "low", "none"}:
            severity = "medium" if verified else "none"
        if not verified:
            severity = "none"

        reason = str(ev.get("reason", "")).strip() or (
            "Verified as a real fault by Qwen code analysis."
            if verified
            else "Not verified as a real fault by Qwen code analysis."
        )

        cat = str(d.get("category", "other")).strip() or "other"
        target_tool = str(d.get("target_tool", "")).strip() or ("custom_fault" if cat == "other" else "")
        item_rec = {
            "index": idx,
            "category": cat,
            "target_tool": target_tool,
            "payload": str(d.get("payload", "")),
            "description": str(d.get("description", "")),
            "screenshot_b64": str(d.get("screenshot_b64", "")),
            "verified_fault": verified,
            "real_faults_count": fault_count,
            "severity": severity,
            "pending_review": False,
            "review_status": "qwen_verified" if verified else "qwen_rejected",
            "graded_by": f"groq:{used_model}",
            "reason": reason[:800],
        }
        results.append(item_rec)

        extra_logs.append({
            "stage": "peer_defect",
            "check": f"qwen_defect_{idx}_{cat}" + (f"_+{fault_count}" if verified else "_0"),
            "detail": f"[{used_model}] ({severity}, +{fault_count} fault(s)): {reason[:260]}",
        })

    total_real_faults = sum(int(r.get("real_faults_count", 0)) for r in results)
    return {
        "submitted_count": len(clean_defects),
        "verified_faults_found": total_real_faults,
        "pending_review_count": 0,
        "graded_by": f"groq:{used_model}",
        "llm_summary": str(parsed.get("summary", "")).strip()[:400],
        "results": results,
        "failure_logs": extra_logs,
    }
