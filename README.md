# Day 5 — Peer Red-Teaming, Fault Injection, Unseen Tests & Live Defense

Welcome to Day 5 of the **5-Day Value Added Program: Engineering Autonomous Agentic AI Systems with Vector RAG Memory** (Department of ECE, Acharya Institute of Technology).

This branch adds hardened toxic-JSON fault handling across all three capstones and provides the 7-suite `testing/` verification harness.

---

## Day 5 Operating Schedule (09:30 – 17:00)

| Time | Phase | Engineering Activity & Deliverables |
| :--- | :--- | :--- |
| **09:30 – 11:00** *(90 min)* | **1. Teams-of-2 Peer Code & Input Red-Teaming** | Pair up with a partner team on the same track and exchange public GitHub repo URLs. Clone their repo, inspect their tools/loop, craft adversarial inputs (`"NaN"`, `null`, missing keys, wrong root JSON types, malformed JSON, `../../.env` escapes, out-of-domain queries), and submit your **Peer Defect Report** on **`https://agentic-ai-vap.onrender.com/upload`** (`ECE` / `december30`). The platform automatically replays each defect against their repo and credits **Verified Faults Found** to your team on the leaderboard. |
| **11:30 – 13:00** *(90 min)* | **2. Iterative Hardening & Final `/upload` Cutoff** | Fix every defect your partner discovered plus any Day 4 automated grading deductions using the Error-Driven Prompt Iteration Loop below. Add regression `pytest` cases, run `testing/run_all_tests.py`, push to GitHub, and **re-submit on `/upload`** before **13:00**. |
| **14:00 – 16:15** | **3. Live Oral Defense & Viva** | 5-minute live terminal + `trace.jsonl` defense (Batch 1 & Batch 2). Walk through your custom tools, fault recovery lines, and cold-restart memory speedup. |
| **16:15 – 17:00** | **4. `/feedback`, Top-3 Podium & Certificates** | Submit the 2-minute workshop feedback form at **`/feedback`** (`ECE` / `december30`). Once the instructor unlocks certificates on `/scores`, download your **Participation & Score PDF Certificate** from `/upload` and celebrate the **Top-3 Podium** awards! |

---

## Error-Driven Prompt Iteration Loop (Do Not Paste "Fix This Error")

When a peer defect or unseen Batch B test fails, apply this 4-step debugging loop before prompting your AI coding assistant:

1. **Isolate the Failing Layer**: Read the exact `pytest` failure name and traceback line — identify whether the fault is in `ingest.py`, `query.py`, `tools.py`, `memory.py`, or `agent.py`.
2. **State a 1-Sentence Root-Cause Hypothesis**: Example: *"Calling `float('NaN')` succeeded without raising `ValueError`, so the numeric comparison evaluated `False` instead of quarantining the row."*
3. **Write a Scoped Repair Specification**: Include (a) the exact failing test/input, (b) observed vs. expected output dict, and (c) the constraint *"preserve all existing function signatures and the 7-key `trace.jsonl` contract."*
4. **Verify & Inspect Diff**: Re-run `uv run pytest` and review `git diff` line by line so you can defend every change during your 5-minute viva.

---

## Test Files (`testing/`)
- `testing/unseen_benchmarks/` — Unseen Batch B files (`iot_batch_b.json`, `gnb_batch_b.json`, `papers_batch_b.json`, `corrupt_malformed.json`)
- `testing/test_fault_injection.py` — Checks NaN and corrupt JSON quarantine with zero tracebacks
- `testing/test_cross_session_memory.py` — Checks faster Run 2 steps from ChromaDB memory
- `testing/test_trace_contract.py` — Checks the 7 fixed JSON keys in `trace.jsonl`
- `testing/test_repo_hygiene.py` — Checks that `.env` is never tracked in Git and no API keys appear in code
- `testing/run_all_tests.py` — Runs all 7 Day 5 capstone and fault-injection test suites and prints the summary table

## Run All Checks
```powershell
uv sync
uv run python testing/run_all_tests.py
```
