# Walkthrough recording script (5-6 minutes)

A timed narration for the screen recording. Each step says what to show or click, and what to say. Times are cumulative targets; the whole script runs about 5:30.

## Before recording

- Start everything: `pnpm infra:up`, then `pnpm dev` (web on :3000, API on :4000, worker). Wait until the worker logs `Embedding model ready` so semantic search works.
- Open `http://localhost:3000` and check that the badge in the header says **All systems up** (API, database and Redis).
- **Generate a fresh copy of the demo set first**, so it isn't flagged as a duplicate of the evaluation run: in `apps/worker`, run `uv run python ../../eval/generate.py`. Each run uses new invoice numbers.
- Open a file explorer at `eval/dataset/` with the demo files visible: digital PDF invoices, the German invoice, scanned images and the TIFF, the XLSX, XLS and CSV files, the invoice with the math error, the duplicate, the corrupted PDF and the non-invoice letter.
- Optional: upload the batch once before recording so the LLM answers are cached and processing is quick, then reprocess or re-upload during the recording.
- Have a terminal ready in the repository root, and `docs/evaluation.md` open in an editor tab.
- Close anything showing `.env` or API keys.

---

## 1. Intro and architecture (0:00 - 0:30)

**Show:** `docs/architecture.md` component diagram (rendered Mermaid), then switch to the browser.

**Say:**

> "This is a document intelligence system for accounts payable. Clerks upload invoices as PDFs, scans, images and spreadsheets, and the system extracts the invoice data, validates it, and makes it searchable.
> It's a Turborepo monorepo: a Next.js web app that calls an Express and TypeScript API from the server, so the API key never reaches the browser. Uploads go onto a BullMQ queue in Redis, and a Python worker does the heavy work: text extraction and OCR, invoice extraction with a free-tier Gemini model and OpenRouter as fallback, validation, and search indexing with a local multilingual embedding model. Everything is stored in PostgreSQL with pgvector."

## 2. Upload a mixed batch (0:30 - 1:00)

**Click:** on `/`, drag the whole selection from `eval/dataset/` onto the upload area and drop it.

**Say:**

> "I'll drop a mixed batch in one go: digital PDFs, a German invoice, scanned images and a multi-page TIFF, Excel and CSV files, plus some problem files: an invoice with a math error, a duplicate, a corrupted PDF and a letter that isn't an invoice.
> The API checks size limits and detects each file's type from its content, not its name, stores it, and queues a job. It answers immediately; nothing slow happens in the request."

**Point at:** the accepted and rejected list under the upload area.

## 3. Watch progress (1:00 - 1:25)

**Show:** the documents table updating: status badges moving from QUEUED to PROCESSING to COMPLETED, NEEDS_REVIEW or FAILED, and the pages processed out of total.

**Say:**

> "The table refreshes while anything is processing. The worker streams documents page by page and records progress, so a thousand-page PDF shows its progress as it goes and memory stays flat.
> Documents end in one of three states: COMPLETED, NEEDS_REVIEW when validation found something a person must check, or FAILED with a reason."

## 4. Open an invoice with validation errors (1:25 - 2:15)

**Click:** the math-error invoice (status NEEDS_REVIEW) to open `/documents/[id]`.

**Show:** the invoice card with its fields and line items, the needs-review badge, and the issues list grouped by severity (point at the `total_mismatch` error message).

**Say:**

> "Here's the invoice with a seeded math error. Each field shows how it was obtained: extracted by the model, by label rules, or from a table, and whether it's missing, rejected or ambiguous.
> The validation error says it in plain words: subtotal plus tax doesn't equal the printed total, with the difference. Because there's an error, the invoice is flagged needsReview and the document is NEEDS_REVIEW instead of COMPLETED.
> An important design choice is grounding: the model never gets the last word. Every value it returns is checked against the document's own text. Identifiers must match exactly, amounts must be printed, and a total the model calculated instead of read is rejected. Dates like 03/04/2024 are marked ambiguous for a person to decide. A wrong value is worse than a missing one."

**Optional point:** scroll to the processing history timeline (text_extraction, invoice_extraction, validation, search_indexing with durations) and the extracted page text.

## 5. Correct a value and re-validate (2:15 - 2:50)

**Click:** **Correct** on the invoice, change the wrong amount (for example the total) to the correct value, add a note such as "Checked against the PDF", and save.

**Show:** the issue disappearing after a moment, the field marked as corrected, and the correction history with the old value, new value and note.

**Say:**

> "I'll correct the total and add a note. The API saves the change in one transaction under a row lock, records the old and new value in the correction history, and queues a validation-only job. The worker re-runs the checks without re-extracting anything, and re-indexes the invoice for search.
> Until that check finishes, the invoice stays flagged, because an unchecked value isn't trusted. Now the math adds up and the error is gone."

