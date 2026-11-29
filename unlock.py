"""Decrypt and extract evaluator_locked.enc (VAP Hybrid Auto-Evaluator & Hidden Edge-Case Vault) using AES-256-GCM."""

from __future__ import annotations

import argparse
import getpass
import io
import sys
import zipfile
from pathlib import Path

try:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
except ImportError:
    print(
        "Missing dependency: cryptography.\n"
        "Run with uv:  uv run --with cryptography python unlock.py\n"
        "Or install:   pip install cryptography",
        file=sys.stderr,
    )
    sys.exit(2)

MAGIC = b"VAPENC1\x00"
PBKDF2_ITERS = 390_000
DEFAULT_ENC = Path(__file__).resolve().parent / "evaluator_locked.enc"


def unlock(enc_path: Path, out_dir: Path, password: str) -> int:
    blob = enc_path.read_bytes()
    if len(blob) < 52 or blob[:8] != MAGIC:
        raise ValueError("Invalid or unsupported encrypted bundle header.")
    salt = blob[8:24]
    nonce = blob[24:36]
    ciphertext = blob[36:]

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERS,
    )
    key = kdf.derive(password.encode("utf-8"))
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, MAGIC)
    except Exception as exc:
        raise ValueError("Decryption failed: wrong password or corrupted archive.") from exc

    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir.resolve()
    count = 0
    with zipfile.ZipFile(io.BytesIO(plaintext), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            target = (base / info.filename).resolve()
            if base not in target.parents:
                raise ValueError(f"Blocked unsafe archive path: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info))
            count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="Unlock VAP Hybrid Auto-Evaluator & Hidden Edge-Case Vault")
    parser.add_argument("--archive", default=str(DEFAULT_ENC), help="Path to encrypted .enc file")
    parser.add_argument("--out", default="unlocked_evaluator", help="Output extraction directory")
    parser.add_argument("--password", default="", help="Vault password (prompted securely if omitted)")
    args = parser.parse_args()

    password = args.password or getpass.getpass("Enter vault password: ")
    try:
        n = unlock(Path(args.archive), Path(args.out), password)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Unlocked {n} files into {Path(args.out).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
