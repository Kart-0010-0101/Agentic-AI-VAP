"""AES-256-GCM encryption/decryption helpers for hidden edge cases and locked branch bundles."""

from __future__ import annotations

import hashlib
import io
import json
import os
import zipfile
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC_HEADER = b"VAPENC1\x00"
SALT_LEN = 16
NONCE_LEN = 12
PBKDF2_ITERS = 390_000

DEFAULT_VAULT_PATH = Path(__file__).resolve().parent / "hidden_cases.enc"
DEFAULT_EVAL_SECRET_ENV = "EVAL_SECRET_KEY"


def _derive_key(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERS, dklen=32)


def encrypt_bytes(data: bytes, password: str) -> bytes:
    """Encrypt raw bytes with PBKDF2-HMAC-SHA256 + AES-256-GCM."""
    if not password:
        raise ValueError("Encryption password must be non-empty.")
    salt = os.urandom(SALT_LEN)
    nonce = os.urandom(NONCE_LEN)
    key = _derive_key(password, salt)
    ciphertext = AESGCM(key).encrypt(nonce, data, MAGIC_HEADER)
    return MAGIC_HEADER + salt + nonce + ciphertext


def decrypt_bytes(blob: bytes, password: str) -> bytes:
    """Decrypt bytes created by encrypt_bytes(); raises ValueError on wrong password or tamper."""
    if not blob.startswith(MAGIC_HEADER) or len(blob) < len(MAGIC_HEADER) + SALT_LEN + NONCE_LEN + 16:
        raise ValueError("Invalid encrypted vault header or truncated payload.")
    offset = len(MAGIC_HEADER)
    salt = blob[offset : offset + SALT_LEN]
    nonce = blob[offset + SALT_LEN : offset + SALT_LEN + NONCE_LEN]
    ciphertext = blob[offset + SALT_LEN + NONCE_LEN :]
    key = _derive_key(password, salt)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, MAGIC_HEADER)
    except InvalidTag as exc:
        raise ValueError("Decryption failed: wrong password or corrupted encrypted file.") from exc


def encrypt_json(obj: Any, password: str, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8")
    out_path.write_bytes(encrypt_bytes(raw, password))
    return out_path


def decrypt_json(enc_path: Path, password: str) -> Any:
    raw = decrypt_bytes(enc_path.read_bytes(), password)
    return json.loads(raw.decode("utf-8"))


def encrypt_directory(
    src_dir: Path,
    password: str,
    out_path: Path,
    exclude_names: set[str] | None = None,
) -> Path:
    """Zip `src_dir` cleanly in memory and write an AES-256-GCM encrypted bundle."""
    skip = exclude_names or {".git", ".venv", "__pycache__", ".pytest_cache", ".env"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(src_dir.rglob("*")):
            if any(part in skip for part in path.relative_to(src_dir).parts):
                continue
            if path.is_file():
                zf.write(path, arcname=path.relative_to(src_dir).as_posix())
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(encrypt_bytes(buf.getvalue(), password))
    return out_path


def decrypt_directory(enc_path: Path, password: str, dest_dir: Path) -> list[str]:
    """Decrypt an AES-256-GCM directory bundle safely into `dest_dir`."""
    raw_zip = decrypt_bytes(enc_path.read_bytes(), password)
    dest_dir.mkdir(parents=True, exist_ok=True)
    root = dest_dir.resolve()
    extracted: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        for member in zf.infolist():
            target = (dest_dir / member.filename).resolve()
            if root not in target.parents and target != root:
                raise PermissionError(f"Blocked unsafe zip path: {member.filename}")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(member))
                extracted.append(member.filename)
    return extracted


def load_hidden_vault(enc_path: Path | None = None, secret_key: str | None = None) -> dict[str, Any]:
    """Decrypt hidden_cases.enc in memory using secret_key or EVAL_SECRET_KEY env var."""
    path = enc_path or DEFAULT_VAULT_PATH
    key = (secret_key or os.environ.get(DEFAULT_EVAL_SECRET_ENV, "")).strip()
    if not key:
        raise RuntimeError(
            f"Missing {DEFAULT_EVAL_SECRET_ENV} environment variable required to unlock {path.name}."
        )
    if not path.is_file():
        raise FileNotFoundError(f"Encrypted hidden cases vault not found: {path}")
    return decrypt_json(path, key)
