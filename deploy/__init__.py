"""Serverless deployment adapter for the Groww MF FAQ assistant.

The local pipeline (Phases 0-7) uses ChromaDB plus a torch-backed
``sentence-transformers`` encoder. Neither fits in a Vercel Function bundle, so
this package keeps the production code untouched and swaps only the two
storage/embedding seams:

* ``deploy/onnx_embedder.py`` - ``all-MiniLM-L6-v2`` via onnxruntime, with the
  same mean-pooling + L2 normalisation used by sentence-transformers.
* ``deploy/serverless_retrieval.py`` - the 44-chunk index as a precomputed
  matrix, answering the same ``collection.query`` calls as Chroma with cosine
  distance.

Everything else (guardrails, retrieval gate, Groq generation, validator,
citations) is imported from ``backend/app`` unchanged.
"""
