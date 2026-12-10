"""Query embedding for the deployed API - onnxruntime instead of torch.

``sentence-transformers`` pulls in torch, which is far larger than a Vercel
Function bundle allows. This module reproduces the exact encoder path used for
indexing (``all-MiniLM-L6-v2``):

1. tokenise with the model's own ``tokenizer.json``, truncating at 256 tokens;
2. run the transformer to get ``last_hidden_state``;
3. mean-pool with the attention mask;
4. L2-normalise.

``deploy/scripts/verify_assets.py`` checks that vectors produced here match
``SentenceTransformer.encode`` (cosine >= 0.999) and that retrieval returns the
same chunks as ChromaDB.
"""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

MAX_SEQ_LENGTH = 256

_DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_MODEL_PATH = _DATA_DIR / "model.onnx"
DEFAULT_TOKENIZER_PATH = _DATA_DIR / "tokenizer.json"


class Encoder:
    """Minimal mean-pooling sentence encoder backed by onnxruntime."""

    def __init__(self, model_path: Path, tokenizer_path: Path) -> None:
        import onnxruntime as ort  # noqa: PLC0415 - heavy, keep import local
        from tokenizers import Tokenizer  # noqa: PLC0415

        options = ort.SessionOptions()
        # One thread keeps the function's memory profile predictable; the
        # workload is a single short query per request.
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.log_severity_level = 3

        self.session = ort.InferenceSession(
            str(model_path),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.input_names = {item.name for item in self.session.get_inputs()}
        self.tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self.tokenizer.enable_truncation(max_length=MAX_SEQ_LENGTH)

    def encode(self, texts: list[str]) -> np.ndarray:
        encodings = [self.tokenizer.encode(text or " ") for text in texts]
        width = max(len(encoding.ids) for encoding in encodings)

        input_ids = np.zeros((len(encodings), width), dtype=np.int64)
        attention_mask = np.zeros_like(input_ids)
        for row, encoding in enumerate(encodings):
            length = len(encoding.ids)
            input_ids[row, :length] = encoding.ids
            attention_mask[row, :length] = encoding.attention_mask

        feed: dict[str, np.ndarray] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in self.input_names:
            feed["token_type_ids"] = np.zeros_like(input_ids)

        hidden = self.session.run(["last_hidden_state"], feed)[0]
        weights = attention_mask[..., None].astype(np.float32)
        pooled = (hidden * weights).sum(axis=1) / np.clip(
            weights.sum(axis=1), 1e-9, None
        )
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        return pooled / np.clip(norms, 1e-12, None)

    def embed(self, text: str) -> list[float]:
        return self.encode([text])[0].tolist()


_lock = threading.Lock()
_encoder: Encoder | None = None


def get_encoder() -> Encoder:
    """Load the ONNX session once per warm function instance."""
    global _encoder
    if _encoder is None:
        with _lock:
            if _encoder is None:
                _encoder = Encoder(DEFAULT_MODEL_PATH, DEFAULT_TOKENIZER_PATH)
    return _encoder


def embed_query(text: str) -> list[float]:
    """Drop-in replacement for ``app.pipeline.embedder.embed_query``."""
    return get_encoder().embed(text)
