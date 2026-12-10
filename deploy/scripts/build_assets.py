"""Build and verify the serverless artefacts in ``deploy/data``.

Run from the repository root after the local ingestion stages (``01`` -> ``03``):

    ..\\.venv\\Scripts\\python.exe deploy\\scripts\\build_assets.py

Outputs
-------
* ``index.npz``      - chunk ids, 384-dim embeddings (copied from Chroma),
                       documents and metadata for the deployed retriever.
* ``tokenizer.json``  - the MiniLM tokenizer used by onnxruntime.
* ``model.onnx``      - ``all-MiniLM-L6-v2`` exported to ONNX (fp32).

Dynamic quantisation was measured and rejected: per-channel int8 dropped the
worst-case cosine similarity to 0.9868 and only 5-9 of 48 probe questions
retrieved the same top-10 chunks as Chroma, which would put the accuracy gates
at risk. The fp32 export matches ``SentenceTransformer`` exactly (cosine
1.000000, 48/48 identical retrievals) at 91 MB, comfortably inside the 500 MB
Function bundle limit.

The script verifies the exported encoder against ``SentenceTransformer`` and the
ONNX/NumPy index against ChromaDB, printing the worst cosine similarity and the
number of retrieval disagreements. It exits non-zero if the parity bar is not
met, so a stale or mis-exported artefact cannot be deployed silently.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DATA = ROOT / "deploy" / "data"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ROOT))

from app.config import CHUNKS_PATH  # noqa: E402
from app.pipeline.embedder import (  # noqa: E402
    embed_query as torch_embed_query,
    get_collection,
    get_model,
)
from deploy.onnx_embedder import Encoder  # noqa: E402
from deploy.serverless_retrieval import LocalCollection  # noqa: E402

GOLDEN_PATH = BACKEND / "tests" / "data" / "golden_qa.jsonl"
NEGATIVE_PATH = BACKEND / "tests" / "data" / "negative_cases.jsonl"
MAX_SEQ_LENGTH = 256
MIN_COSINE = 0.999


def _load_jsonl(path: Path) -> list[dict[str, object]]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _questions() -> list[str]:
    rows = _load_jsonl(GOLDEN_PATH) + _load_jsonl(NEGATIVE_PATH)
    return [str(row["question"]) for row in rows]


def export_index() -> Path:
    chunks = _load_jsonl(CHUNKS_PATH)
    ids = [str(chunk["id"]) for chunk in chunks]
    collection = get_collection()
    stored = collection.get(ids=ids, include=["embeddings"])

    by_id = {
        str(chunk_id): np.asarray(vector, dtype=np.float32)
        for chunk_id, vector in zip(stored["ids"], stored["embeddings"])
    }
    missing = [chunk_id for chunk_id in ids if chunk_id not in by_id]
    if missing:
        raise SystemExit(f"Chroma is missing {len(missing)} chunk(s): {missing[:3]}")

    embeddings = np.stack([by_id[chunk_id] for chunk_id in ids])
    if embeddings.shape != (len(chunks), 384):
        raise SystemExit(f"unexpected embedding shape {embeddings.shape}")

    DATA.mkdir(parents=True, exist_ok=True)
    target = DATA / "index.npz"
    np.savez_compressed(
        target,
        ids=np.array(ids),
        embeddings=embeddings,
        documents=np.array([str(chunk["text"]) for chunk in chunks]),
        metadatas=json.dumps(
            [chunk["metadata"] for chunk in chunks], ensure_ascii=False
        ),
    )
    print(f"index.npz: {len(chunks)} chunks, {embeddings.shape[1]} dims")
    return target


def export_onnx(model_name: str = "sentence-transformers/all-MiniLM-L6-v2") -> Path:
    import torch  # noqa: PLC0415
    from transformers import AutoModel, AutoTokenizer  # noqa: PLC0415

    DATA.mkdir(parents=True, exist_ok=True)
    tokenizer = AutoTokenizer.from_pretrained(model_name, cache_dir=None)
    model = AutoModel.from_pretrained(model_name, cache_dir=None)
    model.eval()

    sample = tokenizer(
        ["warm up the encoder"],
        return_tensors="pt",
        padding=True,
        truncation=True,
        max_length=MAX_SEQ_LENGTH,
    )
    inputs = (
        sample["input_ids"],
        sample["attention_mask"],
        sample["token_type_ids"],
    )
    dynamic_axes = {
        "input_ids": {0: "batch", 1: "sequence"},
        "attention_mask": {0: "batch", 1: "sequence"},
        "token_type_ids": {0: "batch", 1: "sequence"},
        "last_hidden_state": {0: "batch", 1: "sequence"},
    }

    model_path = DATA / "model.onnx"
    export_kwargs = dict(
        input_names=["input_ids", "attention_mask", "token_type_ids"],
        output_names=["last_hidden_state"],
        dynamic_axes=dynamic_axes,
        opset_version=17,
        do_constant_folding=True,
    )
    try:
        torch.onnx.export(model, inputs, str(model_path), dynamo=False, **export_kwargs)
    except TypeError:  # torch < 2.5 has no ``dynamo`` switch
        torch.onnx.export(model, inputs, str(model_path), **export_kwargs)

    tokenizer.save_pretrained(DATA)
    for extra in ("tokenizer_config.json", "special_tokens_map.json", "vocab.txt"):
        (DATA / extra).unlink(missing_ok=True)

    print(f"model.onnx: {model_path.stat().st_size / 1e6:.1f} MB (fp32)")
    return model_path


def verify(model_path: Path, index_path: Path) -> None:
    torch_model = get_model()
    encoder = Encoder(model_path, DATA / "tokenizer.json")
    collection = get_collection()
    local = LocalCollection(index_path)
    questions = _questions()

    torch_vectors = np.asarray(
        torch_model.encode(
            questions, normalize_embeddings=True, convert_to_numpy=True
        ),
        dtype=np.float32,
    )
    onnx_vectors = encoder.encode(questions)

    cosines = (torch_vectors * onnx_vectors).sum(axis=1)
    worst_index = int(np.argmin(cosines))
    print(
        f"embedding parity: min cosine {cosines.min():.6f} "
        f"(worst: {questions[worst_index][:60]!r})"
    )

    disagreements = 0
    worst_gap = 0.0
    for question, onnx_vector in zip(questions, onnx_vectors):
        torch_vector = torch_embed_query(question)
        chroma = collection.query(
            query_embeddings=[torch_vector],
            n_results=10,
            include=["documents", "metadatas", "distances"],
        )
        serverless = local.query(
            query_embeddings=[onnx_vector.tolist()],
            n_results=10,
            include=["documents", "metadatas", "distances"],
        )
        if chroma["ids"][0] != serverless["ids"][0]:
            disagreements += 1
        for left, right in zip(chroma["distances"][0], serverless["distances"][0]):
            worst_gap = max(worst_gap, abs(left - right))

    print(
        f"retrieval parity: {len(questions) - disagreements}/{len(questions)} "
        f"identical top-10, max distance gap {worst_gap:.2e}"
    )

    if cosines.min() < MIN_COSINE or disagreements:
        raise SystemExit("Parity check failed; do not deploy these artefacts.")


def main() -> int:
    index_path = export_index()
    model_path = export_onnx()
    verify(model_path, index_path)
    print("Serverless artefacts ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
