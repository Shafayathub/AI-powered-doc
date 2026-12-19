# Document Intelligence System

Upload invoices, receipts, scanned PDFs, images and spreadsheets; extract invoice data with OCR + an LLM; validate it; search it through an API and a web UI.

> Status: **Milestone 1 — monorepo foundation.** See [`.claude/prds/document-intelligence-system.prd.md`](.claude/prds/document-intelligence-system.prd.md) for requirements and milestones.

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
