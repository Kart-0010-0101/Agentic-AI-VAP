"""Pre-download and extract ChromaDB's all-MiniLM-L6-v2 ONNX model once using ~20 MB RAM (zero chromadb import).

Run during Render Build Command so the extracted model is baked into the deployed app directory
and NEVER re-downloaded at runtime:
    pip install -r live_poll/requirements.txt && python live_poll/cache_onnx.py
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tarfile
from pathlib import Path

import requests

MODEL_URL = "https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz"
MODEL_SHA256 = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
REQUIRED_FILES = (
    "config.json",
    "model.onnx",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "tokenizer.json",
    "vocab.txt",
)

DEFAULT_CACHE_DIR = Path(__file__).resolve().parent / ".onnx_cache" / "all-MiniLM-L6-v2"


def is_cached(cache_dir: Path = DEFAULT_CACHE_DIR) -> bool:
    onnx_dir = cache_dir / "onnx"
    return all((onnx_dir / fname).is_file() for fname in REQUIRED_FILES)


def ensure_onnx_cached(cache_dir: Path = DEFAULT_CACHE_DIR) -> Path:
    """Download & extract all-MiniLM-L6-v2 once, then delete the 79 MB .tar.gz immediately."""
    if is_cached(cache_dir):
        return cache_dir

    # Fast path: reuse existing user Chroma cache if already extracted locally
    home_onnx = Path.home() / ".cache" / "chroma" / "onnx_models" / "all-MiniLM-L6-v2" / "onnx"
    if all((home_onnx / fname).is_file() for fname in REQUIRED_FILES):
        target_onnx = cache_dir / "onnx"
        target_onnx.mkdir(parents=True, exist_ok=True)
        for fname in REQUIRED_FILES:
            shutil.copy2(home_onnx / fname, target_onnx / fname)
        print(f"[ONNX-CACHE] Reused local cache into {target_onnx}", flush=True)
        return cache_dir

    cache_dir.mkdir(parents=True, exist_ok=True)
    archive = cache_dir / "onnx.tar.gz"
    tmp_archive = cache_dir / "onnx.tar.gz.part"

    print(f"[ONNX-CACHE] Downloading all-MiniLM-L6-v2 once into {cache_dir} ...", flush=True)
    h = hashlib.sha256()
    with requests.get(MODEL_URL, stream=True, timeout=180) as resp:
        resp.raise_for_status()
        with tmp_archive.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=262_144):
                if chunk:
                    fh.write(chunk)
                    h.update(chunk)

    digest = h.hexdigest()
    if digest != MODEL_SHA256:
        tmp_archive.unlink(missing_ok=True)
        raise RuntimeError(f"ONNX archive SHA-256 mismatch: expected {MODEL_SHA256}, got {digest}")

    os.replace(tmp_archive, archive)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            if sys.version_info >= (3, 12):
                tar.extractall(path=cache_dir, filter="data")
            else:
                tar.extractall(path=cache_dir)
    finally:
        # Remove the 79 MB compressed archive immediately so it never consumes disk/page-cache RAM
        archive.unlink(missing_ok=True)

    if not is_cached(cache_dir):
        raise RuntimeError(f"ONNX extraction incomplete in {cache_dir / 'onnx'}")
    print(f"[ONNX-CACHE] Ready (extracted & cleaned archive): {cache_dir / 'onnx'}", flush=True)
    return cache_dir


if __name__ == "__main__":
    ensure_onnx_cached()
