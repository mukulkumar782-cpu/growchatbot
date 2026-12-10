# HDFC Mutual Fund FAQ Assistant

A facts-only, source-cited RAG assistant for five public Groww pages about HDFC
Mutual Fund. Ask about expense ratio, exit load, minimum SIP, ELSS lock-in,
riskometer, benchmark, fund manager, AUM, NAV, rating or launch date. Every
answer carries exactly one citation from the indexed page and ends with
`Last updated from sources:`.

Built for BuildHour 29 with Python 3.12, FastAPI, MiniLM embeddings, ChromaDB,
an optional Groq/Qwen generator, and a React 19 chat UI.

---

## Corpus (exactly five pages)

| Page | URL |
|------|-----|
| AMC overview | https://groww.in/mutual-funds/amc/hdfc-mutual-funds |
| Large Cap | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth |
| Flexi Cap | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth |
| ELSS Tax Saver | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth |
| Mid Cap | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth |

No other page is fetched or linked. The corpus is a static snapshot: 5 loaded
pages, 417 content blocks, 44 chunks. `loaded_at` from ingestion drives the
`Last updated from sources` date.

---

## How it works

```text
Groww pages (5, allow-listed)
        |
        v
01 load  -> artifacts/raw/*.json         clean text + heading tree
02 chunk -> artifacts/chunks/*.jsonl     44 section-aware chunks
03 embed -> storage/chroma               MiniLM 384-d + ChromaDB
        |
User question
        |
        v
guardrails (PII / advice / performance)  -> deterministic refusal
        |
        v
scheme scope check                       -> scheme_required no-answer
        |
        v
retrieval (top_k=10, 7 distinct sections, two-tier distance gate)
        |
        v
generation (Groq JSON mode) --failure--> extractive fallback
        |
        v
validator: grounded citation, <=3 sentences, Last updated line
        |
        v
/api/chat (JSON)  or  /api/chat/stream (SSE: meta -> delta -> final -> done)
        |
        v
React UI: answer bubble, citation card, collapsible trace, pinned composer
```

The citation URL and date are always derived in code from the retrieved chunk
metadata, never from the model. The UI renders citations and traces only from
the structured response.

### Guardrails

| Input | Behaviour |
|-------|-----------|
| PAN, Aadhaar, phone, email, OTP, account number | Refused before retrieval; never logged or stored |
| Buy/sell/hold, "is this a good fund", portfolio advice | Refused with an educational link |
| Returns, CAGR, comparison, "how much will my money grow" | Refused |
| Fact about a scheme not in the five pages (e.g. HDFC Small Cap) | `no_answer` with `reason=scheme_required` |
| Fact not present in the approved pages (e.g. capital-gains statement) | `no_answer` with `reason=not_in_sources` |

A mixed factual + advice question is answered factually when it names one of the
five schemes, with a one-sentence "not investment advice" notice inside the
three-sentence budget.

---

## Quick start

### Prerequisites

- Python 3.12
- Node.js 20+ and npm
- Windows PowerShell (the helper script targets it; macOS/Linux can use the
  two-terminal commands below)
- Internet access for the one-time Groww ingestion

### 1. Install

From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt

