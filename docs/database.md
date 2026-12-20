# Database

PostgreSQL 17 with two extensions: `vector` (pgvector, for embeddings) and `pg_trgm` (trigram indexes for "contains" filters). The schema is defined in [`packages/db/prisma/schema.prisma`](../packages/db/prisma/schema.prisma) and managed with Prisma 7. Table and column names are snake_case so the Python worker can query them directly with psycopg; IDs written by the worker use the database default `gen_random_uuid()`.

Migrations live in [`packages/db/prisma/migrations/`](../packages/db/prisma/migrations/):

| Migration                                  | Adds                                                                                   |
| ------------------------------------------ | -------------------------------------------------------------------------------------- |
| `20261219180016_init`                      | First `Document` table                                                                 |
| `20261219183840_document_pages_and_events` | snake_case `documents`, `document_pages`, `processing_events`                          |
| `20261220171746_invoices`                  | `invoices`, `llm_responses`                                                            |
| `20261220175131_validation`                | Validation issues, duplicate keys, `needs_review`                                      |
| `20261220183019_corrections`               | `invoice_corrections`, approval columns                                                |
| `20261220185213_search`                    | `vector` and `pg_trgm` extensions, `document_chunks`, trigram, date and amount indexes |

Apply them with `pnpm db:migrate` (development).

## Entity-relationship diagram

```mermaid
erDiagram
    documents ||--o{ document_pages : "has pages"
    documents ||--o{ processing_events : "has history"
    documents ||--o{ invoices : "contains"
    documents ||--o{ document_chunks : "indexed as"
    invoices ||--o{ invoice_corrections : "audit trail"
    invoices |o--o{ document_chunks : "summarised in"

    documents {
        uuid id PK
        text original_name
        text mime_type
        DocumentKind kind "PDF, IMAGE, SPREADSHEET, CSV"
        int size_bytes
        text sha256 "indexed, duplicate file check"
        text storage_key "path in STORAGE_DIR"
        DocumentStatus status "QUEUED, PROCESSING, COMPLETED, NEEDS_REVIEW, FAILED"
        int page_count
        int processed_pages "progress"
        text error_code
        text error_message
        timestamp processing_started_at
        timestamp processing_completed_at
        text_array extraction_warnings
        jsonb issues "document-level validation issues"
        timestamp approved_at
        text approval_note
        timestamp created_at
        timestamp updated_at
    }

    document_pages {
        uuid id PK
        uuid document_id FK
        int page_number "unique with document_id"
        text sheet_name
        PageMethod method "TEXT_LAYER, OCR, SPREADSHEET"
        text text "extracted text"
        jsonb table_data "spreadsheet rows"
        float ocr_confidence
        text_array warnings
        timestamp created_at
    }

    processing_events {
        uuid id PK
        uuid document_id FK
        text stage "text_extraction, invoice_extraction, validation, search_indexing, reprocess_requested"
        EventStatus status "STARTED, SUCCEEDED, FAILED"
        text message
        int duration_ms
        timestamp created_at
    }

    invoices {
        uuid id PK
        uuid document_id FK
        int sequence "unique with document_id"
        int page_start
        int page_end
        text sheet_name
        int_array source_rows
        ExtractionMethod method "LLM, RULES, TABLE"
        text model "provider/model"
        text invoice_number
        date invoice_date
        date due_date
        text supplier_name
        text supplier_address
        text supplier_tax_id
        text customer_name
        text customer_address
        text po_number
        char3 currency
        decimal subtotal "decimal(18,4)"
        decimal tax_amount "decimal(18,4)"
        decimal total_amount "decimal(18,4)"
        jsonb line_items
        jsonb field_status "per-field status and source"
        text_array warnings
        text supplier_key
        text duplicate_key
        jsonb issues "validation issues"
        boolean needs_review
        timestamp approved_at
        text approval_note
        timestamp created_at
        timestamp updated_at
    }

    invoice_corrections {
        uuid id PK
        uuid invoice_id FK
        text field "camelCase field or lineItems"
        jsonb previous_value
        jsonb new_value
        text note
        timestamp created_at
    }

    llm_responses {
        text cache_key PK "hash of prompt version, prompt and input"
        text provider
        text model
        jsonb response
        int prompt_tokens
        int completion_tokens
        int latency_ms
        timestamp created_at
    }

    document_chunks {
        uuid id PK
        uuid document_id FK
        uuid invoice_id FK "null for PAGE chunks"
        ChunkKind kind "PAGE, INVOICE"
        int page_number
        int chunk_index
        text text
        tsvector search "full-text vector, GIN index"
        vector384 embedding "vector(384), null until embedded"
        timestamp created_at
    }
```

