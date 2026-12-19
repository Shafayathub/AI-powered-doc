# Document Intelligence System

Upload invoices, receipts, scanned PDFs, images and spreadsheets; extract invoice data with OCR + an LLM; validate it; search it through an API and a web UI.

> Status: **Milestone 2 — any file in, text out.** See [`.claude/prds/document-intelligence-system.prd.md`](.claude/prds/document-intelligence-system.prd.md) for requirements and milestones.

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
