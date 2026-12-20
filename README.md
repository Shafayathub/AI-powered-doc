# Document Intelligence System

Upload invoices, receipts, scanned PDFs, images and spreadsheets; extract invoice data with OCR + an LLM; validate it; search it through an API and a web UI.

> Status: **Milestone 3 — structured invoice extraction.** See [`.claude/prds/document-intelligence-system.prd.md`](.claude/prds/document-intelligence-system.prd.md) for requirements and milestones.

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

Open http://localhost:3000 — the System status card shows the API, database and Redis.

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
# dates are YYYY-MM-DD, and fieldStatus says how each value was obtained.
curl "http://localhost:4000/api/v1/documents/<id>/invoices?offset=0&limit=20" -H "x-api-key: $API_KEY"
```

## How documents are processed

| Format         | How text is extracted                                                                                                                        |
| -------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| PDF (digital)  | Text layer, page by page (about 10 ms per page; 1,000 pages in about 10 s)                                                                   |
| PDF (scanned)  | Pages without a usable text layer are rendered at `OCR_DPI` and OCR'd (about 0.5 s per page)                                                 |
| JPG, PNG, TIFF | OCR of every frame, including multi-page TIFFs. Low-confidence results are retried on a cleaned-up copy (upscale, denoise, contrast, deskew) |
| XLSX, XLS      | Every sheet becomes a page with a table (`tableData.rows`) and a text rendering. Sheets over 5,000 rows are truncated and flagged            |
| CSV            | Delimiter detection (`,` `;` tab `                                                                                                           | `), UTF-8 then Windows-1252 then detected encoding, ragged rows tolerated |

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

**Models (free tiers):** Gemini `gemini-3.5-flash-lite` first, then OpenRouter `z-ai/glm-5.3:free` as a fallback (`LLM_PROVIDERS`). Requests are paced per provider (`LLM_REQUESTS_PER_MINUTE`) and capped per UTC day (`GEMINI_DAILY_LIMIT`, `OPENROUTER_DAILY_LIMIT`). They are retried on rate limits and server errors. A provider that refuses a request is paused, one whose daily quota is spent waits until UTC midnight, and one whose key is rejected is switched off. Answers are cached in `llm_responses`, so reprocessing a document costs no quota. Text inside documents is treated as data: the prompt tells the model to ignore instructions it contains, and grounding blocks invented values either way.

## Scripts

| Command              | What it does                               |
| -------------------- | ------------------------------------------ |
| `pnpm dev`           | Run web, API and worker in watch mode      |
| `pnpm build`         | Build every package                        |
| `pnpm test`          | Run Vitest (TS) and pytest (worker) suites |
| `pnpm lint`          | ESLint (TS) and Ruff (worker)              |
| `pnpm typecheck`     | `tsc --noEmit` (TS) and mypy (worker)      |
| `pnpm db:migrate`    | Create/apply a development migration       |
| `pnpm infra:up/down` | Start/stop Postgres and Redis              |

## Security baseline

- `/api/v1/*` requires an `x-api-key` header (constant-time comparison).
- The web app calls the API from the server only; the key is never sent to the browser.
- Helmet security headers, restricted CORS origin, 1 MB JSON body limit, no stack traces in error responses.
- Secrets live in `.env`, which is git-ignored.

## AI-assisted development

This project is built with AI assistance (Claude Code). Prompts and disclosures will be collected in `docs/ai-disclosure.md` as required by the assignment.
