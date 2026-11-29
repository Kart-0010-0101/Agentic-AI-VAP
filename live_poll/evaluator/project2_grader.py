"""Grade Project 2 ReAct loop, trace contract, cross-session memory, live Groq probe, and pytest suite."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from evaluator.groq_pool import GroqKeyPool
from evaluator.project1_grader import _low_cpu_env


def _pick_agent_target(repo_dir: Path) -> str | None:
    for cand in ("capstone_1_iot", "capstone_2_5g", "capstone_3_research"):
        if (repo_dir / cand / "agent.py").is_file():
            return cand
    if (repo_dir / "agent.py").is_file():
        return "."
    return None


def _run_student_pytest(repo_dir: Path, target: str) -> tuple[bool, int, list[dict[str, Any]]]:
    """Run student's own unit test suite if present."""
    test_targets: list[str] = []
    if target != "." and (repo_dir / target / "test_tools.py").is_file():
        test_targets.append(f"{target}/test_tools.py")
    for extra in sorted(repo_dir.rglob("test_*.py")):
        if ".venv" in extra.parts or "testing" in extra.parts or "__pycache__" in extra.parts:
            continue
        rel = extra.relative_to(repo_dir).as_posix()
        if rel not in test_targets:
            test_targets.append(rel)
    if not test_targets:
        return False, 0, [{"stage": "pytest", "check": "student_tests", "detail": "No student test_*.py files found"}]

    import tempfile

    site_code = (
        "try:\n"
        "    from chromadb.utils import embedding_functions as _ef\n"
        "    _cls = getattr(_ef, 'ONNXMiniLM_L6_V2', None)\n"
        "    if _cls is not None:\n"
        "        _inst = None\n"
        "        _orig = _cls.__new__\n"
        "        def _cached(cls, *a, **k):\n"
        "            global _inst\n"
        "            if _inst is None:\n"
        "                _inst = _orig(cls)\n"
        "            return _inst\n"
        "        _cls.__new__ = _cached\n"
        "except Exception:\n"
        "    pass\n"
    )
    try:
        with tempfile.TemporaryDirectory(prefix="vap_pyt_", ignore_cleanup_errors=True) as site_dir:
            (Path(site_dir) / "sitecustomize.py").write_text(site_code, encoding="utf-8")
            prev_pp = os.environ.get("PYTHONPATH", "")
            pp = f"{site_dir}{os.pathsep}{repo_dir}" + (f"{os.pathsep}{prev_pp}" if prev_pp else "")
            res = subprocess.run(
                [sys.executable, "-m", "pytest", *test_targets, "-q", "--tb=short"],
                cwd=repo_dir,
                env=_low_cpu_env({"PYTHONPATH": pp}),
                capture_output=True,
                text=True,
                timeout=180,
            )
    except subprocess.TimeoutExpired:
        return False, 0, [{"stage": "pytest", "check": "student_tests", "detail": "Student pytest suite timed out (180s)"}]

    if res.returncode == 0:
        return True, len(test_targets), []
    snippet = (res.stdout + "\n" + res.stderr).strip()[-500:]
    return False, 0, [{"stage": "pytest", "check": "student_tests", "detail": snippet}]


def _run_live_groq_probe(repo_dir: Path, target: str, pool: GroqKeyPool) -> tuple[bool, list[dict[str, Any]]]:
    """Attempt a live Groq run (mock_llm=False) rotating across up to 3 healthy API keys on 429/errors."""
    if not pool.has_keys():
        return False, []

    probe = f"""
import importlib, json, shutil, tempfile
from pathlib import Path

repo = Path(".").resolve()
target = "{target}"
with tempfile.TemporaryDirectory(prefix="live_probe_", ignore_cleanup_errors=True) as tmp_s:
    w = Path(tmp_s)
    src_data = (repo / "data") if target == "." else (repo / target / "data")
    if src_data.is_dir():
        shutil.copytree(src_data, w / "data")
    mod = importlib.import_module("agent" if target == "." else f"{{target}}.agent")
    res = mod.run_agent("Audit anomalies and produce a concise diagnostic report.", workdir=w, max_steps=8, mock_llm=False)
    trace_file = w / "trace.jsonl"
    rows = [json.loads(ln) for ln in trace_file.read_text(encoding="utf-8").splitlines()] if trace_file.is_file() else []
    print(json.dumps({{"ok": len(rows) >= 2, "steps": res.get("steps", len(rows))}}))
"""
    attempts = min(3, max(1, pool.size))
    logs: list[dict[str, Any]] = []
    for _ in range(attempts):
        idx, api_key = pool.next_key()
        if not api_key:
            break
        try:
            res = subprocess.run(
                [sys.executable, "-c", probe],
                cwd=repo_dir,
                env=_low_cpu_env({"GROQ_API_KEY": api_key}),
                capture_output=True,
                text=True,
                timeout=90,
            )
        except subprocess.TimeoutExpired:
            logs.append({"stage": "live_groq", "check": "live_run", "detail": f"Key #{idx + 1} timed out (90s)"})
            continue

        if res.returncode != 0:
            err = res.stderr[-400:].strip()
            if "429" in err:
                pool.mark_rate_limited(idx, 12.0)
            logs.append({"stage": "live_groq", "check": "live_run", "detail": f"Key #{idx + 1} failed: {err}"})
            continue
        try:
            out = json.loads(res.stdout.strip().splitlines()[-1])
            if bool(out.get("ok")):
                return True, []
            logs.append({"stage": "live_groq", "check": "live_run", "detail": f"Key #{idx + 1} produced <2 trace rows: {out}"})
        except Exception as exc:
            logs.append({"stage": "live_groq", "check": "live_run", "detail": f"Key #{idx + 1} parse error: {exc}"})
    return False, logs


