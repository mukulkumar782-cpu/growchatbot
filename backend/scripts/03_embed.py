"""Stage 3 CLI — embed the chunk corpus into ChromaDB.

Run from the ``backend`` directory, after ``02_chunk.py``:

    python scripts/03_embed.py
    python scripts/03_embed.py --reset     # drop and rebuild the collection
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import (  # noqa: E402
    CHROMA_COLLECTION,
    CHROMA_PATH,
    EMBEDDING_DIM,
    MANIFEST_PATH,
)
from app.pipeline.embedder import (  # noqa: E402
    EmbeddingError,
    embed_corpus,
    embed_query,
    get_collection,
    reset_collection,
)

logger = logging.getLogger("embed")

DEFAULT_CHECK = "ELSS lock in"


def _similarity_check(
    collection: Any, query: str, n_results: int = 3
) -> dict[str, Any]:
    return collection.query(
        query_embeddings=[embed_query(query)],
        n_results=n_results,
        include=["documents", "metadatas", "distances"],
    )


def _manifest_ok() -> tuple[bool, str]:
    if not MANIFEST_PATH.exists():
        return False, "manifest.json missing"
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    embedding = manifest.get("embedding", {})
    ok = embedding.get("dimension") == EMBEDDING_DIM and bool(
        embedding.get("model")
    )
    detail = (
        f"model={embedding.get('model')} dim={embedding.get('dimension')}"
        if embedding
        else "no embedding section"
    )
    return ok, detail


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete the Chroma collection before embedding.",
    )
    parser.add_argument(
        "--check",
        default=DEFAULT_CHECK,
        help=f"Similarity probe query (default: {DEFAULT_CHECK!r}).",
    )
    parser.add_argument(
        "--skip-check",
        action="store_true",
        help="Skip the similarity probe.",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s | %(message)s"
    )

    try:
        if args.reset:
            reset_collection(CHROMA_PATH, CHROMA_COLLECTION)

        collection = get_collection(CHROMA_PATH, CHROMA_COLLECTION)
        before = int(collection.count())

        stats = embed_corpus(collection=collection)

        after = int(collection.count())
        peek = collection.peek(1)
    except EmbeddingError as exc:
        print(f"\nEMBEDDING FAILED: {exc}")
        return 1

    print(f"\nEmbedded {stats.chunk_count} chunks in {stats.batches} batch(es)")
    print(
        f"Model: {stats.model_name} | dim={stats.dimension} | "
        f"elapsed={stats.elapsed_ms} ms"
    )
    print(f"Chroma: {CHROMA_PATH} | collection={CHROMA_COLLECTION}")
    print(f"Collection count: {before} -> {after}")
    print(f"Stale IDs removed: {stats.stale_ids_removed}")

    checks: list[tuple[bool, str]] = [
        (
            after == stats.chunk_count,
            f"collection.count() == chunk count ({after}/{stats.chunk_count})",
        ),
        (
            before == after or before == 0,
            "upsert is idempotent (count unchanged on re-run)",
        ),
        (
            bool(peek.get("documents"))
            and peek["documents"][0].startswith("Scheme: "),
            "peek(1) document starts with 'Scheme:'",
        ),
    ]

    manifest_ok, manifest_detail = _manifest_ok()
    checks.append((manifest_ok, f"manifest records model + {EMBEDDING_DIM} dims ({manifest_detail})"))

    if not args.skip_check:
        results = _similarity_check(collection, args.check)
        documents = (results.get("documents") or [[]])[0]
        metadatas = (results.get("metadatas") or [[]])[0]
        distances = (results.get("distances") or [[]])[0]

        print(f"\nSimilarity probe: {args.check!r}")
        for rank, (document, metadata, distance) in enumerate(
            zip(documents, metadatas, distances), start=1
        ):
            scheme = (metadata or {}).get("scheme_name", "?")
            section = (metadata or {}).get("section", "?")
            first_line = document.splitlines()[0] if document else ""
            print(
                f"  {rank}. distance={distance:.4f} | {scheme} | "
                f"{section[-60:]} | {first_line[:80]}"
            )

        if args.check == DEFAULT_CHECK:
            top_document = documents[0] if documents else ""
            top_metadata = metadatas[0] if metadatas else {}
            sensible = (
                "ELSS" in str(top_metadata.get("scheme_name", ""))
                and "lock-in" in top_document.lower()
            )
            checks.append(
                (
                    sensible,
                    "similarity probe returns the ELSS lock-in chunk",
                )
            )
        else:
            checks.append((bool(documents), "similarity probe returns a neighbour"))

    print("\nGate 3 checklist:")
    for passed, label in checks:
        print(f"  [{'x' if passed else ' '}] {label}")

    if not all(passed for passed, _ in checks):
        print("\nGATE 3 FAILED")
        return 1

    print("\nGate 3 PASSED. Re-run the script to confirm the count stays stable.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
