"""Search short ECE sentences by meaning with ChromaDB."""

from __future__ import annotations

import sys

import chromadb

DEFAULT_QUERY = "How does a transistor work?"


def run_demo(query: str = DEFAULT_QUERY) -> dict:
    client = chromadb.Client()
    collection = client.get_or_create_collection("day1_semantic_demo")
    collection.upsert(
        documents=[
            "The MOSFET gate voltage controls the channel drain current.",
            "A capacitor stores electrostatic energy inside an electric field.",
            "Python uses indentation cleanly to delimit code blocks.",
        ],
        ids=["doc1", "doc2", "doc3"],
    )
    results = collection.query(
        query_texts=[query],
        n_results=3,
        include=["documents", "distances"],
    )
    return results


if __name__ == "__main__":
    query = " ".join(sys.argv[1:]).strip() or DEFAULT_QUERY
    res = run_demo(query)
    print(f"Query: {query!r}")
    for doc, dist in zip(res["documents"][0], res["distances"][0]):
        print(f"  dist={dist:.3f} | {doc}")
