# Product Requirements Document (PRD)

**Project:** Groww Mutual Fund FAQ Assistant
**Reference App:** Groww — https://groww.in/
**Target AMC:** HDFC Mutual Fund
**Document Type:** Build-hour demo / working prototype
**Status:** Draft v1.0

---

## 1. Overview

We are building a small **FAQ assistant** that answers factual questions about mutual fund schemes — expense ratio, exit load, minimum SIP, lock-in (ELSS), riskometer, benchmark, and how to download statements — using **only official public pages**.

Every answer must include **one source link**. The assistant gives **no investment advice**.

The project is a demo with an architecture where **each stage of RAG is explicitly visible** — Loading, Chunking, Embedding, and Retrieval. Each stage is implemented as its own phase.

---

## 2. Problem & Motivation

Retail users comparing mutual fund schemes repeatedly look up the same factual details, and support/content teams answer the same repetitive MF questions every day. There is no quick, trustworthy, source-backed way to get a one-line factual answer without wading through multiple pages or risking biased third-party content.

---

## 3. Goals

| # | Goal |
|---|------|
| G1 | Answer factual mutual fund queries accurately from a fixed, official corpus. |
| G2 | Always provide exactly one clear citation link per answer. |
| G3 | Politely refuse opinionated / portfolio / advice-seeking questions. |
| G4 | Deliver a polished, professional chat UI that Groww could plausibly use. |
| G5 | Make every RAG stage (Loading → Chunking → Embedding → Retrieval) explicit and inspectable. |

### Non-Goals

- No investment advice, recommendations, or buy/sell guidance.
- No return computation or scheme comparison.
- No general-purpose chatbot behavior beyond the defined corpus.
- No user accounts, PII handling, or personal portfolio features.
- No scraping of internal or linked pages beyond the listed URLs.

---

## 4. Target Users

- **Retail investors** comparing HDFC mutual fund schemes and needing quick factual answers.
- **Support / content teams** answering repetitive mutual fund questions with a citable answer.

---

## 5. Scope & Corpus

### 5.1 Corpus Definition

Scope the corpus to **one AMC (HDFC Mutual Fund)** and **3–5 schemes** under it (e.g., one large-cap, one flexi-cap, one ELSS).

| # | Page | URL |
|---|------|-----|
| 1 | AMC overview — HDFC Mutual Fund | https://groww.in/mutual-funds/amc/hdfc-mutual-funds |
| 2 | Large Cap — HDFC Large Cap Fund Direct Growth | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth |
| 3 | Flexi Cap — HDFC Flexi Cap Direct Plan Growth | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth |
| 4 | ELSS — HDFC ELSS Tax Saver Fund Direct Plan Growth | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth |
| 5 | Mid Cap — HDFC Mid Cap Fund Direct Growth | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth |

> **Constraint:** Do **not** scrape internal links or any pages other than the five URLs listed above. These five pages are the entire allowed corpus.

### 5.2 In-Scope Facts

- Expense ratio
- Exit load
- Minimum SIP / minimum investment
- Lock-in (ELSS)
- Riskometer
- Benchmark
- How to download capital-gains statements
- Other scheme facts explicitly present on the listed pages

---

## 6. Functional Requirements

### 6.1 Question Answering

- **FR-1:** The assistant answers **factual queries only** (e.g., "Expense ratio of X?", "ELSS lock-in?", "Minimum SIP?", "Exit load?", "Riskometer/benchmark?", "How to download capital-gains statement?").
- **FR-2:** Every answer displays **one clear citation link** pointing to the official source page.
- **FR-3:** Answers are **≤ 3 sentences**.
- **FR-4:** Answers include a "**Last updated from sources:**" line.
- **FR-5:** If the requested fact is not present in the corpus, the assistant says so and links to the relevant official page instead of guessing.

### 6.2 Refusal Behavior

- **FR-6:** The assistant **refuses opinionated / portfolio / advice questions** (e.g., "Should I buy/sell?", "Which fund is best for me?") with a polite, facts-only message and a relevant educational link.

### 6.3 UI / UX

- **FR-7:** Beautiful, professional UI suitable for a product like Groww.
- **FR-8:** Layout similar to Claude / ChatGPT: **answer area on top, question input box pinned at the bottom**.
- **FR-9:** Welcome line, **3 example questions** (clickable/insertable), and a persistent note: **"Facts-only. No investment advice."**
- **FR-10:** Disclaimer snippet visible in the UI (facts-only, no advice).
- **FR-11:** Citation link must be clearly visible and clickable in every answer.