`llm_responses` has no foreign keys: it is a cache keyed by content, shared by every document whose text produces the same request. All other child tables cascade on delete from their parent.

## Where each requirement is stored

The assignment asks the system to "store document metadata, extracted text, structured results, validation errors, and processing history".

| Requirement        | Table(s)                                                       | Columns                                                                                                                                                            |
| ------------------ | -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Document metadata  | `documents`                                                    | `original_name`, `mime_type`, `kind`, `size_bytes`, `sha256`, `storage_key`, `status`, `page_count`, `processed_pages`, timestamps, `error_code` / `error_message` |
| Extracted text     | `document_pages`                                               | `text` per page or sheet, `table_data` for spreadsheets, `method`, `ocr_confidence`                                                                                |
| Structured results | `invoices`                                                     | Invoice fields, `line_items`, `field_status`, `method`, `model`                                                                                                    |
| Validation errors  | `invoices.issues`, `invoices.needs_review`, `documents.issues` | Issues `{code, severity, field, message, details}` per invoice and per document                                                                                    |
| Processing history | `processing_events`, `invoice_corrections`                     | One event per stage start, success or failure with duration; one correction row per changed field                                                                  |

Supporting tables: `llm_responses` (model answer cache) and `document_chunks` (search index).

## Tables

### `documents`

One row per uploaded file.

| Column(s)                                                | Purpose                                                                                                             |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `id`, `original_name`, `mime_type`, `kind`, `size_bytes` | Identity and type. `mime_type` and `kind` come from content-based detection, not the file name.                     |
| `sha256`                                                 | SHA-256 of the file content. Indexed, for finding identical uploads.                                                |
| `storage_key`                                            | Where the original file is in local storage, so it can be reprocessed.                                              |
| `status`                                                 | `QUEUED`, `PROCESSING`, `COMPLETED`, `NEEDS_REVIEW` or `FAILED`. Indexed.                                           |
| `page_count`, `processed_pages`                          | Progress shown in the UI while the worker streams pages.                                                            |
| `error_code`, `error_message`                            | Why a document failed (`CORRUPTED_FILE`, `ENCRYPTED_FILE`, `EMPTY_DOCUMENT`, ...).                                  |
| `processing_started_at`, `processing_completed_at`       | Processing timing. (The stall sweeper fails a PROCESSING document whose `updated_at` has not moved for 15 minutes.) |
| `extraction_warnings`                                    | Notes from invoice extraction such as `no_invoice_found`, `llm_unavailable`, `text_truncated:...`.                  |
| `issues`                                                 | Document-level validation issues (for example "no invoice found").                                                  |
| `approved_at`, `approval_note`                           | Set when a reviewer accepts the remaining document-level issues.                                                    |

### `document_pages`

Extracted content, one row per PDF page, image frame or spreadsheet sheet. Unique on `(document_id, page_number)`.

| Column(s)                    | Purpose                                                            |
| ---------------------------- | ------------------------------------------------------------------ |
| `page_number`, `sheet_name`  | Position in the document; sheet name for workbooks.                |
| `method`                     | `TEXT_LAYER`, `OCR` or `SPREADSHEET`.                              |
| `text`                       | Extracted text (for spreadsheets, a text rendering of the table).  |
| `table_data`                 | Spreadsheet rows (`tableData.rows` in the API).                    |
| `ocr_confidence`, `warnings` | OCR quality and page-level warnings (for example sheet truncated). |

### `processing_events`

Processing history. Each stage (`text_extraction`, `invoice_extraction`, `validation`, `search_indexing`, plus `reprocess_requested` from the API) writes `STARTED`, then `SUCCEEDED` or `FAILED` with a message and `duration_ms`. Indexed on `(document_id, created_at)` for the timeline view.

### `invoices`

Structured extraction results. A document can hold many invoices (a batch PDF or a ledger); unique on `(document_id, sequence)`.