def grade_project2(
    repo_dir: Path,
    pool: GroqKeyPool | None = None,
    run_live_probe: bool = False,
) -> dict[str, Any]:
    """Run agent twice in isolated subprocesses to check trace contract, cold-restart speedup, and pytest."""
    target = _pick_agent_target(repo_dir)
    if target is None:
        return {
            "ran": False,
            "trace_valid": False,
            "cross_session_speedup": False,
            "recalled_precedents": 0,
            "run1_steps": 0,
            "run2_steps": 0,
            "speedup_pct": 0.0,
            "live_groq_verified": False,
            "student_pytest_ok": False,
            "failure_logs": [{"stage": "agent", "check": "files_present", "detail": "No agent.py found in repo or capstone_* folders"}],
        }

    failure_logs: list[dict[str, Any]] = []
    probe = f"""
import importlib, json, shutil, tempfile
from pathlib import Path

repo = Path(".").resolve()
target = "{target}"
with tempfile.TemporaryDirectory(prefix="agent_probe_", ignore_cleanup_errors=True) as tmp_s:
    w = Path(tmp_s)
    src_data = (repo / "data") if target == "." else (repo / target / "data")
    if src_data.is_dir():
        shutil.copytree(src_data, w / "data")

    mod = importlib.import_module("agent" if target == "." else f"{{target}}.agent")
    goal = "Audit anomalies and produce diagnostic report."
    r1 = mod.run_agent(goal, workdir=w, mock_llm=True)
    r2 = mod.run_agent(goal, workdir=w, mock_llm=True)
    trace_file = w / "trace.jsonl"
    rows = [json.loads(ln) for ln in trace_file.read_text(encoding="utf-8").splitlines()] if trace_file.is_file() else []
    req = {{"step", "thought", "tool", "args", "status", "observation", "elapsed_ms"}}
    missing_keys = []
    for i, r in enumerate(rows, 1):
        diff = sorted(req - set(r.keys()))
        if diff:
            missing_keys.append(f"step {{i}} missing {{diff}}")
    trace_valid = len(rows) >= 2 and not missing_keys
    recalled = r2.get("recalled", r2.get("recalled_precedents", 0))
    s1 = int(r1.get("steps", 0))
    s2 = int(r2.get("steps", 0))
    speedup = recalled >= 1 and s2 < s1
    speedup_pct = round(((s1 - s2) / s1) * 100.0, 1) if s1 > 0 and s2 < s1 else 0.0
    print(json.dumps({{
        "ran": True,
        "target": target,
        "trace_valid": trace_valid,
        "missing_keys": missing_keys,
        "run1_steps": s1,
        "run2_steps": s2,
        "speedup_pct": speedup_pct,
        "recalled_precedents": recalled,
        "cross_session_speedup": speedup,
    }}))
"""
    try:
        res = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=repo_dir,
            env=_low_cpu_env(),
            capture_output=True,
            text=True,
            timeout=150,
        )
    except subprocess.TimeoutExpired:
        return {
            "ran": True,
            "target": target,
            "trace_valid": False,
            "cross_session_speedup": False,
            "recalled_precedents": 0,
            "run1_steps": 0,
            "run2_steps": 0,
            "speedup_pct": 0.0,
            "live_groq_verified": False,
            "student_pytest_ok": False,
            "failure_logs": [{"stage": "agent", "check": "timeout", "detail": "Agent probe exceeded 150s timeout"}],
        }

    if res.returncode != 0:
        err = res.stderr[-500:].strip()
        return {
            "ran": True,
            "target": target,
            "trace_valid": False,
            "cross_session_speedup": False,
            "recalled_precedents": 0,
            "run1_steps": 0,
            "run2_steps": 0,
            "speedup_pct": 0.0,
            "live_groq_verified": False,
            "student_pytest_ok": False,
            "error": err,
            "failure_logs": [{"stage": "agent", "check": "subprocess_crash", "detail": err}],
        }

    try:
        data = json.loads(res.stdout.strip().splitlines()[-1])
    except Exception as exc:
        return {
            "ran": True,
            "target": target,
            "trace_valid": False,
            "cross_session_speedup": False,
            "recalled_precedents": 0,
            "run1_steps": 0,
            "run2_steps": 0,
            "speedup_pct": 0.0,
            "live_groq_verified": False,
            "student_pytest_ok": False,
            "failure_logs": [{"stage": "agent", "check": "parse_output", "detail": str(exc)}],
        }

    if not data.get("trace_valid"):
        failure_logs.append({
            "stage": "agent",
            "check": "trace_contract",
            "detail": f"Invalid trace.jsonl: {data.get('missing_keys') or 'fewer than 2 steps'}",
        })
    if not data.get("cross_session_speedup"):
        failure_logs.append({
            "stage": "memory",
            "check": "cross_session_speedup",
            "detail": f"Run 1={data.get('run1_steps')} steps, Run 2={data.get('run2_steps')} steps, recalled={data.get('recalled_precedents')}",
        })

    # Student pytest suite
    pytest_ok, pytest_files, pytest_logs = _run_student_pytest(repo_dir, target)
    failure_logs.extend(pytest_logs)
    data["student_pytest_ok"] = pytest_ok
    data["student_pytest_files"] = pytest_files

    # Optional live Groq probe via rotated 5-key pool
    live_ok = False
    if run_live_probe and pool is not None and pool.has_keys():
        live_ok, live_logs = _run_live_groq_probe(repo_dir, target, pool)
        failure_logs.extend(live_logs)
    data["live_groq_verified"] = live_ok
    data["failure_logs"] = failure_logs
    return data