### 6.4 Transparency

- **FR-12:** RAG stages — Loading, Chunking, Embedding, Retrieval — must be **explicitly identifiable in the code/architecture**, not hidden inside a single opaque pipeline.

---

## 7. Constraints

| # | Constraint |
|---|-----------|
| C1 | **Public sources only.** No screenshots of app back-end; no third-party blogs as sources. |
| C2 | **No PII.** Do not accept or store PAN, Aadhaar, account numbers, OTPs, emails, or phone numbers. |
| C3 | **No performance claims.** Do not compute or compare returns; link to the official factsheet if asked. |
| C4 | **Clarity & transparency.** Answers ≤ 3 sentences; include "Last updated from sources:". |
| C5 | **Corpus lock.** Only the five listed URLs; no scraping of internal/other pages. |

---

## 8. Technical Architecture

### 8.1 Mandated Stack

| Stage / Component | Choice |
|-------------------|--------|
| Embedding model | `all-MiniLM-L6-v2` |
| Vector database | **ChromaDB** |
| LLM | Groq API — model **`qwen/qwen3.8-27b`** (keys: https://console.groq.com/keys) |
| Chunking strategy | **Metadata-enriched, section-aware chunking with sentence-boundary fallback** (see §8.4) |

### 8.2 RAG Pipeline (Explicit Stages)

1. **Loading** — Fetch and extract text from the five allowed Groww pages only.
2. **Chunking** — Split extracted content into retrievable chunks using the section-aware strategy defined in §8.4 (preserves scheme context and fact boundaries).
3. **Embedding** — Embed chunks with `all-MiniLM-L6-v2` and store in ChromaDB with source URL metadata.
4. **Retrieval** — Retrieve top-k relevant chunks for the user query, filtered/attributed by source page.
5. **Generation** — LLM (`qwen/qwen3.8-27b` via Groq) composes a ≤ 3-sentence factual answer, with one citation link and a "Last updated from sources:" line.
6. **Guardrails** — Advice/opinion detection and refusal path; PII rejection; performance-claim refusal.

> Each stage is implemented as a distinct phase so it can be demonstrated independently.

### 8.3 Data Model (ChromaDB metadata fields)

| Field | Purpose |
|-------|---------|
| `source_url` | Citation link for the answer |
| `scheme_name` | Scheme the chunk belongs to |
| `page_type` | AMC overview / scheme page |
| `section` | Section of the page (expense ratio, exit load, etc.) |
| `chunk_id` | Unique chunk identifier |
| `loaded_at` | Timestamp for "Last updated from sources" |
| `token_count` | Chunk size, for retrieval diagnostics |

### 8.4 Chunking Strategy (Selected)

**Choice: metadata-enriched, section-aware chunking with sentence-boundary fallback.**

Rationale: the corpus is a small set of structured scheme pages where facts live under clear headings (Expense Ratio, Exit Load, Minimum SIP, Lock-in, Riskometer, Benchmark, Statement Download). Fixed-size chunking would cut tables and split labels from values; whole-page embedding would dilute retrieval. Splitting on page structure keeps each fact self-contained and makes the source section explicit.

**Rules:**

1. **Parse by structure first.** Use the page's heading hierarchy (H1–H4) to divide each page into sections. Each leaf section is a candidate chunk.
2. **Prepend a context header to every chunk.** Format:
   `"Scheme: <scheme_name> | Page: <page_type> | Section: <heading> | Source: <source_url>"`.
   This guarantees the scheme name and citation travel with the text even when the chunk body omits them.
3. **Target size ~200–350 tokens.** 
   - Section **< 50 tokens**: merge into the neighboring section under the same parent heading (avoids orphan fragments like a bare label).
   - Section **> 400 tokens**: split at **sentence boundaries** into ~300-token chunks with ~50-token overlap. Overlap is allowed **only within the same section**.
4. **Tables are atomic.** Expense-ratio / exit-load slab tables are serialized row-wise as `"<key>: <value>"` lines and stored as a single chunk. A table row is never split across chunks.
5. **Hard boundaries.** A chunk never spans two schemes or two pages. `scheme_name` and `source_url` are immutable within a chunk.
6. **Metadata attached at write time** — `source_url`, `scheme_name`, `page_type`, `section`, `chunk_id`, `token_count`, `loaded_at` (see §8.3).

**Worked example (HDFC ELSS page):**

```
Scheme: HDFC ELSS Tax Saver Fund Direct Plan Growth | Page: scheme | Section: Lock-in | Source: https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth
Lock-in period: 3 years from the date of investment.
```

This chunk alone answers "ELSS lock-in?" with a directly attributable citation.

**Why not alternatives:**

| Alternative | Why rejected |
|-------------|--------------|
| Fixed-size (e.g., 512 tokens) | Splits fact labels from values and breaks tables. |
| Whole-page embedding | Too coarse; a 5,000-token page dilutes similarity and blurs which section matched. |
| Semantic (embedding-similarity) chunking | Adds cost/complexity without benefit on short, well-structured pages. |

---

## 9. Non-Functional Requirements

- **NFR-1:** Response time should feel chat-like (target: retrieval + generation within a few seconds).
- **NFR-2:** No PII persists in logs, memory, or storage.
- **NFR-3:** Citations must resolve to the exact source URL from the approved corpus.
- **NFR-4:** UI must be responsive and visually polished (desktop-first, mobile-usable).
- **NFR-5:** The assistant must never invent facts absent from the corpus.

---

## 10. Acceptance Criteria

- [x] Corpus is limited to the five listed HDFC pages; no other pages scraped.
- [x] Assistant correctly answers factual queries on expense ratio, exit load, minimum SIP, ELSS lock-in, riskometer, benchmark, fund manager, AUM, NAV, rating and launch date. Statement download is **not present in the five approved pages**, so that intent returns a cited `no_answer` instead of an invented link (documented limitation).
- [x] Every answer contains exactly one citation link to an approved source.
- [x] Every answer is ≤ 3 sentences and includes "Last updated from sources:".
- [x] Advice/opinion questions are politely refused with an educational link.
- [x] Performance/return comparison requests are refused and redirected to the official factsheet.
- [x] PII input is rejected and never stored.
- [x] UI shows welcome line, 3 example questions, and the "Facts-only. No investment advice." note.
- [x] Input box is pinned to the bottom; answers render above it.
- [x] Loading, Chunking, Embedding, and Retrieval stages are each identifiable in the implementation.
- [x] Chunks follow the section-aware strategy in §8.4: no chunk spans two schemes/pages, tables stay intact, and every chunk carries its context header + source metadata.
- [x] Embeddings use `all-MiniLM-L6-v2`; vectors stored in ChromaDB; generation via Groq `qwen/qwen3.8-27b` when a key is configured, with a deterministic extractive fallback for offline demos.

---

## 11. Implementation Phases

| Phase | Deliverable |
|-------|-------------|
| **Phase 1 — Loading** | Fetcher/extractor for the five approved URLs; raw text + source metadata saved. |
| **Phase 2 — Chunking** | Documented chunking strategy; chunk output with scheme/section metadata. |
| **Phase 3 — Embedding** | `all-MiniLM-L6-v2` embeddings persisted to ChromaDB. |
| **Phase 4 — Retrieval** | Top-k retrieval with source attribution; retrieval test harness. |
| **Phase 5 — Generation & Guardrails** | Groq LLM answer synthesis, citation formatting, refusal logic, PII filter. |
| **Phase 6 — UI** | Chat-style interface, example questions, disclaimer, citation rendering. |

---

## 12. Out of Scope

- Real-time NAV or market data.
- Return calculations, comparisons, or performance charts.
- Third-party sources, blogs, or social content.
- User authentication, saved chats, or portfolio integration.
- Non-HDFC AMCs or schemes outside the five listed pages.

---

## 13. Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| Page structure changes break extraction | Store raw snapshots; validate extraction against expected fields. |
| LLM hallucinates facts | Strict corpus-only prompting; refuse when retrieval confidence is low. |
| Advice questions slip through | Explicit classifier/keyword guardrail + refusal templates. |
| Citation mismatch | Attach `source_url` at chunk level; render directly from metadata. |
| Corpus drift (stale facts) | Surface "Last updated from sources:" from load timestamp. |

---

## 14. Open Questions

1. Should example questions be static or dynamically drawn from the corpus?
2. What is the exact refusal template copy and which educational link is used?
3. Where is "Last updated from sources" timestamp sourced from — scrape time or page metadata?
4. Which Groq API key and environment configuration will be used for the demo?
