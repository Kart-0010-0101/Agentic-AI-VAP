"""Check Python AST loops, registered tools, starter-code originality, docs, and leaked API secrets."""

from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any

SECRET_RE = re.compile(r"(gsk_[A-Za-z0-9]{12,}|sk-[A-Za-z0-9]{16,})")
SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")

DEFAULT_STARTER_TOOLS = {
    "list_dir",
    "write_report",
    "read_file",
    "search_kb",
    "read_telemetry",
    "query_specs",
    "read_kpis",
    "query_sla",
    "read_papers",
    "query_standards",
}


def canonical_ast_hash(source: str) -> str:
    """Normalize a Python file via AST dump (ignoring comments, whitespace & docstrings) and hash it."""
    try:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if (
                    node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    node.body = node.body[1:]
        dumped = ast.dump(tree, include_attributes=False)
    except SyntaxError:
        dumped = " ".join(source.split())
    return hashlib.sha256(dumped.encode("utf-8")).hexdigest()


def _has_control_loop(py_file: Path) -> bool:
    """Return True if an agent script contains an iterative While or bounded For step loop."""
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, (ast.While, ast.For)):
            if any(isinstance(sub, ast.Call) for sub in ast.walk(node)):
                return True
    return False


def _extract_registered_tools(py_file: Path) -> list[str]:
    """Extract tool names registered via TOOL_REGISTRY = {...} or @register_tool."""
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return []
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "TOOL_REGISTRY" and isinstance(node.value, ast.Dict):
                    for key_node in node.value.keys:
                        if isinstance(key_node, ast.Constant) and isinstance(key_node.value, str):
                            if SAFE_IDENT_RE.match(key_node.value) and key_node.value not in found:
                                found.append(key_node.value)
        elif isinstance(node, ast.FunctionDef):
            for dec in node.decorator_list:
                dec_name = dec.id if isinstance(dec, ast.Name) else getattr(dec, "attr", "")
                if dec_name == "register_tool" and SAFE_IDENT_RE.match(node.name) and node.name not in found:
                    found.append(node.name)
    return found


def _count_test_functions(repo_dir: Path) -> int:
    total = 0
    for path in repo_dir.rglob("test_*.py"):
        if ".venv" in path.parts or "__pycache__" in path.parts or "testing" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
                total += 1
    return total


def _count_custom_data_additions(repo_dir: Path, baseline_data: dict[str, dict[str, int]]) -> int:
    """Count extra JSON rows or extra .md spec files added beyond baseline starter data/."""
    additions = 0
    for track, expected_files in baseline_data.items():
        data_dir = repo_dir / track / "data"
        if not data_dir.is_dir():
            continue
        for p in data_dir.iterdir():
            if not p.is_file():
                continue
            if p.name not in expected_files:
                additions += 1
            elif p.suffix.lower() == ".json":
                try:
                    parsed = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(parsed, list) and len(parsed) > expected_files[p.name]:
                        additions += len(parsed) - expected_files[p.name]
                except Exception:
                    pass
    return additions


