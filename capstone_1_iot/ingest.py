"""Capstone 1 (IoT Fleet): Save domain rules to ChromaDB safely."""

from __future__ import annotations

from pathlib import Path
import chromadb

BASE_DIR = Path(__file__).resolve().parent


def _extract_markdown_chunks(path: Path) -> list[tuple[str, str, str]]:
    """Extract (doc_id, chunk_text, section) tuples from a Markdown spec file."""
    chunks: list[tuple[str, str, str]] = []
    heading = path.stem.replace("_", " ")
    for line_idx, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        clean = raw_line.strip()
        if not clean:
            continue
        if clean.startswith("#"):
            heading_text = clean.lstrip("#").strip()
            if heading_text:
                heading = heading_text
            continue
        body = clean.lstrip("-* ").strip()
        if len(body) <= 10:
            continue
        chunk_text = f"{heading}: {body}" if heading else body
        chunks.append((f"{path.name}::{line_idx}", chunk_text, heading))
    return chunks


def ingest_domain_kb(data_dir: Path | None = None, db_dir: Path | None = None) -> int:
    """Idempotently index all Markdown hardware specs from data_dir into ChromaDB."""
    data_dir = data_dir or (BASE_DIR / "data")
    db_dir = db_dir or (BASE_DIR / "capstone_memory")
    db_dir.mkdir(parents=True, exist_ok=True)

    client = chromadb.PersistentClient(path=str(db_dir))
    col = client.get_or_create_collection("iot_specs")
    if not data_dir.is_dir():
        return col.count()

    docs, ids, metas = [], [], []
    sources: list[str] = []
    for path in sorted(data_dir.glob("*.md")):
        sources.append(path.name)
        for doc_id, chunk_text, section in _extract_markdown_chunks(path):
            docs.append(chunk_text)
            ids.append(doc_id)
            metas.append({"source": path.name, "section": section})

    for source in sources:
        col.delete(where={"source": source})
    if docs:
        col.upsert(documents=docs, ids=ids, metadatas=metas)
    return col.count()


if __name__ == "__main__":
    print(f"Indexed {ingest_domain_kb()} IoT spec rules.")
