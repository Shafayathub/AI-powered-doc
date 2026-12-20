# Document Intelligence System

Upload invoices, receipts, scanned PDFs, images and spreadsheets; extract invoice data with OCR + an LLM; validate it; search it through an API and a web UI.

> Status: **complete.** All seven tasks of the assignment are implemented: document processing, AI extraction, validation, REST API with background jobs, database with keyword and semantic search, web UI, and tests with a measured evaluation. Requirements and milestones: [`.claude/prds/document-intelligence-system.prd.md`](.claude/prds/document-intelligence-system.prd.md).

| Document                                                   | What it covers                                                           |
| ---------------------------------------------------------- | ------------------------------------------------------------------------ |
| [`docs/architecture.md`](docs/architecture.md)             | Component and sequence diagrams, design decisions, scalability, security |
| [`docs/database.md`](docs/database.md)                     | ER diagram and what each table stores                                    |
| [`docs/evaluation.md`](docs/evaluation.md)                 | Labeled evaluation: accuracy, success/failure rate, timing               |
| [`docs/test-results.md`](docs/test-results.md)             | Automated test results                                                   |
| [`docs/ai-disclosure.md`](docs/ai-disclosure.md)           | AI tools, prompts and how output was verified                            |
| [`docs/walkthrough-script.md`](docs/walkthrough-script.md) | Script for the recorded walkthrough                                      |
| [`docs/video-script-short.md`](docs/video-script-short.md) | Short (3½ minute) presentation script for the video                      |

## Results at a glance

Measured on a labeled set of 19 files / 23 invoices covering every format (see [`docs/evaluation.md`](docs/evaluation.md)):

| Metric                                                                  | Result                                                                        |
| ----------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| Field-level extraction accuracy                                         | **99.5%** (219/220 fields)                                                    |
| Document success rate (valid files)                                     | **100%** (18/18); the corrupted file failed with `CORRUPTED_FILE` as intended |
| Invented values                                                         | **0**                                                                         |
| Seeded errors caught by validation (math error, duplicate, non-invoice) | 3/3                                                                           |
| Search checks (keyword, cross-language semantic, filters)               | 3/3                                                                           |
| Worker processing time per document, median / max                       | 10.3 s / 26.7 s                                                               |

## Repository layout

```
apps/
  web/      Next.js 16 UI (server-side calls to the API; the API key never reaches the browser)
  api/      Express 5 REST API (TypeScript) — uploads, status, results, search, corrections
  worker/   Python 3.12 background worker — parsing, OCR, AI extraction, validation
packages/
  db/                 Prisma 7 schema, migrations and client (PostgreSQL + pgvector)
  shared/             Zod schemas and constants shared by web and api (queue names, job payloads)
  typescript-config/  Shared tsconfig presets
docker-compose.yml    PostgreSQL 17 (pgvector) and Redis 7
```

The API enqueues jobs on a BullMQ queue in Redis; the Python worker consumes them with the official Python BullMQ client. The queue name and job payload are defined in `packages/shared/src/queues.ts` and mirrored in `apps/worker/src/worker/`.

## Prerequisites

