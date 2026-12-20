# Architecture

The system is a Turborepo monorepo with three applications and two shared packages:

| Part                 | Technology                                   | Responsibility                                                                                |
| -------------------- | -------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `apps/web`           | Next.js 16                                   | Upload, progress, review and search UI. Calls the API from the server only.                   |
| `apps/api`           | Express 5, TypeScript, Prisma 7              | REST API (`/api/v1`): uploads, status, results, corrections, approvals, reprocessing, search. |
| `apps/worker`        | Python 3.12, BullMQ (Python client), psycopg | Background processing: text extraction, OCR, invoice extraction, validation, search indexing. |
| `packages/db`        | Prisma schema and migrations                 | PostgreSQL 17 schema with the `vector` (pgvector) and `pg_trgm` extensions.                   |
| `packages/shared`    | Zod schemas and constants                    | Queue name, job names and payload, statuses, error codes, field and issue contracts.          |
| `docker-compose.yml` | `pgvector/pgvector:pg17`, `redis:7-alpine`   | Local PostgreSQL and Redis (Redis with AOF persistence and `noeviction`).                     |

## Component diagram

```mermaid
flowchart LR
    user([Accounts-payable clerk<br/>browser])

    subgraph web["apps/web - Next.js 16"]
        ui["Pages: / , /documents/[id] , /search<br/>server-side calls to the API<br/>(API key never sent to the browser)"]
    end

    subgraph api["apps/api - Express 5 + TypeScript + Prisma 7"]
        mw["helmet, CORS, 1 MB JSON limit,<br/>x-api-key check (constant time)"]
        routes["/api/v1/documents, /invoices, /search<br/>/health (no key)"]
        detect["Upload checks: size and count limits,<br/>content-based type detection (file-type)"]
        searchsvc["Search service: keyword (tsvector),<br/>semantic (pgvector), hybrid (RRF)"]
    end

    redis[("Redis 7<br/>BullMQ queue 'documents'<br/>jobs: process-document, validate-document")]

    subgraph worker["apps/worker - Python 3.12"]
        consumer["BullMQ Worker<br/>(WORKER_CONCURRENCY, default 2)"]
        extract["Text extraction: content-based detection,<br/>PDF text layer, RapidOCR (ONNX) for scans/images,<br/>XLSX/XLS/CSV parsing"]
        invoice["Invoice extraction: table mapping for ledgers,<br/>LLM (Gemini free tier, OpenRouter fallback),<br/>label rules fallback, grounding against source text"]
        validate["Validation: fields, arithmetic, dates, duplicates"]
        index["Search indexing: ~80-word passages + invoice summaries,<br/>local multilingual embeddings (fastembed)"]
        embed["POST /embed on 127.0.0.1:4200<br/>(query embeddings, API key protected)"]
        bg["Background tasks: stall sweeper (5 min),<br/>search backfill (10 min)"]
    end

    pg[("PostgreSQL 17 + pgvector + pg_trgm<br/>documents, pages, events, invoices,<br/>corrections, llm_responses, document_chunks")]
    files[("Local file storage<br/>STORAGE_DIR (./storage)")]
    llm{{"Gemini API (OpenAI-compatible endpoint)<br/>OpenRouter API (fallback)"}}

    user --> ui
    ui -- "HTTPS + x-api-key (server side)" --> mw --> routes
    routes --> detect
    detect -- "store file" --> files
    routes -- "Prisma" --> pg
    routes -- "enqueue job" --> redis
    routes --> searchsvc
    searchsvc -- "SQL" --> pg
    searchsvc -- "embed query" --> embed
    redis --> consumer
    consumer --> extract --> invoice --> validate --> index
    extract -- "read file" --> files
    invoice -- "chat completions" --> llm
    extract & invoice & validate & index -- "psycopg" --> pg
    bg --> pg
```