| Column(s)                                             | Purpose                                                                                                                                                                                                   |
| ----------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `page_start`, `page_end`, `sheet_name`, `source_rows` | Where in the document the invoice came from.                                                                                                                                                              |
| `method`, `model`                                     | `LLM`, `RULES` or `TABLE`, and the provider/model used.                                                                                                                                                   |
| Invoice fields                                        | `invoice_number`, `invoice_date`, `due_date`, supplier and customer name/address, `supplier_tax_id`, `po_number`, `currency` (3 chars), `subtotal`, `tax_amount`, `total_amount` (exact `decimal(18,4)`). |
| `line_items`                                          | JSON array `{description, quantity, unitPrice, amount}` with amounts as strings.                                                                                                                          |
| `field_status`                                        | Per field: `extracted`, `missing`, `rejected`, `ambiguous` or `corrected`, its `source` (`llm`, `rules`, `table`, `manual`), and `rejectedValue` / `candidates` where relevant.                           |
| `supplier_key`, `duplicate_key`                       | Normalised supplier name, and supplier + normalised invoice number, used to detect duplicates. Indexed.                                                                                                   |
| `issues`, `needs_review`                              | Validation issues; `needs_review` is true when any issue is an error. Indexed.                                                                                                                            |
| `approved_at`, `approval_note`                        | Reviewer acceptance despite issues; cleared by a later correction.                                                                                                                                        |

### `invoice_corrections`

Audit trail of manual corrections: one row per changed field with `previous_value`, `new_value` and the reviewer's `note`. Indexed on `(invoice_id, created_at)`.

### `llm_responses`

Cache of model answers keyed by a SHA-256 hash of the prompt version, the system prompt and the request text, with provider, model, token counts and latency. Reprocessing a document reuses cached answers and costs no free-tier quota.

### `document_chunks`

Search index written by the worker and read by the API's `/search` endpoint.

| Column(s)                                  | Purpose                                                                                                                                                                          |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `kind`                                     | `PAGE` (a window of about 80 words of page text) or `INVOICE` (a summary of one invoice: parties, number, dates, amounts, items).                                                |
| `invoice_id`, `page_number`, `chunk_index` | What the passage belongs to.                                                                                                                                                     |
| `search`                                   | `tsvector` built as `to_tsvector('english', text) \|\| to_tsvector('simple', text)`: English stemming plus exact words, so German text and codes such as `INV-0042` still match. |
| `embedding`                                | `vector(384)` from `paraphrase-multilingual-MiniLM-L12-v2`, unit length; NULL until embedded (the backfill fills it later).                                                      |

## Indexes that matter

| Index                                                                                                    | Type               | Used for                                                                                                                                                                                                                     |
| -------------------------------------------------------------------------------------------------------- | ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `document_chunks_search_idx` on `search`                                                                 | GIN                | Keyword (full-text) search.                                                                                                                                                                                                  |
| `document_chunks.embedding`                                                                              | none (exact scan)  | Semantic search compares exact cosine distances; there is deliberately no approximate (HNSW/IVFFlat) index, so filters never hide matches. An HNSW index would be added in a hand-written migration at millions of passages. |
| `document_chunks (document_id, kind)`, `(invoice_id)`                                                    | B-tree             | Replacing a document's passages; joining passages to invoices.                                                                                                                                                               |
| `invoices_invoice_number_trgm_idx`, `invoices_supplier_name_trgm_idx`, `invoices_customer_name_trgm_idx` | GIN `gin_trgm_ops` | Case-insensitive "contains" filters (`ILIKE '%...%'`) for invoice number, supplier and customer.                                                                                                                             |
| `invoices (invoice_date)`, `(total_amount)`, `(needs_review)`                                            | B-tree             | Date range, amount range and review filters in search.                                                                                                                                                                       |
| `invoices (duplicate_key)`, `(supplier_key)`                                                             | B-tree             | Duplicate detection during validation.                                                                                                                                                                                       |
| `documents (status)`, `(sha256)`, `(created_at)`                                                         | B-tree             | Status filter, duplicate-file check, newest-first listing.                                                                                                                                                                   |
| `processing_events (document_id, created_at)`, `invoice_corrections (invoice_id, created_at)`            | B-tree             | History and correction timelines.                                                                                                                                                                                            |