- Node.js 24+ and pnpm 12 (`corepack enable`)
- Docker Desktop (runs Postgres and Redis)
- [uv](https://docs.astral.sh/uv/) on your `PATH` (it installs Python 3.12 for the worker automatically).
  If you installed it with `pip install --user uv`, add that Python's user `Scripts` folder to `PATH`.

## Setup

```bash
pnpm install
cp .env.example .env          # then set API_KEY (command to generate one is in the file)
pnpm infra:up                 # start Postgres + Redis and wait until healthy
pnpm db:migrate               # create the database schema
(cd apps/worker && uv sync)   # install the worker's Python environment
pnpm dev                      # web :3000, api :4000, worker
```

Open http://localhost:3000. The badge in the header shows whether the API, database and Redis are up.

If port 3000 or 4000 is taken, run the web app with `API_URL=http://localhost:<api port>` and pick other ports with `next dev --port` and `API_PORT`.

On its first start the worker downloads the search embedding model (about 220 MB) into `storage/models`. Search by keyword works meanwhile; semantic search starts once the model has loaded.

## Using the web app

| Page                             | What you can do                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Documents** (`/`)              | Drag and drop many files at once (PDF, JPG, PNG, TIFF, XLSX, XLS, CSV). Watch each one move through queued → processing (pages done / total) → completed, needs review or failed; the list refreshes itself while work is in progress. Filter by status; see totals at a glance.                                                                                                                                                                                                                                                                                                |
| **Document** (`/documents/<id>`) | One card per extracted invoice: every field with how it was obtained (extracted, missing, ambiguous, not found in the document, corrected), line items, and validation errors and warnings. **Correct** any value or line item (re-validated automatically, with a correction history), **Approve** an invoice or the document as it is, **Re-validate**, or **Reprocess** a failed or wrong document (it asks before discarding review work). Tabs show the extracted text per page (text layer, OCR with confidence, or spreadsheet) and the processing history with timings. |
| **Search** (`/search`)           | Hybrid, keyword or semantic search with highlighted snippets, plus filters for supplier, customer, invoice number, currency, date range, total range and "needs review". Semantic search matches meaning across languages, e.g. "office supplies" finds German _Büromaterial_ invoices.                                                                                                                                                                                                                                                                                         |

The browser talks only to the web app. Its route `/api/v1/*` forwards documents, invoices and search requests to the API and adds the API key on the server.

## Using the API

All `/api/v1` routes need the `x-api-key` header (the `API_KEY` from `.env`).

```bash
# Upload one or more files (field name: files). Returns 202 with accepted and rejected files.
curl -X POST http://localhost:4000/api/v1/documents -H "x-api-key: $API_KEY" \
  -F files=@invoice.pdf -F files=@receipt.jpg -F files=@ledger.xlsx

# Processing status, progress (processedPages / pageCount), error reason and history
curl http://localhost:4000/api/v1/documents/<id> -H "x-api-key: $API_KEY"

# Extracted text and tables, page by page (limit 1-100)
curl "http://localhost:4000/api/v1/documents/<id>/pages?offset=0&limit=20" -H "x-api-key: $API_KEY"

# Invoices found in the document (limit 1-100). Amounts are exact decimal strings,
# dates are YYYY-MM-DD, fieldStatus says how each value was obtained, and issues /
# needsReview carry the validation result.
curl "http://localhost:4000/api/v1/documents/<id>/invoices?offset=0&limit=20" -H "x-api-key: $API_KEY"

# All documents, newest first; filter by status (QUEUED, PROCESSING, COMPLETED, NEEDS_REVIEW, FAILED)
curl "http://localhost:4000/api/v1/documents?status=NEEDS_REVIEW&limit=50" -H "x-api-key: $API_KEY"

# One invoice with its correction history
curl http://localhost:4000/api/v1/invoices/<invoiceId> -H "x-api-key: $API_KEY"

# Correct values (null clears a field) and/or replace the line items; validation re-runs
curl -X PATCH http://localhost:4000/api/v1/invoices/<invoiceId> -H "x-api-key: $API_KEY" \
  -H "content-type: application/json" \
  -d '{"values": {"totalAmount": "1200.00", "dueDate": "2024-06-13"}, "note": "Checked the PDF"}'

# Accept an invoice, or a document's document-level issues, as they are
curl -X POST http://localhost:4000/api/v1/invoices/<invoiceId>/approve -H "x-api-key: $API_KEY" \
  -H "content-type: application/json" -d '{"note": "Known duplicate, paid once"}'
curl -X POST http://localhost:4000/api/v1/documents/<id>/approve -H "x-api-key: $API_KEY"

# Process a document again (e.g. after a failure). Refused while it is queued or processing,
# and when it has corrections or approvals unless you send {"discardReviewWork": true}.
curl -X POST http://localhost:4000/api/v1/documents/<id>/reprocess -H "x-api-key: $API_KEY"

# Validate again without re-extracting (e.g. if queueing failed after a correction)
curl -X POST http://localhost:4000/api/v1/documents/<id>/revalidate -H "x-api-key: $API_KEY"

# Search: hybrid (default), keyword or semantic, optionally narrowed by filters
curl -G http://localhost:4000/api/v1/search -H "x-api-key: $API_KEY" \
  --data-urlencode "q=office supplies" --data-urlencode "currency=EUR" --data-urlencode "dateFrom=2024-01-01"

# Filters alone list matching invoices, newest invoice date first
curl -G http://localhost:4000/api/v1/search -H "x-api-key: $API_KEY" \
  --data-urlencode "supplier=müller" --data-urlencode "minTotal=100" --data-urlencode "needsReview=true"
```

## How documents are processed

| Format         | How text is extracted                                                                                                                        |
| -------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| PDF (digital)  | Text layer, page by page (about 10 ms per page; 1,000 pages in about 10 s)                                                                   |
| PDF (scanned)  | Pages without a usable text layer are rendered at `OCR_DPI` and OCR'd (about 0.5 s per page)                                                 |
| JPG, PNG, TIFF | OCR of every frame, including multi-page TIFFs. Low-confidence results are retried on a cleaned-up copy (upscale, denoise, contrast, deskew) |
| XLSX, XLS      | Every sheet becomes a page with a table (`tableData.rows`) and a text rendering. Sheets over 5,000 rows are truncated and flagged            |
| CSV            | Delimiter detection (comma, semicolon, tab, pipe), UTF-8 then Windows-1252 then detected encoding, ragged rows tolerated                     |

OCR uses [RapidOCR](https://github.com/RapidAI/RapidOCR) (PP-OCR models on ONNX Runtime). The models ship inside the Python package, so OCR works offline with no system install.

Safety limits: PDF pages are rendered at no more than 4,000 px per side for OCR. Images over 50 megapixels are refused. Excel files that would expand past 500 MB, or have more than 200 sheets, are refused (zip-bomb protection). Documents whose processing stops for 15 minutes (for example after a worker crash) are marked `FAILED` by a sweeper. A file that cannot be queued is rolled back and reported in `rejected`.

Files are checked by content, not by name, both when uploaded and again by the worker. Documents that cannot be processed end in `FAILED` with one of these codes: `UNSUPPORTED_TYPE`, `CORRUPTED_FILE`, `ENCRYPTED_FILE`, `EMPTY_DOCUMENT`, `FILE_MISSING`, `FILE_TOO_LARGE`, or `INTERNAL_ERROR` (unexpected errors, retried 3 times first).

## How invoices are extracted

After the text is read, the worker turns it into invoice records (`invoices` table). A document can hold many invoices, such as a batch PDF or a ledger.

1. **Spreadsheets and CSVs that list invoices** are mapped column by column. Headers such as `Invoice #`, `Vendor`, `Betrag` and `Total (USD)` are recognised, so a 5,000-row ledger needs no model calls. Rows sharing an invoice number become line items. A separate line-items sheet is attached to the invoices it references.
2. **Everything else** is split into one segment per invoice: a page showing a new invoice number starts a new invoice, and continuation pages join the current one. Segments go to a language model, up to 8 per call.
3. **Every value is checked against the source text** before it is stored. A value that cannot be found there is discarded and recorded as `rejected`. The checks are strict:
   - **Identifiers** (invoice number, PO number, tax ID) must match exactly.
   - **Names and addresses** may wrap across lines, but every number in them must be printed.
   - **Amounts** must be printed outside a date, keep their sign, and match the likely reading of the number (`1,200` confirms 1200, not 1.2). A total the model computed rather than read is rejected.
   - **Line items** need their description and numbers on the same line.
   - **Some values stay `ambiguous`** for a person to decide, whoever proposed them: dates such as `03/04/2024`, and a bare `$` or `¥` with no currency code.
4. **Label rules** (`Invoice No:`, `Total:` and similar) replace values the model got wrong. When the model returned nothing for a field, they fill it only for identifiers. They take over completely when no model is available, the provider fails, or a budget is spent. Rules values are checked the same way.

| `fieldStatus` | Meaning                                                                                         |
| ------------- | ----------------------------------------------------------------------------------------------- |
| `extracted`   | Found and confirmed in the source (`source`: `llm`, `rules` or `table`)                         |
| `missing`     | Not present in the document                                                                     |
| `rejected`    | A value was proposed but is not in the document, so it was discarded (`rejectedValue` shows it) |
| `ambiguous`   | Present but open to more than one reading (`candidates` lists them); a person must decide       |

## How invoices are validated

After extraction every invoice is checked, and each problem is stored as an issue with a sentence a reviewer can act on:

```json
{
  "code": "total_mismatch",
  "severity": "error",
  "field": "totalAmount",
  "message": "Subtotal 1,000.00 + tax 200.00 = 1,200.00, but the total is 1,250.00 (difference 50.00).",
  "details": { "expected": "1200.00", "actual": "1250.00", "difference": "50.00" }
}
```

An invoice with any `error` gets `needsReview: true`. A document with such an invoice, or with no invoice at all, finishes as `NEEDS_REVIEW` instead of `COMPLETED`. Warnings are shown but don't block. `GET /documents/:id` adds `reviewCount`, document-level `issues` and `extractionWarnings`.

| Check      | Errors (must review)                                                                                               | Warnings                                                                                                                                                   |
| ---------- | ------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Fields     | Invoice number, invoice date, supplier or total missing. A field left `ambiguous` (the issue lists the candidates) | Currency missing. A proposed value was discarded because it is not in the document                                                                         |
| Arithmetic | Subtotal + tax ≠ total (±0.02). Line items don't add up to the subtotal. Tax larger than the subtotal              | Line items vs total when there is no subtotal (shipping may be unlisted). Quantity × unit price ≠ line amount. Tax over 30%. Negative total (credit note?) |
| Dates      | Due date before the invoice date. Invoice date in the future                                                       | Invoice date before 2000                                                                                                                                   |
| Duplicates | Same supplier and invoice number seen in an earlier document, or twice in this one                                 | Same supplier, date and total in an earlier document, where one side has no invoice number. The same file was uploaded before                              |
| Extraction | No invoice found in the document                                                                                   | Read by label rules only (no model available). Text too long, so the middle was skipped. Sheet truncated                                                   |

**Duplicates** are matched on a normalised key: the supplier name without case, accents, punctuation or legal suffixes (`ACME Supplies Ltd.` = `Acme Supplies Limited`), plus the invoice number without case or punctuation (`INV-0042` = `inv 0042`, but not `INV-042`). The first occurrence counts as the original and only later ones are flagged; the issue names the document where it was first seen. Different invoice numbers are never treated as duplicates, even with identical amounts.

Known limits: documents are compared only with documents uploaded before them. If an earlier upload finishes extraction after a later one has already been validated, that duplicate is missed. Two adjacent pages with the same invoice number are read as one two-page invoice, not as a duplicate.

## How search works

`GET /api/v1/search` finds invoices, and passages of documents, by words and by meaning.

**Parameters**

| Parameter              | Meaning                                                                                                                              |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `q`                    | Search text, up to 300 characters. Supports `"exact phrases"`, `or`, and `-excluded` words                                           |
| `mode`                 | `hybrid` (default), `keyword` or `semantic`                                                                                          |
| `supplier`, `customer` | Case-insensitive "contains" match on the invoice's names                                                                             |
| `invoiceNumber`        | Case-insensitive "contains" match (`%` and `_` are literal characters)                                                               |
| `currency`             | 3-letter code                                                                                                                        |
| `dateFrom`, `dateTo`   | Invoice date range, `YYYY-MM-DD`, inclusive                                                                                          |
| `minTotal`, `maxTotal` | Total amount range, inclusive                                                                                                        |
| `needsReview`          | `true` or `false`                                                                                                                    |
| `status`, `documentId` | The document's status, or one document only                                                                                          |
| `offset`, `limit`      | Paging; `limit` 1-50 (default 20). With `q`, results are ranked from the best 200 passages per method, so `offset` must be below 200 |

Without `q`, the filters list matching invoices, newest invoice date first, with an exact `total`, and page through all of them.

With `q`, `total` counts the results among the ranked passages. `capped: true` means a method reached its 200-passage limit, so weaker matches exist beyond the ones shown; narrow the search with filters to reach them.

**Each result** is one invoice, or a document when the matching text isn't tied to one invoice (for example a page shared by several invoices). It contains:

- `invoice`: number, supplier, customer, dates, total, currency and `needsReview`.
- `match`: the passage that matched, with its `kind` (`PAGE` text or the `INVOICE` summary), `pageNumber`, a `snippet`, and `highlights`. Highlights are `[start, end)` ranges of the snippet that matched the keywords, in UTF-16 code units, as JavaScript's `String.slice` counts them.
- `matchedBy`: `keyword`, `semantic` or both.
- `score`: depends on the mode. Keyword gives the text rank, semantic the cosine similarity, and hybrid the fused score.

**How it is built**

- **Index:** after a document is processed, the worker splits each page into overlapping passages of about 80 words, and writes one summary per invoice (number, parties, dates, amounts, items). These are stored in `document_chunks` with a full-text vector and an embedding. Indexing never fails a document: if it breaks, the document stays usable and its history records the failure.
- **Keyword search:** PostgreSQL full text. English stemming makes "invoices" find "invoice", and an exact-word index keeps German, French and codes such as `INV-0042` exact.
- **Semantic search:** a local, free model ([`paraphrase-multilingual-MiniLM-L12-v2`](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2), 384 dimensions, 50+ languages) on ONNX Runtime, through `fastembed`. "office supplies" finds a German invoice for _Kopierpapier_ and _Toner_. Invoices are embedded by who sold what (`supplier: items`), because numbers and dates make every invoice look alike to the model. pgvector compares exact cosine distances with no approximate index, so filters never hide matches.
- **Hybrid search** combines the two rankings by reciprocal rank fusion. A result found both ways rises to the top, and its keyword passage is shown, because only that one can be highlighted.
- **Query embeddings:** the API is TypeScript and the model lives in the worker. The worker serves `POST /embed` on `127.0.0.1:4200`, protected by `API_KEY`, so queries and documents use the same model. If the worker is down, hybrid search falls back to keyword results with a `warnings` entry, and `mode=semantic` answers `503`.
- **Freshness:** a correction re-indexes that document's invoice summaries. Reprocessing removes the old passages as soon as it starts and indexes the new ones when it finishes. Every 10 minutes, and when the worker starts, a backfill indexes finished documents that have no passages or lack embeddings, such as ones processed before search existed. A document it can't index yet is skipped until the next round, so it never holds up the rest.
- **Locking:** passages are swapped in one transaction under the document-row lock that reviewer actions also take, and only if no invoice changed since they were read. Otherwise the indexer reads again, up to 3 times. Writing 5,000 passages (a 1,000-page PDF) holds the lock for about 1.2 s.

**Limits:** no single similarity score separates "related" from "unrelated" for this model. Measured on sample invoices, related pairs score about 0.4–0.55 and unrelated ones about 0.15, but the ranges overlap. Semantic search therefore treats similarity below 0.2 as noise and otherwise relies on ranking; hybrid mode is the most precise. Exact search scans every embedding, which is fast at this scale (thousands of passages). Millions would need an approximate index such as HNSW, created in a hand-written migration.

## Reviewing and correcting

1. **Correct** with `PATCH /invoices/:id`:
   - **Formats:** amounts are decimal strings (`"1200.50"`, at most 4 decimals), dates are `YYYY-MM-DD`, currency is a 3-letter code, and `null` clears a field. `lineItems` replaces the whole list.
   - **Only real changes count:** a field whose value really changes gets `fieldStatus` `corrected` (source `manual`), and one history row with the old value, new value and note. Sending `1200.50` for a stored `1200.5` changes nothing.
   - **Answers:** `202` when something changed, with `validationQueued`. `200` with `changed: []` when nothing did. `409` while the document is queued or processing. If `validationQueued` is `false` (the queue was down), `POST /documents/:id/revalidate` queues the check again.
2. **Validation re-runs in the background:** the worker's `validate-document` job runs only validation, not text or invoice extraction. Until it finishes, the invoice keeps `needsReview: true`, because an unchecked value is not trusted. Duplicate keys are recomputed from the corrected supplier and invoice number.
3. **Approve** what remains. `POST /invoices/:id/approve` accepts an invoice with its issues; they stay visible but no longer block. `POST /documents/:id/approve` does the same for document-level errors such as "no invoice found". A later correction withdraws the invoice's approval. When nothing is left to review, the document becomes `COMPLETED`.
4. **Reprocess** with `POST /documents/:id/reprocess`:
   - It extracts the document again from the stored file, which replaces its invoices, corrections and approvals.
   - It is refused while the document is queued or processing, and refused when corrections or approvals exist unless the request says `discardReviewWork: true`. What was discarded is written to the document's history (stage `reprocess_requested`).
   - If the queue is down, the document goes back to its previous state and the API answers `503`.

Corrections, approvals and reprocess requests each run in one database transaction that locks the document row, so they can't interleave with each other. The worker saves a validation result under the same lock, and only if nothing it read has changed since: no invoice edited or approved, and no change to the document's approval or status. Otherwise the result is dropped, and the newer check or the reviewer's action wins. A processing job only claims a document that is queued (or still processing, on a retry), so a stray job can never wipe a reviewed document.

**Models (free tiers):** Gemini `gemini-3.5-flash-lite` first, then OpenRouter `z-ai/glm-5.3:free` as a fallback (`LLM_PROVIDERS`). Requests are paced per provider (`LLM_REQUESTS_PER_MINUTE`) and capped per UTC day (`GEMINI_DAILY_LIMIT`, `OPENROUTER_DAILY_LIMIT`). They are retried on rate limits and server errors. A provider that refuses a request is paused, one whose daily quota is spent waits until UTC midnight, and one whose key is rejected is switched off. Answers are cached in `llm_responses`, so reprocessing a document costs no quota. Text inside documents is treated as data: the prompt tells the model to ignore instructions it contains, and grounding blocks invented values either way.

## Scripts

| Command                                                                                      | What it does                                                                    |
| -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `pnpm dev`                                                                                   | Run web, API and worker in watch mode                                           |
| `pnpm build`                                                                                 | Build every package                                                             |
| `pnpm test`                                                                                  | Run Vitest (TS) and pytest (worker) suites                                      |
| `pnpm lint`                                                                                  | ESLint (TS) and Ruff (worker)                                                   |
| `pnpm typecheck`                                                                             | `tsc --noEmit` (TS) and mypy (worker)                                           |
| `pnpm db:migrate`                                                                            | Create/apply a development migration                                            |
| `uv run python ../../eval/generate.py && uv run python ../../eval/run.py` (in `apps/worker`) | Rebuild the labeled dataset and re-run the evaluation against the running stack |
| `pnpm infra:up/down`                                                                         | Start/stop Postgres and Redis                                                   |

To rebuild the search index (for example after changing how passages are embedded), empty `document_chunks`. The worker's backfill re-indexes every finished document within 10 minutes, or straight away when the worker restarts.

## Security baseline

- `/api/v1/*` requires an `x-api-key` header (constant-time comparison).
- The worker's embedding endpoint listens on localhost only and requires the same key.
- The web app calls the API from the server only; the key is never sent to the browser.
- Helmet security headers, restricted CORS origin, 1 MB JSON body limit, no stack traces in error responses.
- Secrets live in `.env`, which is git-ignored.

## Known limitations

- **Invoices spanning pages** are joined when every page repeats the same invoice number or a continuation page has none. Pages that print _different_ numbers are treated as different invoices.
- **Degraded scans:** on a heavily degraded scan, line items can be missed while the header fields are read. The invoice is still checked against its totals, but a missing table alone does not flag it.
- **Free-tier LLM:** extraction depends on free Gemini and OpenRouter quotas. When both are unavailable the rule-based extractor takes over and the invoice is flagged for review.
- **Cross-verification** of a PDF against another PDF or a spreadsheet (mentioned in the brief's scenario) is not built.
- **Single tenant:** one API key, no user accounts.

## AI-assisted development

This project was built with AI assistance (Claude Code). [`docs/ai-disclosure.md`](docs/ai-disclosure.md) lists the tools, the prompts and how the output was verified.