## Processing sequence: upload to COMPLETED / NEEDS_REVIEW

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant W as Web (Next.js)
    participant A as API (Express)
    participant S as File storage
    participant DB as PostgreSQL
    participant Q as Redis / BullMQ
    participant K as Worker (Python)
    participant L as LLM provider

    U->>W: Drop several files
    W->>A: POST /api/v1/documents (multipart "files", x-api-key)
    A->>A: Size/count limits, detect type by content
    A->>S: Save file (storage key)
    A->>DB: INSERT documents (status QUEUED, sha256, kind)
    A->>Q: add "process-document" {documentId} (3 attempts, exponential backoff)
    A-->>W: 202 {accepted[], rejected[]}
    Q->>K: Deliver job
    K->>DB: Claim document (QUEUED to PROCESSING)
    Note over K,DB: stage text_extraction
    K->>DB: processing_events STARTED
    K->>S: Open file, detect type again by content
    loop Page by page (streamed)
        K->>K: Text layer, or render + RapidOCR, or sheet/CSV parse
        K->>DB: INSERT document_pages, update processed_pages
    end
    K->>DB: processing_events SUCCEEDED (pages and methods)
    Note over K,L: stage invoice_extraction
    K->>K: Spreadsheet ledgers: map columns (no model call)
    K->>DB: Look up llm_responses cache
    alt Cache miss and budget left
        K->>L: Up to 8 invoice segments per request (temperature 0, JSON)
        L-->>K: Structured JSON
        K->>DB: Cache response in llm_responses
    end
    K->>K: Label rules fill or replace values, then ground every value in source text
    K->>DB: INSERT invoices (fieldStatus, warnings)
    Note over K,DB: stage validation
    K->>DB: Read invoices + earlier duplicate keys
    K->>DB: Under document row lock: save issues, needsReview
    K->>DB: documents.status = COMPLETED or NEEDS_REVIEW
    Note over K,DB: stage search_indexing (best effort)
    K->>K: Chunk pages, build invoice summaries, embed locally
    K->>DB: Replace document_chunks (tsvector + vector(384))
    W->>A: Poll GET /documents (status, processedPages/pageCount)
    A->>DB: Read
    A-->>W: Status, progress, history
```

If a file cannot be read, the worker stores `FAILED` with an error code (`UNSUPPORTED_TYPE`, `CORRUPTED_FILE`, `ENCRYPTED_FILE`, `EMPTY_DOCUMENT`, `FILE_MISSING`, `FILE_TOO_LARGE`) and a FAILED event for the stage. Unexpected errors are retried by BullMQ; on the final attempt the document is marked `FAILED` with `INTERNAL_ERROR`.

## Correction sequence: PATCH -> validate-document -> re-index

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    participant W as Web (Next.js)
    participant A as API (Express)
    participant DB as PostgreSQL
    participant Q as Redis / BullMQ
    participant K as Worker (Python)

    R->>W: Edit a field (e.g. totalAmount) with a note
    W->>A: PATCH /api/v1/invoices/:id {values, lineItems?, note}
    A->>DB: BEGIN, then SELECT ... FROM documents FOR UPDATE
    A->>DB: Refuse (409) if QUEUED/PROCESSING
    A->>DB: Update changed fields (fieldStatus "corrected", source "manual"),<br/>needsReview stays true, approval cleared,<br/>one invoice_corrections row per changed field
    A->>DB: COMMIT transaction
    A->>Q: add "validate-document" {documentId}
    A-->>W: 202 {invoice, changed[], validationQueued}
    Q->>K: Deliver job
    K->>DB: processing_events validation STARTED ("after a correction")
    K->>DB: Read invoices, recompute duplicate keys and checks
    K->>DB: Under row lock, only if nothing changed since the read:<br/>save issues, needsReview, document status
    K->>DB: processing_events validation SUCCEEDED (or "skipped")
    Note over K,DB: stage search_indexing, invoice summaries only
    K->>DB: Re-embed and replace INVOICE chunks (page text unchanged)
    W->>A: GET /documents/:id, /documents/:id/invoices
    A-->>W: New issues, needsReview, correction history
```

If the queue is unavailable after a correction, the correction is still saved and the API answers with `validationQueued: false`; `POST /documents/:id/revalidate` queues the check again.

## Design decisions

