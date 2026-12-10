# Architecture — Groww Mutual Fund FAQ Assistant

**Source of truth:** [`PRD.md`](./PRD.md)
**Target AMC:** HDFC Mutual Fund
**Type:** Build-hour demo / working prototype
**Status:** Draft v1.0

---

## 1. Purpose

This document translates the PRD into an implementable system architecture. It defines:

- the components and their responsibilities,
- the data contracts between RAG stages,
- the request/response flow,
- the guardrail and citation strategy,
- the repository layout, configuration, and testing plan.

The guiding rule from the PRD: **every RAG stage (Loading → Chunking → Embedding → Retrieval) must be an explicit, separately runnable unit**, not a hidden step inside one opaque pipeline.

---

## 2. Architecture Principles

| # | Principle | Consequence |
|---|-----------|-------------|
| P1 | **Stage isolation** | Each stage reads a file/collection and writes a file/collection. Stages can be run and inspected independently. |
| P2 | **Corpus lock** | A single allow-list of 5 URLs is the only permitted network source. Enforced in code, not by convention. |
| P3 | **Citation from metadata, not from the LLM** | The citation URL is attached to the chunk at ingestion and rendered by the backend. The LLM never invents links. |
| P4 | **Deterministic guardrails** | Advice/PII/performance refusals are decided by code before generation, not left to the model. |
| P5 | **Stateless server** | No conversation history or PII is persisted server-side. Chat state lives in the browser only. |
| P6 | **Fail closed** | If retrieval is weak or validation fails, return "not found in sources" with the official link instead of guessing. |
| P7 | **Inspectable demo** | Every response carries stage timings and retrieved chunk metadata for the UI's "pipeline trace" view. |

---

## 3. System Context

```mermaid
flowchart LR
    U[Retail user / support agent] -->|question| FE[Web UI<br/>React + Vite]
    FE -->|POST /api/chat| API[FastAPI backend]
    API --> GR[Guardrails<br/>PII · advice · performance]
    GR --> RET[Retrieval<br/>ChromaDB top-k]
    RET --> GEN[Generation<br/>Groq qwen/qwen3.8-27b]
    GEN --> VAL[Answer validator<br/>sentence count · citation · format]
    VAL -->|answer + citation| FE

    subgraph Offline ingestion pipeline
        L[1. Loading<br/>5 approved URLs] --> C[2. Chunking<br/>section-aware]
        C --> E[3. Embedding<br/>all-MiniLM-L6-v2]
        E --> DB[(ChromaDB<br/>persistent)]
    end

    RET <--> DB
    GROQ[(Groq API)] <--> GEN
```

---

## 4. Component Breakdown

### 4.1 Frontend — `frontend/`

| Concern | Approach |
|---------|----------|
| Framework | React 19 + TypeScript + Vite |
| Styling | Tailwind CSS, Groww-inspired palette (green accent, clean neutral surfaces) |
| Layout | Chat transcript fills the viewport; input bar pinned to the bottom (Claude/ChatGPT pattern) |
| Streaming | Consumes SSE from `/api/chat/stream`; falls back to JSON `/api/chat` |
| Components | `ChatWindow`, `MessageBubble`, `InputBar`, `ExampleChips`, `CitationCard`, `DisclaimerBar`, `PipelineTrace` (collapsible) |
| State | In-memory only (React state). No localStorage of conversations; PII warning in the composer |
| First-run screen | Welcome line + 3 example questions + persistent "Facts-only. No investment advice." |
| Citation rendering | Clickable card rendered from the response's `citation` object; URL never parsed out of prose |
| Refusal rendering | Distinct neutral styling with educational link |

