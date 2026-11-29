# Agentic AI VAP — Protected Auto-Evaluator Vault (`auto-evaluator`)

This branch stores the full hybrid auto-evaluator engine, 5-key Groq rotation pool, starter-code AST fingerprinting guard, and hidden edge-case grading scripts inside an **AES-256-GCM encrypted archive** (`evaluator_locked.enc`) so hidden evaluation details cannot be read by cloning the repository.

## Unlock Locally (Instructor Only)

```powershell
uv run --with cryptography python unlock.py
```

Files extract cleanly into `./unlocked_evaluator/` after entering the evaluator vault passphrase.
