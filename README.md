# Agentic AI VAP — Live Poll, Auto-Evaluation Portal, Leaderboard & Certificates

Dedicated Render deployment branch (`https://agentic-ai-vap.onrender.com/`) for the **5-Day Value Added Program: Engineering Autonomous Agentic AI Systems with Vector RAG Memory** (Department of ECE, Acharya Institute of Technology).

## Routes & Roles
- **Public Health Probe**: `/health`
- **Student Portal (`ECE` / `december30`)**:
  - `/vote` — Anonymous opening baseline mobile poll
  - `/upload` — Submit Name, Portrait Photo, USN, College, and Public GitHub Repo URL for hybrid automated grading + Day 5 Peer Defect Report replay + Participation Certificate PDF download
  - `/feedback` — 5-question workshop rating form (1–5 stars) + suggestions
- **Instructor Command Center (`ECEKART` / `30december2222`)**:
  - `/poll` / `/present` — Projector live poll results & controls
  - `/scores` — Auto-refreshing ranked leaderboard (`Edge Cases X/15`, `Peer Faults Found`, 5-category breakdown), Certificate Release Lock toggle, Kahoot-style Animated Top-3 Podium, Top-3 Winner PDF certificates, Feedback Analytics, CSV & JSON Backup Export/Import
  - `/logs` & `/logs/<submission_id>` — Detailed failed checks, hidden edge-case diagnostics, and tracebacks per student

## Render Environment Variables
Set these secret variables in the Render Dashboard (never commit them):
- `DATABASE_URL` — Free Neon Postgres connection string (falls back to local JSON if unset)
- `GROQ_API_KEYS` — Up to 5 comma-separated free Groq API keys for automatic 429 rotation
- `EVAL_SECRET_KEY` — Vault passphrase (`Acharya-Eval-Vault-2026`) decrypting `live_poll/evaluator/hidden_cases.enc` in RAM

## Keep Render Free Awake on Day 4 & Day 5
```powershell
uv run python live_poll/keep_alive.py
```

## Run Locally & Test
```powershell
uv sync
uv run pytest live_poll/test_poll.py -v
uv run python live_poll/poll_server.py --port 8765
```
