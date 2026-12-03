"""Capstone 1 (IoT Fleet): ReAct loop that finds and reports hardware faults."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
import requests
from dotenv import load_dotenv

try:
    from .ingest import ingest_domain_kb
    from .memory import EpisodicMemory
    from .tools import TOOL_REGISTRY
except ImportError:
    from ingest import ingest_domain_kb
    from memory import EpisodicMemory
    from tools import TOOL_REGISTRY

DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"


def _compact_trace_for_llm(trace: list[dict]) -> list[dict]:
    """Summarize large record lists in tool observations before sending to the LLM."""
    compacted: list[dict] = []
    for entry in trace[-5:]:
        obs = entry.get("observation")
        if isinstance(obs, dict) and isinstance(obs.get("records"), list) and len(obs["records"]) > 25:
            records = obs["records"]
            anomalies = [r for r in records if isinstance(r, dict) and r.get("status") != "ok"]
            summary = {
                "total_records": len(records),
                "anomaly_count": len(anomalies),
                "anomalies_sample": anomalies[:30],
            }
            new_obs = {k: v for k, v in obs.items() if k != "records"}
            new_obs["records_summary"] = summary
            compacted.append({**entry, "observation": new_obs})
        else:
            compacted.append(entry)
    return compacted


def _llm_decide(goal: str, trace: list[dict], precedents: list[dict]) -> dict:
    load_dotenv()
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key or key == "gsk_replace_with_your_real_key":
        raise RuntimeError("Missing GROQ_API_KEY; use --mock-llm offline.")
    model = os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Output ONLY a single raw JSON object starting with '{' and ending with '}'. "
                    "Never write text outside JSON. "
                    'Schema: {"thought": "...", "tool": "list_dir|read_telemetry|read_sensor_log|query_specs|compute_mosfet_power_loss|rank_maintenance_priority|write_report|FINAL_ANSWER", "args": {...}}. '
                    "Tools: list_dir(directory), read_telemetry(filepath), read_sensor_log(filepath), query_specs(query_text), compute_mosfet_power_loss(id_a, rds_ohm, ta_c, r_theta_ja), rank_maintenance_priority(records), write_report(filepath, content), FINAL_ANSWER(). "
                    "Use relative workspace paths (e.g. 'data', 'out/iot_report.md') and keep report concise."
                ),
            },
            {"role": "user", "content": json.dumps({"goal": goal, "precedents": precedents, "trace": _compact_trace_for_llm(trace)})},
        ],
        "temperature": 0.1,
        "max_tokens": 900,
        "response_format": {"type": "json_object"},
    }
    if "qwen" in model.lower():
        payload["reasoning_effort"] = "none"
    resp = None
    for attempt in range(4):
        req_body = dict(payload)
        if attempt >= 1 and resp is not None and resp.status_code == 400:
            req_body["messages"] = payload["messages"] + [
                {"role": "user", "content": "Return ONLY a valid JSON object starting with '{'. No prose."}
            ]
            req_body["max_tokens"] = 700
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=req_body,
            timeout=30,
        )
        if resp.status_code not in (400, 429) or attempt == 3:
            break
        wait_s = min(float(resp.headers.get("Retry-After", 4 * (attempt + 1))), 25.0) if resp.status_code == 429 else 1.0
        time.sleep(wait_s)
    resp.raise_for_status()
    raw = resp.json()["choices"][0]["message"]["content"].strip()
    start, end = raw.find("{"), raw.rfind("}")
    return json.loads(raw[start : end + 1] if start != -1 and end > start else raw)
    
def _mock_decide(step: int, trace: list[dict], precedents: list[dict], telemetry_rel: str) -> dict:
    # First run: demonstrate missing-file recovery.
    if not precedents:
        if step == 1:
            return {
                "thought": "Check recovery behavior when the requested file is missing.",
                "tool": "read_sensor_log",
                "args": {"filepath": "data/missing_sensor_log.json"}
            }

        if step == 2:
            return {
                "thought": "Inspect the data directory to locate the sensor log.",
                "tool": "list_dir",
                "args": {"directory": "data"}
            }

        read_step = 3
    else:
        # Recalled run: skip recovery demonstration.
        read_step = 1

    if step == read_step:
        return {
            "thought": "Read and normalize the complete ESP32 sensor log.",
            "tool": "read_sensor_log",
            "args": {"filepath": telemetry_rel}
        }

    if step == read_step + 1:
        return {
            "thought": "Retrieve MOSFET and thermal reference limits.",
            "tool": "query_specs",
            "args": {"query_text": "MOSFET maximum Vds, 85 C thermal limit, 24 V bus threshold"}
        }

    telemetry = next(
        (
            r["observation"]
            for r in trace
            if r["tool"] == "read_sensor_log" and r["observation"].get("ok")
        ),
        {}
    )

    records = telemetry.get("records", [])
    quarantined = telemetry.get("quarantined", [])

    audit_lines = [
        "| # | Node | Bus (V) | Temp (C) | Sensor Status | Audit Result |",
        "|---:|---|---:|---:|---|---|"
    ]

    critical = 0
    warnings = 0
    review = 0
    low_bus_review = 0

    for index, row in enumerate(records, start=1):
        node = str(row.get("node_id", "UNKNOWN")).replace("|", "/")
        bus = row.get("bus_v")
        temp = row.get("temp_c")
        status = str(row.get("status", "unknown")).replace("|", "/")
        notes = []

        if temp is None:
            result = "REVIEW_REQUIRED"
            review += 1
            notes.append("Temperature missing")
        elif temp > 85:
            result = "CRITICAL"
            critical += 1
            notes.append("Temperature exceeds 85 C")
        elif status.lower() != "ok":
            result = "WARNING"
            warnings += 1
            notes.append("Sensor reports non-ok status")
        else:
            result = "NORMAL"

        if bus is not None and bus < 18:
            low_bus_review += 1
            notes.append("Below 18 V reference; confirm voltage scaling and rail profile")

        notes.append("VDS unavailable; not assessed")

        bus_text = f"{bus:.2f}" if bus is not None else "N/A"
        temp_text = f"{temp:.2f}" if temp is not None else "N/A"
        note_text = "; ".join(notes).replace("|", "/")

        audit_lines.append(
            f"| {index} | {node} | {bus_text} | {temp_text} | {status} | {result}: {note_text} |"
        )

    specs_obs = next(
        (
            r["observation"]
            for r in reversed(trace)
            if r["tool"] == "query_specs" and r["observation"].get("ok")
        ),
        {},
    )
    spec_hits = specs_obs.get("hits", [])
    spec_lines = [
        f"- [{h.get('source', 'unknown')}] (dist={h.get('distance', 'N/A')}): {h.get('text', '')}"
        for h in spec_hits
    ] or ["- No matching hardware specification hits retrieved."]

    report = (
        "# ESP32 Fleet Audit Report\n\n"
        "## Summary\n\n"
        f"- Total valid readings audited: **{len(records)}**\n"
        f"- Quarantined readings: **{len(quarantined)}**\n"
        f"- Critical thermal readings: **{critical}**\n"
        f"- Non-OK sensor status readings: **{warnings}**\n"
        f"- Readings requiring review: **{review}**\n"
        f"- Readings below the 18 V reference: **{low_bus_review}**\n"
        "- VDS assessment: **Unavailable; source dataset has no VDS measurements.**\n\n"
        "## Hardware Spec References (RAG)\n\n"
        + "\n".join(spec_lines)
        + "\n\n"
        "## Important data-quality note\n\n"
        "The source readings are around 4.9 V, while the supplied hardware "
        "specification describes a 24 V industrial rail. Confirm the sensor "
        "scaling and actual rail profile before treating low bus values as "
        "confirmed brownout faults. Missing VDS values were not invented.\n\n"
        "## Individual Audit Entries\n\n"
        + "\n".join(audit_lines)
        + "\n"
    )

    return {
        "thought": f"Write individual audit entries for {len(records)} readings.",
        "tool": "write_report",
        "args": {
            "filepath": "out/iot_report.md",
            "content": report
        }
    }
   
def run_agent(
    goal: str,
    workdir: Path | None = None,
    db_dir: Path | None = None,
    telemetry_rel: str = "data/iot_sensor_log.json",
    max_steps: int = 10,
    mock_llm: bool = False,
) -> dict:
    workdir = workdir or Path(__file__).resolve().parent
    db_dir = db_dir or (workdir / "capstone_memory")
    ingest_domain_kb(workdir / "data", db_dir)
    mem = EpisodicMemory(db_dir)
    precedents = mem.recall(goal)

    trace: list[dict] = []
    for step in range(1, max_steps + 1):
        t0 = time.perf_counter()
        decision = _mock_decide(step, trace, precedents, telemetry_rel) if mock_llm else _llm_decide(goal, trace, precedents)
        tool = decision["tool"]
        args = decision.get("args", {})
        if tool == "FINAL_ANSWER":
            break
        fn = TOOL_REGISTRY.get(tool)
        if fn is None:
            obs = {"ok": False, "error": "UnknownTool"}
        else:
            try:
                obs = fn(workdir, **args)
            except Exception as exc:
                obs = {"ok": False, "error": type(exc).__name__, "detail": str(exc)}
        status = "ok" if obs.get("ok") else "error"
        if status == "ok" and any(e["status"] == "error" for e in trace):
            status = "recovered"
        trace.append({
            "step": step,
            "thought": decision.get("thought", ""),
            "tool": tool,
            "args": args,
            "status": status,
            "observation": obs,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        })
        if tool == "write_report" and obs.get("ok"):
            break

    trace_path = workdir / "trace.jsonl"
    trace_path.write_text("\n".join(json.dumps(r) for r in trace) + "\n", encoding="utf-8")
    lesson = f"Inspect '{telemetry_rel}' directly in data/ before checking IRF540N thermal/Vds thresholds."
    mem.store_aar(goal, lesson, len(trace))
    return {"goal": goal, "steps": len(trace), "recalled": len(precedents), "trace_path": str(trace_path)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("goal", nargs="?", default="Diagnose IoT fleet overvoltage and thermal anomalies.")
    ap.add_argument("--telemetry", default="data/iot_sensor_log.json")
    ap.add_argument("--mock-llm", action="store_true")
    args = ap.parse_args()
    print(json.dumps(run_agent(args.goal, telemetry_rel=args.telemetry, mock_llm=args.mock_llm), indent=2))