### 4.2 API Layer — `backend/app/api/`

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/api/chat` | POST | Full JSON answer (non-streaming fallback) |
| `/api/chat/stream` | POST | SSE stream: `meta` → `delta*` → `final` |
| `/api/examples` | GET | Returns the 3 starter questions (static config) |
| `/api/sources` | GET | Returns the approved corpus list (for the UI footnote) |
| `/api/health` | GET | Liveness + Chroma collection count + model/config echo |
| `/api/admin/ingest` | POST | Demo-only trigger to run the offline pipeline stage-by-stage (disabled by default via env flag) |

### 4.3 Pipeline — `backend/app/pipeline/`

Deliberately one module per RAG stage:

| Module | Stage | Input | Output |
|--------|-------|-------|--------|
| `loader.py` | **Loading** | allow-listed URLs | `artifacts/raw/<slug>.json` |
| `chunker.py` | **Chunking** | raw JSON | `artifacts/chunks/chunks.jsonl` |
| `embedder.py` | **Embedding** | chunks JSONL | Chroma collection |
| `retriever.py` | **Retrieval** | query string | ranked chunks + scores |
| `guardrails.py` | Guardrails | query string | verdict (`allow` / `pii` / `advice` / `performance`) |
| `generator.py` | Generation | query + chunks | structured answer object |
| `validator.py` | Post-generation | answer object | pass / repair / fallback |

Each stage also has a thin CLI entry point under `backend/scripts/` so it can be demonstrated on its own:

```bash
python scripts/01_load.py        # fetch 5 URLs → artifacts/raw/
python scripts/02_chunk.py       # raw → chunks.jsonl
python scripts/03_embed.py       # chunks → ChromaDB
python scripts/04_retrieve.py "ELSS lock-in?"   # debug retrieval only
```

---

## 5. Data Flow

### 5.1 Offline ingestion (run once, re-runnable)

```mermaid
sequenceDiagram
    participant S as 01_load.py
    participant W as groww.in (5 URLs)
    participant A as artifacts/raw/
    participant C as 02_chunk.py
    participant J as artifacts/chunks/chunks.jsonl
    participant E as 03_embed.py
    participant DB as ChromaDB

    S->>W: GET allow-listed URL (Playwright/httpx)
    W-->>S: HTML / rendered DOM
    S->>S: extract main content + heading tree
    S->>A: {url, title, fetched_at, headings[], text}
    C->>A: read raw JSON
    C->>C: section split → size rules → context header
    C->>J: one JSON object per chunk (+metadata)
    E->>J: read chunks
    E->>E: all-MiniLM-L6-v2 encode (normalized, 384-d)
    E->>DB: upsert(ids, embeddings, documents, metadatas)
```

**Idempotency:** chunk IDs are deterministic — `sha1(source_url + "|" + section + "|" + index)[:16]` — so re-running `03_embed.py` upserts instead of duplicating. The manifest records content hashes to detect changed pages.

### 5.2 Online query

```mermaid
sequenceDiagram
    participant U as Browser
    participant API as FastAPI
    participant G as Guardrails
    participant R as Retriever
    participant DB as ChromaDB
    participant LLM as Groq
    participant V as Validator

    U->>API: POST /api/chat/stream {message}
    API->>G: classify(message)
    alt PII detected
        G-->>API: refuse(pii)
        API-->>U: refusal (no retrieval, nothing stored)
    else advice / performance intent
        G-->>API: refuse(advice) + educational link
        API-->>U: refusal + link
    else factual query
        API->>R: retrieve(message)
        R->>DB: query(embedding, top_k=10, optional scheme filter)
        DB-->>R: chunks + distances
        alt best distance > threshold
            R-->>API: low confidence
            API-->>U: "Not found in the approved sources" + official link
        else
            R-->>API: top 7 distinct sections
            API->>LLM: prompt(rules, context, question)
            LLM-->>API: JSON {answer, cited_url, found}
            API->>V: validate(answer)
            V-->>API: pass / repaired / fallback
            API-->>U: SSE deltas → final answer + citation + last_updated + trace
        end
    end