| Decision                                                  | Reason                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **TypeScript API + Python worker**                        | The owner chose an Express/TypeScript API. The heavy work (PDF parsing, OCR with ONNX models, spreadsheet parsing, embeddings) has its best libraries in Python. Splitting them keeps the API responsive: uploads return `202` at once and slow work runs in the background.                                                                                                                                                                                                                                                                     |
| **BullMQ across languages**                               | BullMQ has an official Python client, so the API enqueues with the Node library and the worker consumes the same Redis queue. Retries with exponential backoff, concurrency and job lock renewal come built in. The queue name, job names and payload are defined once in `packages/shared/src/queues.ts` and mirrored in the worker (worker contract tests check the shared enums).                                                                                                                                                             |
| **PostgreSQL + pgvector instead of a separate vector DB** | Documents, invoices, full-text vectors and embeddings live in one database, so search filters (supplier, date, total, status) and vector similarity run in one SQL query, and index writes share transactions and row locks with reviewer actions. One fewer service to run and keep in sync.                                                                                                                                                                                                                                                    |
| **Exact vector search (no ANN index)**                    | pgvector compares exact cosine distances. At this scale (thousands of passages) a full scan is fast, and filters never hide matches the way they can with an approximate index. The README notes that millions of passages would need an HNSW index added in a hand-written migration.                                                                                                                                                                                                                                                           |
| **Grounding: never invent values**                        | A wrong value is worse than a missing one in accounts payable. Every value from the model or the label rules is checked against the source text before it is stored; values that cannot be found are discarded and kept as `rejected`, and readings that could go two ways (e.g. `03/04/2024`, a bare `$`) are stored as `ambiguous` for a person to decide.                                                                                                                                                                                     |
| **Free-tier LLM pacing and caching**                      | The owner ruled out paid credits. Requests are paced per provider (`LLM_REQUESTS_PER_MINUTE`, default 10), capped per UTC day (`GEMINI_DAILY_LIMIT` 500, `OPENROUTER_DAILY_LIMIT` 45 by default) and per document (`LLM_MAX_CALLS_PER_DOCUMENT`, default 50). Up to 8 invoice segments go in one request. Answers are cached in `llm_responses` under a key that includes the prompt version, so reprocessing costs no quota. Spreadsheet ledgers are mapped by column with no model call, and label rules take over when no model is available. |
| **Optimistic concurrency with row locks**                 | Corrections, approvals and reprocess requests each run in one transaction that locks the document row (`SELECT ... FOR UPDATE`). The worker saves validation results and swaps search passages under the same lock, and only if nothing it read has changed; otherwise the newer action wins (the indexer retries up to 3 times). A processing job only claims a document that is queued, so a stray job cannot wipe a reviewed document.                                                                                                        |
| **Monorepo with Turborepo**                               | The owner's choice. Web, API, worker and the shared contracts change together; Turborepo runs `build`, `lint`, `typecheck` and `test` across TypeScript and Python packages with one command and caches results. Prisma client generation is a task dependency of build, typecheck and test.                                                                                                                                                                                                                                                     |

## Scalability and reliability

- **Horizontal workers:** the worker is stateless apart from the shared file storage and database; more worker processes can consume the same `documents` queue. Within one process, `WORKER_CONCURRENCY` (default 2) sets how many jobs run at once, and the connection pool is sized to match.
- **Long documents:** files are processed page by page. Each page is saved as it is read and `processed_pages` is updated, so progress is visible and memory stays flat. Parsing and OCR run in a thread so the event loop keeps renewing the BullMQ job lock. The README measures digital PDF pages at about 10 ms each (1,000 pages in about 10 s) and OCR at about 0.5 s per page.
- **Retries:** jobs get 3 attempts with exponential backoff (5 s base). Known failures (corrupted, encrypted, empty files) fail immediately with a code instead of retrying. LLM calls retry on rate limits and server errors; a provider whose quota is spent waits until UTC midnight, and one whose key is rejected is switched off.
- **Stall sweeper:** every 5 minutes the worker marks documents whose progress has not moved for 15 minutes (for example after a crash) as `FAILED`, so they can be reprocessed.
- **Idempotent reprocessing:** `POST /documents/:id/reprocess` extracts again from the stored file and replaces its invoices, corrections and approvals; old search passages are removed when it starts and new ones indexed when it finishes. It is refused while queued or processing, and refused when corrections or approvals exist unless `discardReviewWork: true` is sent. If queueing fails the document returns to its previous state.
- **Best-effort history and indexing:** failing to record an event or to index never changes a document's outcome. A backfill every 10 minutes indexes finished documents that have no passages or lack embeddings.
- **Health:** `GET /health` checks the database and Redis with a 2 s timeout and answers `503` when degraded.

## Security

- **API key:** every `/api/v1` route requires the `x-api-key` header, compared in constant time. The web app calls the API from the server, so the key never reaches the browser.
- **HTTP hardening:** `helmet` security headers, CORS restricted to `CORS_ORIGIN`, `x-powered-by` disabled, 1 MB JSON body limit, no stack traces in error responses.
- **Upload limits:** `MAX_UPLOAD_MB` (default 200) per file and `MAX_FILES_PER_UPLOAD` (default 20) per request, enforced by multer.
- **Content-based type detection:** file types are detected from file signatures (`file-type`, plus a text sniff for CSV), not from the name, at upload and again in the worker.
- **Decompression and size limits:** Excel files that would expand past 500 MB or have more than 200 sheets are refused (zip-bomb protection); images over 50 megapixels are refused; PDF pages are rendered at no more than 4,000 px per side for OCR.
- **Prompt injection:** document text is wrapped in `<document>` blocks and treated as untrusted data; the system prompt tells the model to ignore instructions inside documents. Grounding is the real guard: any value not present in the source text is discarded, whatever the model was persuaded to return.
- **Embedding endpoint:** listens on `127.0.0.1` only and requires the same API key; it is disabled if `API_KEY` is not set.
- **Secrets:** API keys and database URLs live in `.env`, which is git-ignored; `.env.example` documents the variables without values.