def audit_repository(repo_dir: Path, vault: dict[str, Any] | None = None) -> dict[str, Any]:
    """Audit secrets, .env leaks, required files, ReAct loop, registered tools, and starter originality."""
    leaked_env = (repo_dir / ".env").exists()
    secret_hits: list[str] = []
    agent_files: list[Path] = []
    tools_files: list[Path] = []
    failure_logs: list[dict[str, Any]] = []

    for path in sorted(repo_dir.rglob("*.py")):
        if ".venv" in path.parts or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if SECRET_RE.search(text):
            rel = str(path.relative_to(repo_dir))
            secret_hits.append(rel)
            failure_logs.append({"stage": "static_audit", "check": "secret_scan", "detail": f"API key pattern detected in {rel}"})
        if path.name == "agent.py":
            agent_files.append(path)
        elif path.name == "tools.py":
            tools_files.append(path)

    if leaked_env:
        failure_logs.append({"stage": "static_audit", "check": "env_leak", "detail": ".env file found inside submitted repository"})

    has_readme = (repo_dir / "README.md").is_file()
    has_pyproject = (repo_dir / "pyproject.toml").is_file()
    if not has_readme:
        failure_logs.append({"stage": "static_audit", "check": "readme", "detail": "Missing root README.md"})
    if not has_pyproject:
        failure_logs.append({"stage": "static_audit", "check": "pyproject", "detail": "Missing root pyproject.toml"})

    loop_verified = any(_has_control_loop(p) for p in agent_files) if agent_files else False
    if not loop_verified:
        failure_logs.append({"stage": "static_audit", "check": "react_loop_ast", "detail": "No iterative while/for loop calling functions detected in agent.py"})

    # Tool extraction (pick the richest tools.py across tracks or root)
    baseline_tools = set((vault or {}).get("starter_baseline_tools", DEFAULT_STARTER_TOOLS))
    per_file_tools: dict[str, list[str]] = {}
    all_tools: list[str] = []
    for tf in tools_files:
        names = _extract_registered_tools(tf)
        per_file_tools[str(tf.relative_to(repo_dir))] = names
        for n in names:
            if n not in all_tools:
                all_tools.append(n)
    max_track_tools = max((len(v) for v in per_file_tools.values()), default=0)
    custom_tools = [t for t in all_tools if t not in baseline_tools]

    # Starter-code originality check
    starter_fps = (vault or {}).get("starter_fingerprints", {})
    baseline_data = (vault or {}).get("starter_baseline_data_files", {})
    baseline_tests_map = (vault or {}).get("starter_baseline_test_counts", {})

    matched_starter_files: list[str] = []
    modified_core_files: list[str] = []
    for bucket_name, paths in [
        ("ingest.py", [repo_dir / "ingest.py"] if (repo_dir / "ingest.py").is_file() else []),
        ("query.py", [repo_dir / "query.py"] if (repo_dir / "query.py").is_file() else []),
        ("agent.py", agent_files),
        ("tools.py", tools_files),
    ]:
        known_hashes = set(starter_fps.get(bucket_name, []))
        for p in paths:
            h = canonical_ast_hash(p.read_text(encoding="utf-8", errors="ignore"))
            rel = str(p.relative_to(repo_dir))
            if known_hashes and h in known_hashes:
                matched_starter_files.append(rel)
            else:
                modified_core_files.append(rel)

    present_tracks = [t for t in baseline_tests_map if (repo_dir / t).is_dir()]
    expected_starter_tests = sum(baseline_tests_map[t] for t in present_tracks)
    if (repo_dir / "test_rag.py").is_file():
        expected_starter_tests += 3
    if (repo_dir / "test_agent.py").is_file():
        expected_starter_tests += 2
    total_tests = _count_test_functions(repo_dir)
    custom_test_count = max(0, total_tests - expected_starter_tests)
    custom_data_additions = _count_custom_data_additions(repo_dir, baseline_data)

    # Flag as unmodified starter ONLY when starter files were matched AND zero original work was added
    unmodified_starter_code = bool(
        matched_starter_files
        and len(modified_core_files) == 0
        and len(custom_tools) == 0
        and custom_test_count == 0
        and custom_data_additions == 0
    )
    if unmodified_starter_code:
        failure_logs.append({
            "stage": "static_audit",
            "check": "originality_gate",
            "detail": f"Unmodified starter code detected across {len(matched_starter_files)} core files with 0 custom tools, 0 custom tests, and 0 custom data additions.",
        })

    return {
        "leaked_env": leaked_env,
        "secret_hits": secret_hits,
        "secret_hygiene_ok": (not leaked_env) and (len(secret_hits) == 0),
        "has_readme": has_readme,
        "has_pyproject": has_pyproject,
        "agent_files": [str(p.relative_to(repo_dir)) for p in agent_files],
        "has_react_loop": loop_verified,
        "registered_tools": all_tools,
        "max_track_tools": max_track_tools,
        "custom_tools": custom_tools,
        "custom_tool_count": len(custom_tools),
        "custom_test_count": custom_test_count,
        "custom_data_additions": custom_data_additions,
        "matched_starter_files": matched_starter_files,
        "modified_core_files": modified_core_files,
        "unmodified_starter_code": unmodified_starter_code,
        "failure_logs": failure_logs,
    }