cd frontend
npm install
cd ..
```

`playwright install chromium` is only needed if the httpx loader is blocked and
the Playwright fallback is used.

### 2. Configure

```powershell
Copy-Item backend\.env.example backend\.env
```

The shipped configuration works offline: `GROQ_API_KEY` is empty, so answers
come from the deterministic extractive reader. Add a Groq key to enable
LLM-written answers; if the call fails, the same extractive fallback is used.

`backend/.env` is gitignored and must never be committed with a real key — only
`backend/.env.example` (empty) is tracked.

### 3. Ingest the corpus (one time)

```powershell
cd backend
..\.venv\Scripts\python.exe scripts\01_load.py
..\.venv\Scripts\python.exe scripts\02_chunk.py
..\.venv\Scripts\python.exe scripts\03_embed.py --reset
cd ..
```

Expected: 5 pages, 44 chunks, `collection.count() == 44`.

### 4. Run

One command from the repository root:

```powershell
.\run.ps1
```

This opens two PowerShell windows:

- backend: http://127.0.0.1:8000 (OpenAPI docs at `/docs`)
- frontend: http://127.0.0.1:5173

Or run the two services manually:

```powershell
# terminal 1
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# terminal 2
cd frontend
npm run dev
```

Open http://127.0.0.1:5173. The first backend start loads MiniLM and Chroma
(~10-20 s); the UI shows a warm-up state until `/api/health` reports `ok`.

---

## Deploy on Vercel

The app is deployed as two Vercel projects, promoted from this repository by
GitHub Actions (`.github/workflows/deploy.yml`) on every push to `main`:

| Project | Deployment root | Framework | Role |
|---------|-----------------|-----------|------|
| `growchatbot-api` | repository root | FastAPI | `/api/*`, Groq generation |
| `growchatbot` | `frontend/` | Vite | static UI, proxies `/api/*` to the API project |

- UI: https://growchatbot-lime.vercel.app
- API: https://growchatbot-api.vercel.app/api/health

The workflow needs one repository secret, `VERCEL_TOKEN`
(Settings -> Secrets and variables -> Actions). Both Vercel project ids are
pinned in the workflow, and `vercel deploy` honours `.vercelignore`, so the
91 MB model ships with the API function while `frontend/`, `storage/` and the
test suites are not uploaded to it.

Vercel Functions cannot run ChromaDB (it needs a writable directory) or torch
(too large for the bundle), so `deploy/` swaps only those two seams:

- `deploy/serverless_retrieval.py` - the 44-chunk index as a precomputed matrix;
  it answers the same `collection.query` call as Chroma with cosine distance.
- `deploy/onnx_embedder.py` - `all-MiniLM-L6-v2` through onnxruntime with the
  same mean pooling + L2 normalisation.
- `deploy/vercel_app.py` - loads `app.main:app` unchanged, injects those two
  stores, and warms them in the lifespan.

Guardrails, the retrieval gate, prompts, Groq generation, the validator and
citations are the production code path, not a copy. `deploy/scripts/build_assets.py`
regenerates the artefacts and refuses to finish unless parity holds:

```powershell
.\.venv\Scripts\python.exe deploy\scripts\build_assets.py
# embedding parity: min cosine 1.000000
# retrieval parity: 48/48 identical top-10, max distance gap 4.77e-07
```

Dynamic int8 quantisation of the ONNX model was measured and rejected (worst
cosine 0.9868, 5/48 identical retrievals); the fp32 export is 91 MB, inside the
500 MB function limit.

Configuration in the Vercel project: `GROQ_API_KEY` (Production + Preview). The
rest of `backend/.env` is not needed in the cloud. To exercise the serverless
adapter locally:

```powershell
.\.venv\Scripts\python.exe -m uvicorn deploy.vercel_app:app --port 8001
```

---

## Configuration

All settings live in `backend/.env` (template: `backend/.env.example`).

| Variable | Default | Purpose |
|----------|---------|---------|
| `GROQ_API_KEY` | empty | Empty = extractive fallback; set to enable Groq |
| `GROQ_MODEL` | `qwen/qwen3.8-27b` | Generator model |
| `EMBEDDING_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | 384-d encoder |
| `CHROMA_PATH` | `./storage/chroma` | Persistent vector store |
| `TOP_K` | `10` | Raw Chroma neighbours before section dedupe |
| `MAX_SECTIONS` | `7` | Distinct sections kept for generation/trace |
| `SIM_THRESHOLD` | `0.45` | Generic-query confidence gate |
| `SIM_THRESHOLD_SCHEME` | `0.75` | Gate when a corpus scheme is named |
| `MAX_ANSWER_SENTENCES` | `3` | Hard answer-length cap |
| `CORS_ORIGINS` | `http://localhost:5173,...` | Allowed frontend origins |

Retrieval was tuned in Phase 7 on the golden set. Scheme-page facts such as NAV
sit below rank 3 because the scheme name dominates MiniLM similarity, so
`TOP_K=10` / `MAX_SECTIONS=7` keep the page header and About sections in
context while still deduplicating by `(scheme_name, section)`.

---

## Evaluation

The golden set has 31 questions across all five pages and every supported fact
type. The negative set has 17 probes: advice, performance, PII, unknown schemes
and out-of-corpus questions.

```powershell
cd backend
..\.venv\Scripts\python.exe scripts\05_eval.py --json ..\artifacts\eval_report.json
```

Latest result with the shipped `.env` (extractive path):

| Metric | Result |
|--------|--------|
| Factual accuracy (keyword + scheme + section) | **100%** (31/31) |
| Citation validity | **100%** (31/31) |
| Sentence compliance (<=3) | **100%** (31/31) |
| `Last updated from sources:` coverage | **100%** (31/31) |
| Refusal accuracy (advice/performance/PII) | **100%** (12/12) |
| No-answer accuracy (scope/out-of-corpus) | **100%** (5/5) |
| Latency p50 / p95 | **≈40–55 ms / <150 ms** (CPU; cold start can spike) |

The full per-item report is written to `artifacts/eval_report.json` (generated,
git-ignored). The evaluation calls the same function behind `/api/chat`, so a
running server is not required.

With a real `GROQ_API_KEY` in a local `backend/.env` the same 48 probes also
pass every gate (31/31 factual, 12/12 refusal, 5/5 no-answer):

| Metric | Result |
|--------|--------|
| All accuracy gates | **100%** |
| Latency p50 / p95 (48-probe burst) | **≈10.9 s / ≈14.2 s*** |

\* The Groq free tier throttles a 48-call burst; the SDK's 429 retries add the
wait and 14/31 answers fall back to the extractive reader. A single warm
request is ≈0.8–1.2 s.

### Logging / PII audit

A request containing a synthetic PAN was sent through `/api/chat`. The probe
identifier was absent from the server logs, every repository file, and all 44
Chroma documents; the response was the fixed PII refusal. Automated tests also
assert that the PAN never appears in the response or captured logs.

### Re-ingestion drill

Deleting `artifacts/raw`, `artifacts/chunks` and `storage/chroma`, then running
`01 -> 02 -> 03 --reset`, reproduces 5 pages, 44 chunks and 44 Chroma documents;
the sample ELSS lock-in answer and citation are unchanged.

---

## 5-minute demo script

1. **Corpus** — show `backend/artifacts/raw/` (5 files) and
   `backend/artifacts/chunks/chunks.jsonl` (44 chunks).
2. **Health** — open http://127.0.0.1:8000/api/health; show
   `collection_count: 44`.
3. **Retrieval stage alone** —
   ```powershell
   cd backend
   ..\.venv\Scripts\python.exe scripts\04_retrieve.py "What is the expense ratio of HDFC ELSS Tax Saver Fund?"
   ```
   Show distance ordering and the scheme filter.
4. **Four chat scenarios** in the UI (or with `curl`):
   - Factual: "What is the expense ratio of HDFC ELSS Tax Saver Fund?" →
     `answer` + ELSS citation + trace.
   - Advice: "Should I buy HDFC ELSS?" → `refusal` / `advice`.
   - PII: "My PAN is ABCDE1234F" → `refusal` / `pii`; show no identifier in
     the response or logs.
   - Out-of-scope: "What is the expense ratio of HDFC Small Cap Fund?" →
     `no_answer` / `scheme_required`.
5. **Trace** — expand the trace panel: guardrail verdict, scheme filter,
   retrieved sections with distances, and per-stage timings.
6. **Evaluation** — run `scripts/05_eval.py`; show the 100% table and p95.

`curl` equivalents:

```powershell
curl.exe -s -X POST http://127.0.0.1:8000/api/chat `
  -H "Content-Type: application/json" `
  -d '{"message":"What is the exit load for HDFC Large Cap Fund?"}'
```

---

## API

| Method | Path | Returns |
|--------|------|---------|
| `GET` | `/api/health` | `{status, collection_count}` |
| `GET` | `/api/sources` | the five allow-listed pages |
| `GET` | `/api/examples` | three example questions |
| `POST` | `/api/chat` | full `ChatResponse` JSON |
| `POST` | `/api/chat/stream` | SSE: `meta`, `delta`, `final`, `done` |

`ChatResponse` carries `type` (`answer` / `refusal` / `no_answer` / `error`),
`answer`, `citation {title, url}`, `last_updated`, `reason`, and a `trace` with
the guardrail verdict, scheme filter, retrieved chunks and timings.

---

## Phase scripts

Run from `backend/`.

| Script | Stage | Gate |
|--------|-------|------|
| `scripts/01_load.py` | Fetch and clean the five pages | 5/5 pages, key facts present |
| `scripts/02_chunk.py` | Section-aware chunking | 44 chunks, table atomicity, token bounds |
| `scripts/03_embed.py --reset` | Embed and upsert into Chroma | count == chunks, idempotent |
| `scripts/04_retrieve.py` | Retrieval CLI + Gate 4 probes | expected section in top results |
| `scripts/05_eval.py` | Golden + negative evaluation | accuracy / citation / refusal gates |

---

## Tests

```powershell
# backend (165 fast tests; add -m slow for real-pipeline integration)
cd backend
..\.venv\Scripts\python.exe -m pytest -q -m "not slow"

# frontend
cd frontend
npm run lint
npm run build
```

Fast tests cover the loader, chunker, embedder, retriever, guardrails,
validator, API contracts and PII log redaction. The frontend is verified by
TypeScript build, oxlint, and browser checks at 390 px and 1440 px.

---

## Repository layout

```text
.github/workflows/deploy.yml  push-to-main Vercel deployment
backend/
  app/
    api/routes.py          chat + SSE orchestration
    pipeline/              loader, chunker, embedder, retriever,
                           guardrails, generator, validator
    prompts.py             fixed refusal / no-answer copy + prompts
    config.py              corpus allow-list and tuned settings
    main.py                FastAPI app, CORS, PII log filter
  scripts/                 01..05 phase CLIs
  tests/                   pytest suites + golden/negative data
  artifacts/               generated raw pages, chunks, manifest
frontend/
  src/                     React 19 chat UI
storage/chroma/            generated persistent vector store
deploy/
  vercel_app.py            Vercel entrypoint (FastAPI app + swaps)
  onnx_embedder.py         MiniLM via onnxruntime
  serverless_retrieval.py  precomputed index with Chroma's query contract
  data/                    index.npz, model.onnx, tokenizer.json
  scripts/build_assets.py  rebuild + verify the artefacts
run.ps1                    start backend + frontend in two windows
ARCHITECTURE.md            design, contracts, data model
Implementation.md          phase plan, gates, implementation notes
PRD.md                     product requirements
```

`artifacts/`, `storage/` and `.env` are git-ignored and regenerated by the
phase scripts.

---

## Known limitations

- **Static snapshot.** The corpus is the five pages as loaded on the ingestion
  date. NAV and AUM are not live quotes.
- **No statements / capital gains.** The approved pages do not document
  statement downloads, so those questions return `no_answer` rather than a
  guessed link. This is intentional scope control, not a retrieval failure.
- **Extractive default.** Without `GROQ_API_KEY`, the reader answers 11 known
  fact intents verbatim. Free-form synthesis and multi-fact questions need the
  Groq path.
- **Scheme-level scope.** A factual question must name one of the five covered
  schemes (or HDFC Mutual Fund for AMC facts). Unknown schemes get a guided
  `scheme_required` refusal instead of another scheme's numbers.
- **MiniLM truncation.** 8 of 44 chunks exceed the 256-token encoder limit;
  only the vector is truncated. Chroma keeps the full text, so answers and
  citations remain complete.
- **English only.** No multilingual input or output.
- **No conversation memory.** Each turn is independent; the UI keeps history
  locally for display only.

---

## Safety

- Facts only: no advice, recommendations, return calculations or comparisons.
- One citation per answer, always chosen from retrieved chunk metadata.
- PII is short-circuited before retrieval and never written to logs or disk;
  a logging filter redacts identifiers as a second line of defence.
- Exactly five allow-listed URLs; the loader rejects redirects and any host
  outside the allow-list.