```

---

## 6. Stage Specifications

### 6.1 Stage 1 — Loading

**Responsibility:** fetch exactly the 5 approved URLs and produce clean text plus heading structure.

- **Allow-list (hard-coded constant, no runtime input):**

  ```python
  ALLOWED_URLS = {
      "hdfc-amc-overview": "https://groww.in/mutual-funds/amc/hdfc-mutual-funds",
      "hdfc-large-cap": "https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth",
      "hdfc-flexi-cap": "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth",
      "hdfc-elss": "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
      "hdfc-mid-cap": "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
  }
  ```

- **Fetcher:** `httpx` first; if the response body lacks scheme content (JS-rendered), fall back to **Playwright headless Chromium** for that page. No link-following: `follow_redirects` is permitted only same-URL, and any discovered `<a>` is ignored.
- **Extraction:** strip nav/footer/ads; keep main content. Preserve headings as an ordered tree so the chunker can segment by structure.
- **Output contract** (`artifacts/raw/<slug>.json`):

  ```json
  {
    "slug": "hdfc-elss",
    "url": "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
    "scheme_name": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
    "page_type": "scheme",
    "title": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
    "fetched_at": "2026-12-05T09:12:00Z",
    "headings": [{ "level": 2, "text": "Lock-in", "block_index": 34 }],
    "blocks": [
      { "type": "heading", "level": 2, "text": "Lock-in" },
      { "type": "paragraph", "text": "Lock-in period: 3 years from the date of investment." },
      { "type": "table", "rows": [["Expense ratio", "0.xx%"]] }
    ]
  }
  ```

- **Ethics/limits:** public pages only, one fetch per run, sane User-Agent, no crawling, respect `robots.txt` intent.

### 6.2 Stage 2 — Chunking

Implements PRD §8.4 exactly.

- Split `blocks` on heading boundaries into leaf sections.
- Prepend the context header to each chunk:
  `Scheme: <scheme_name> | Page: <page_type> | Section: <heading_path> | Source: <url>`
- Size rules: merge < 50 tokens into the neighboring sibling; split > 400 tokens at sentence boundaries into ~300-token pieces with ~50-token overlap **within the same section**.
- Tables serialized as `"<key>: <value>"` lines and kept atomic.
- No chunk crosses a scheme or page boundary.
- **Output contract** (`artifacts/chunks/chunks.jsonl`), one object per line:

  ```json
  {
    "id": "8f3a1c2d9e4b5a6c",
    "text": "Scheme: HDFC ELSS Tax Saver Fund Direct Plan Growth | Page: scheme | Section: Lock-in | Source: https://groww.in/...\nLock-in period: 3 years from the date of investment.",
    "metadata": {
      "source_url": "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
      "scheme_name": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
      "page_type": "scheme",
      "section": "Lock-in",
      "chunk_id": "8f3a1c2d9e4b5a6c",
      "token_count": 42,
      "loaded_at": "2026-12-05T09:12:00Z"
    }
  }
  ```

- **Chunking QA gate:** a script asserts no chunk contains two `Source:` values, no chunk exceeds 450 tokens, every table row remains in one chunk, and every chunk's `scheme_name` is non-empty.

### 6.3 Stage 3 — Embedding

- **Model:** `sentence-transformers/all-MiniLM-L6-v2`, 384 dimensions, max sequence 256 tokens.
- Encode with `normalize_embeddings=True`; truncate long chunks with a warning (chunker is expected to keep chunks under the limit).
- **ChromaDB:** `PersistentClient(path="./storage/chroma")`, collection `hdfc_mf_faq`, `hnsw:space="cosine"`.
- **Upsert payload:** `ids=chunk_id`, `embeddings`, `documents=text`, `metadatas=metadata`.
- Batch size 64; log embedding count vs. chunk count and fail loudly if they differ.
- **Manifest** (`artifacts/manifest.json`): model name, embedding dim, chunk count, collection name, per-page content hashes, run timestamp.

### 6.4 Stage 4 — Retrieval

- Embed the query with the **same** model (no query/passage asymmetry for MiniLM).
- **Scheme detection:** alias map applied before search —

  | Alias | Scheme |
  |-------|--------|
  | large cap, large-cap | HDFC Large Cap Fund Direct Growth |
  | flexi, flexi cap, equity fund | HDFC Flexi Cap Direct Plan Growth |
  | elss, tax saver, 80c | HDFC ELSS Tax Saver Fund Direct Plan Growth |
  | mid cap, midcap | HDFC Mid Cap Fund Direct Growth |
  | amc, fund house, hdfc mutual fund | AMC overview |

  If a scheme is detected, apply a Chroma `where={"scheme_name": ...}` filter; otherwise search across all pages (AMC overview is useful for general "how to download statement" questions).
- Fetch `top_k=10`; keep the best **7 distinct sections** (dedupe by `(scheme_name, section)`). The cap was raised in Phase 7 because scheme-name similarity pushes the page header (NAV, AUM, expense ratio, rating) below rank 3 even when the question asks for one of those facts.
- **Confidence gate (two-tier):** MiniLM cosine distance is dominated by scheme-name overlap, so a single cutoff cannot separate a terse valid query from an off-topic one. Explicit-scheme queries use the looser `SIM_THRESHOLD_SCHEME` (0.75); generic queries use `SIM_THRESHOLD` (0.45). Exceeding the applicable bound → `low_confidence` → "not found in approved sources" + the nearest page link. The gate measures topical relevance; the Phase 5 validator decides whether the retrieved text actually answers the question.
- Return ordered chunks with `distance`, `section`, `scheme_name`, `source_url` for the trace panel.

### 6.5 Guardrails (pre-generation)

Runs **before** retrieval so refusals cost no tokens and no PII ever reaches the model.

| Check | Detection | Response type |
|-------|-----------|---------------|
| **PII** | Regex: PAN `[A-Z]{5}[0-9]{4}[A-Z]`, Aadhaar (12 digits, optional spaces), phone (10 digits), email, OTP-like 4–6 digits near "otp", account-number patterns near "account"/"a/c" | `pii` — "Please don't share PAN, Aadhaar, account numbers, OTPs, email or phone numbers. This demo never stores them." |
| **Advice / opinion** | Intent keywords + optional tiny LLM classifier: "should i", "buy", "sell", "hold", "recommend", "best fund", "good investment", "worth investing", "portfolio", "which fund for me" | `advice` — polite facts-only message + educational link |
| **Performance / comparison** | "returns", "cagr", "xirr", "profit", "compare", "which is better", "how much will", "multiply my money" | `performance` — decline to compute/compare + link to the official scheme page/factsheet reference |

Rule: detection is conservative — when a query mixes a fact with advice ("Expense ratio and should I buy?"), split intent and answer the factual part, then append the no-advice notice. PII always wins and short-circuits.

**Educational link:** default to the approved AMC overview page (`/mutual-funds/amc/hdfc-mutual-funds`) so the citation rule stays inside the corpus. (Open question in the PRD; see §14.)

### 6.6 Generation

- **Provider:** Groq Chat Completions, model `qwen/qwen3.8-27b`, `temperature=0.1`, `max_tokens≈300`, JSON response mode.
- **Prompt contract (system):**

  ```
  You answer facts about mutual fund schemes using ONLY the provided CONTEXT.
  Rules:
  1. Answer in at most 3 short sentences.
  2. Use only facts present in CONTEXT. Never infer or compute returns.
  3. Never give advice, recommendations, or comparisons.
  4. Cite exactly one URL from CONTEXT metadata.
  5. If CONTEXT does not contain the answer, set found=false.
  Return strict JSON: {"answer": string, "cited_url": string, "found": boolean}
  ```

- **User message:** the question + numbered context chunks (text + `source_url` + `section`).
- The backend does **not** trust `cited_url`: it validates it against the allow-list and, on mismatch, replaces it with the `source_url` of the top-ranked retrieved chunk.
- `last_updated` is appended deterministically by the backend from the chunk's `loaded_at` — never generated by the model.

### 6.7 Post-generation Validator

| Check | Action on failure |
|-------|-------------------|
| `found=false` | Convert to `no_answer` template + nearest official link |
| Answer > 3 sentences | Retry once with "shorten to ≤3 sentences"; otherwise truncate at the third sentence boundary |
| Citation not in allow-list | Replace with top chunk's `source_url`; log a warning |
| Advice/performance phrasing detected ("you should", "recommend", "best") | Replace with refusal template |
| A number in the answer is absent from every retrieved chunk (e.g. ₹100 → ₹1100) | Replace with the extractive sentence for that fact; if none exists, `no_answer` |
| Empty answer | Fallback to extractive answer: the top chunk's first fact line + citation |

---

## 7. API Contracts

### 7.1 `POST /api/chat`

Request:

```json
{ "message": "What is the lock-in for HDFC ELSS?", "session_id": "optional-browser-uuid" }
```

Response:

```json
{
  "id": "resp_01J...",
  "type": "answer",
  "answer": "The lock-in period for HDFC ELSS Tax Saver Fund is 3 years from the date of investment.",
  "citation": {
    "title": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
    "url": "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth"
  },
  "last_updated": "2026-12-05",
  "trace": {
    "guardrail": "allow",
    "scheme_filter": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
    "chunks": [
      { "section": "Lock-in", "distance": 0.18, "source_url": "https://groww.in/..." }
    ],
    "timings_ms": { "guardrail": 3, "retrieval": 41, "generation": 820, "validation": 2 }
  }
}
```

`type` ∈ `answer | refusal | no_answer | error`.

Refusal payload:

```json
{
  "id": "resp_...",
  "type": "refusal",
  "reason": "advice",
  "answer": "I can only share factual scheme details and can't give buy/sell or portfolio advice. Here's the official HDFC Mutual Fund page for factual information.",
  "citation": { "title": "HDFC Mutual Fund — AMC overview", "url": "https://groww.in/mutual-funds/amc/hdfc-mutual-funds" },
  "last_updated": "2026-12-05"
}
```

### 7.2 SSE stream (`/api/chat/stream`)

Events: `meta` (trace/grid) → `delta` (answer text tokens) → `final` (citation, last_updated, type) → `done`. The client renders prose as it streams but only shows the citation card from `final`, preserving P3.

---

## 8. Data Model

### 8.1 Chroma collection

| Item | Value |
|------|-------|
| Collection | `hdfc_mf_faq` |
| Distance | cosine |
| Vector dim | 384 |
| Document | chunk text (with context header) |
| Metadata | `source_url`, `scheme_name`, `page_type`, `section`, `chunk_id`, `token_count`, `loaded_at` |

### 8.2 Local artifacts

```
artifacts/
├─ raw/<slug>.json          # Stage 1 output
├─ chunks/chunks.jsonl      # Stage 2 output
├─ manifest.json            # run metadata + hashes
└─ eval/results.json        # golden-set evaluation (optional)
storage/chroma/             # Chroma persistent dir
```

### 8.3 Configuration (`.env`)

```dotenv
GROQ_API_KEY=...
GROQ_MODEL=qwen/qwen3.8-27b
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
CHROMA_PATH=./storage/chroma
CHROMA_COLLECTION=hdfc_mf_faq
TOP_K=10
MAX_SECTIONS=7
SIM_THRESHOLD=0.45
SIM_THRESHOLD_SCHEME=0.75
MAX_ANSWER_SENTENCES=3
ENABLE_ADMIN_INGEST=false
CORS_ORIGINS=http://localhost:5173
```

---

## 9. Repository Layout

```
buildhour 29/
├─ PRD.md
├─ ARCHITECTURE.md
├─ data/problemstatement.txt
├─ backend/
│  ├─ app/
│  │  ├─ main.py               # FastAPI app, CORS, routers
│  │  ├─ config.py             # env loading, constants, ALLOWED_URLS
│  │  ├─ schemas.py            # Pydantic request/response models
│  │  ├─ prompts.py            # system/user prompt templates
│  │  ├─ api/routes.py         # chat, stream, examples, sources, health
│  │  └─ pipeline/
│  │     ├─ loader.py          # Stage 1
│  │     ├─ chunker.py         # Stage 2
│  │     ├─ embedder.py        # Stage 3
│  │     ├─ retriever.py       # Stage 4
│  │     ├─ guardrails.py      # pre-generation checks
│  │     ├─ generator.py       # Groq call
│  │     └─ validator.py       # post-generation checks
│  ├─ scripts/
│  │  ├─ 01_load.py
│  │  ├─ 02_chunk.py
│  │  ├─ 03_embed.py
│  │  ├─ 04_retrieve.py
│  │  └─ 05_eval.py
│  ├─ tests/
│  │  ├─ test_loader.py
│  │  ├─ test_chunker.py
│  │  ├─ test_guardrails.py
│  │  ├─ test_retriever.py
│  │  └─ test_api.py
│  └─ requirements.txt
├─ frontend/
│  ├─ src/
│  │  ├─ App.tsx
│  │  ├─ main.tsx
│  │  ├─ components/          # ChatWindow, MessageBubble, InputBar,
│  │  │                       # ExampleChips, CitationCard, DisclaimerBar,
│  │  │                       # PipelineTrace
│  │  ├─ lib/api.ts           # fetch + SSE client
│  │  └─ lib/types.ts
│  ├─ index.html
│  ├─ tailwind.config.ts
│  └─ package.json
├─ artifacts/                 # generated (gitignored)
└─ storage/                   # generated (gitignored)
```

---

## 10. Cross-Cutting Concerns

### 10.1 PII

- Rejected in the API layer **before** any logging of the message body.
- Logger filter redacts regex-matched identifiers, emails, and long digit runs.
- Server is stateless: request bodies are not written to disk or DB.
- Frontend shows a persistent "Don't share PAN, Aadhaar, OTP, account, email or phone" hint in the composer.

### 10.2 Citation integrity

- `source_url` is the unit of truth, attached at ingestion.
- The allowed-URL set is enforced in the validator (defense in depth).
- UI renders citations from structured fields only; prose links are stripped.

### 10.3 Observability (demo-friendly)

- Every response includes `trace.timings_ms`, guardrail verdict, scheme filter, and top chunks.
- `PipelineTrace` component renders this as a collapsible panel labeled **Loading · Chunking · Embedding · Retrieval**, satisfying the "explicit stages" requirement visibly.
- Structured logs: `request_id`, stage, latency, chunk ids — no raw message after PII redaction.

### 10.4 Error handling

| Failure | Behavior |
|---------|----------|
| Network/fetch error during ingest | Fail the stage, keep prior artifacts; report URL |
| Chroma empty/unavailable | `/api/health` degraded; chat returns `no_answer` with AMC link |
| Groq timeout/rate limit | One retry with backoff; then extractive fallback from top chunk |
| LLM returns invalid JSON | One repair retry; then extractive fallback |
| Low retrieval confidence | `no_answer` + nearest official link |

---

## 11. Security

- API keys only in `.env`; never shipped to the frontend.
- CORS restricted to the dev frontend origin(s).
- `ENABLE_ADMIN_INGEST=false` by default; ingest endpoints are not exposed in demo mode.
- No authentication (demo), but no user data is stored, so blast radius is limited.
- Dependency pinning in `requirements.txt` / `package.json`.

---

## 12. Deployment (Demo)

- **Local:** `uvicorn app.main:app --reload --port 8000` for backend; `npm run dev` for frontend on `:5173` with `/api` proxied to `:8000`.
- **Single-box option:** build the frontend and serve `dist/` as static files from FastAPI for a one-command demo.
- **Optional Docker:** one image for the backend (includes Chroma persisted via volume) and one for the frontend.
- No cloud requirement; the demo runs fully on a laptop except for the Groq API call.

---

## 13. Testing & Evaluation

| Level | What |
|-------|------|
| Unit — loader | URL allow-list rejects anything else; parser extracts headings and tables |
| Unit — chunker | No cross-scheme chunk; tables atomic; token bounds; context header present |
| Unit — guardrails | PAN/Aadhaar/phone/email/OTP rejected; advice and performance intents classified; mixed intent splits correctly |
| Unit — retriever | Known query maps to expected section (lock-in → ELSS Lock-in chunk) |
| Unit — validator | >3 sentences truncated; foreign citation replaced; advice phrases caught |
| Integration | `/api/chat` returns citation, ≤3 sentences, `Last updated from sources:` for each factual topic |
| Golden set | ~25 Q&A pairs across the 5 pages; measure answer accuracy, citation validity, refusal accuracy, latency |
| Negative set | PII strings, "should I buy", "which fund gives best returns", out-of-corpus questions |

**Demo success bar:** ≥ 90% correct on the golden factual set, 100% valid citations, 100% refusal on advice/performance probes, zero PII persisted.

---

## 14. Key Decisions & Open Items

### Decisions taken here

| Decision | Choice | Reason |
|----------|--------|--------|
| Backend language | Python + FastAPI | Native fit for `sentence-transformers`, ChromaDB, Groq SDK |
| Frontend | React + Vite + Tailwind | Fast to build a polished chat UI; simple SSE client |
| Rendering | Playwright fallback | Groww pages are JS-heavy; static fetch alone may miss scheme facts |
| Citation ownership | Backend, from chunk metadata | Prevents hallucinated links (PRD C1/G2) |
| Refusal detection | Deterministic rules first, optional LLM tie-break | Auditable and cheap; meets "no advice" hard constraint |
| Educational link | Approved AMC overview page | Keeps all links inside the approved corpus |
| Server state | None | Simplest PII-safe design |

### Open items carried from the PRD

1. **Educational link for refusals** — AMC overview (inside corpus) vs. an official investor-education page outside the 5 URLs. Current default: AMC overview.
2. **"Last updated from sources" source** — scrape timestamp vs. page-provided metadata. Current default: scrape timestamp recorded in `loaded_at`.
3. **Example questions** — static config vs. dynamically drawn from chunks. Current default: static, curated for demo reliability.
4. **Groq model ID verification** — confirm `qwen/qwen3.8-27b` is available on the account at build time; the architecture accepts any Groq chat model via `GROQ_MODEL`.
5. **Refusal copy** — final wording to be signed off; templates live in `prompts.py`.

---

## 15. Phase → Architecture Mapping

| PRD Phase | Modules | Demoable artifact |
|-----------|---------|-------------------|
| 1 — Loading | `loader.py`, `scripts/01_load.py` | `artifacts/raw/*.json` |
| 2 — Chunking | `chunker.py`, `scripts/02_chunk.py` | `artifacts/chunks/chunks.jsonl` |
| 3 — Embedding | `embedder.py`, `scripts/03_embed.py` | populated `hdfc_mf_faq` collection |
| 4 — Retrieval | `retriever.py`, `scripts/04_retrieve.py` | ranked chunks + distances for a query |
| 5 — Generation & Guardrails | `guardrails.py`, `generator.py`, `validator.py` | cited, ≤3-sentence answer JSON |
| 6 — UI | `frontend/` | chat screen with evidence panel |
