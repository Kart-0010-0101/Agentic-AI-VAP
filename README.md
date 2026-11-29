# Agentic AI VAP — Protected Instructor & Slide Vault (`guides`)

This branch stores all 5 PowerPoint decks (with embedded 3D videos), all 5 Instructor Day Prep PDFs, the 3 A4 VAP Handbooks, the Codebase & Auto-Evaluator Guide, and all generator scripts inside an **AES-256-GCM encrypted archive** (`guides_locked.enc`).

## Unlock Locally (Instructor Only)

```powershell
uv run --with cryptography python unlock.py
```

Files extract cleanly into `./unlocked_guides/` after entering the instructor passphrase.