## 6. Approve (2:50 - 3:10)

**Click:** open the duplicate invoice's document, show the `duplicate_invoice` error naming the original document, then click **Approve** on the invoice card (and **Approve document** at the top if the document has document-level errors).

**Say:**

> "This one is flagged as a duplicate: same supplier and invoice number as an earlier upload, matched on a normalised key so 'ACME Supplies Ltd.' equals 'Acme Supplies Limited'. If the reviewer knows it's fine, they approve it. The issue stays visible, but no longer blocks, and when nothing is left to review the document becomes COMPLETED. A later correction would withdraw the approval."

## 7. Corrupted file fails with a reason, then reprocess (3:10 - 3:35)

**Click:** back to `/`, filter or scroll to the corrupted PDF (FAILED), open it.

**Show:** the error code `CORRUPTED_FILE` and its message, the FAILED event in the history, and the **Reprocess** button. Optionally click Reprocess to show it is queued again (it will fail again with the same reason, as expected).

**Say:**

> "The corrupted PDF failed cleanly with a reason code instead of crashing the pipeline. Known failures like corrupted, encrypted or empty files fail immediately; unexpected errors are retried three times with backoff, and a sweeper fails anything stuck for fifteen minutes. Any document can be reprocessed from its stored file. If it had corrections or approvals, the UI asks for confirmation first, because reprocessing replaces them."

**Optional:** open the non-invoice letter to show it ended NEEDS_REVIEW with "no invoice found".

## 8. Search (3:35 - 4:30)

**Click:** `/search`.

1. **Keyword:** type an invoice number from the batch, mode **keyword**, search.
   > "Keyword search is PostgreSQL full text. It finds the exact invoice number and highlights where it matched."
2. **Semantic:** type `office supplies`, mode **semantic** (or hybrid), search. Point at the German invoice in the results.
   > "Semantic search uses a local multilingual embedding model. 'office supplies' finds the German invoice for Kopierpapier and Toner, even though no English word matches. Hybrid mode, the default, fuses both rankings."
3. **Filters:** set a supplier, a currency such as EUR, a date range or minimum total, and **needs review**.
   > "Filters narrow by supplier, invoice number, currency, date range, total range and review status. They run in the same SQL query as the vector search, with exact similarity, so filters never hide matches."

**Click:** a result to show it links to the document.

## 9. Tests and evaluation (4:30 - 5:10)

**Show:** the terminal, run `pnpm turbo run test` (or show a finished run if it takes too long), scroll to the summary.

**Say:**

> "There are 473 automated tests across the TypeScript API and the Python worker, covering every pipeline stage and failure case, plus type checking and linting."

**Show:** `docs/evaluation.md`.

**Say (read the measured numbers from the report, do not round them up):**

> "The evaluation runs 19 labeled files, 23 invoices, through the real API and compares every field with the known answers. Field accuracy is 99.5 percent, 219 of 220 fields. All 18 valid files processed successfully, the corrupted one failed with CORRUPTED_FILE as it should, the model invented zero values, all three seeded problems were caught, and all three search checks passed. Median worker time is about 10 seconds per document. The one wrong field is an honest miss the report explains: on a deliberately degraded scan the line items weren't read."

## 10. Limitations and close (5:10 - 5:40)

**Show:** the documents page or the README.

**Say:**

> "Some honest limitations. It uses free-tier models, so throughput is limited by their rate limits; caching means reprocessing costs no quota, and label rules take over when no model is available. Duplicates are only compared with documents uploaded earlier. Semantic similarity has no clean cut-off, so hybrid search is the most precise mode. Vector search is exact, which is right for thousands of passages; millions would need an HNSW index. It runs locally with a single API key, without user accounts or roles, and cross-verification between PDFs and spreadsheets was left out of scope.
> Thanks for watching."

---

## Timing summary

| Step | Segment                                   | Ends at |
| ---- | ----------------------------------------- | ------- |
| 1    | Intro and architecture                    | 0:30    |
| 2    | Upload a mixed batch                      | 1:00    |
| 3    | Watch progress                            | 1:25    |
| 4    | Invoice with validation errors, grounding | 2:15    |
| 5    | Correct and re-validate                   | 2:50    |
| 6    | Approve                                   | 3:10    |
| 7    | Corrupted file and reprocess              | 3:35    |
| 8    | Search: keyword, semantic, filters        | 4:30    |
| 9    | Tests and evaluation                      | 5:10    |
| 10   | Limitations and close                     | 5:40    |
