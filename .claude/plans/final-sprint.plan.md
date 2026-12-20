# Final sprint: complete the assignment for recording (by 03:00)

Start 01:32. The goal is every requirement in "AI Engineer Task 1.3.pdf" working locally, so
you can record the walkthrough. Hosting is optional and comes last. Cross-verification is
dropped: it appears in the scenario but is not one of the 7 tasks.

| # | Phase | Time | Done when |
|---|---|---|---|
| 0 | You commit milestone 6 | 01:32-01:35 | `git status` is clean |
| 1 | Frontend (Task 6) | 01:35-02:20 | Every Task 6 verb works in the browser |
| 2 | Evaluation (Task 7) | 01:35-02:25, in parallel | `docs/evaluation.md` has measured numbers |
| 3 | Docs (deliverables 2, 3, 9) | 02:20-02:40 | Architecture, database, AI disclosure, README, recording script |
| 4 | Verify and hand over | 02:40-02:50 | Full pipeline passes, the app is running for you to record |
| 5 | (Optional) public URL | 02:50+ | Cloudflare quick tunnel, only if you want a link |

## Phase 1: frontend (Task 6), done by me
Next.js App Router with server actions. Every API call stays on the server, so the API key
never reaches the browser, as it works today. Plain Tailwind, clean and readable, nothing
elaborate.

| Route | Task 6 requirement covered |
|---|---|
| `/` | **Upload multiple documents** (drag-and-drop and file picker, with accepted and rejected results). **Monitor processing progress**: a documents table with status badges and pages processed out of total, refreshed every 2 s while anything is queued or processing, and filterable by status |
| `/documents/[id]` | **Inspect extracted information**: one card per invoice with its fields, line items and how each value was obtained. **Review validation errors**: document and invoice issues by severity, with a needs-review badge. **Correct values**: an edit form that saves through PATCH and shows the correction history. Also Approve (invoice and document), Reprocess with a confirmation when review work would be lost, the processing history, and the extracted text per page |
| `/search` | **Search previously processed documents**: a query box, mode (hybrid, keyword or semantic), filters (supplier, invoice number, currency, date range, total range, needs review), and results with highlighted snippets that link to the document |

- **Shared parts:** `src/lib/api.ts` gets typed fetch helpers, plus a server action file for upload, correct, approve and reprocess.
- **Tests:** unit tests for the API helper and the data formatting. A browser end-to-end test is skipped for time; the walkthrough shows it working instead.
- **Cut line at 02:10:** if field editing isn't done, keep view, approve and reprocess, and finish editing first if there's spare time.

## Phase 2: evaluation (Task 7), done by a subagent in parallel
- **Dataset:** `eval/generate.py` writes about 20 labeled documents, with ground truth in `eval/dataset/labels.json`. It uses the existing test factories:
  - clean digital PDFs
  - a scanned or noisy image and a TIFF
  - a German invoice
  - a multi-invoice PDF
  - CSV and XLSX files with several invoices
  - one with a math error and one duplicate
  - one corrupted file and one non-invoice
- **Run:** `eval/run.py` uploads the set through the real API, waits, and compares results field by field. Numbers are normalized; dates are compared exactly.
- **Report:** `docs/evaluation.md`, built from `eval/results.json`, gives:
  - per-field and overall extraction accuracy
  - the document success and failure rates, and failure reasons
  - processing time per format (median and maximum)
  - the validation catch rate (seeded errors flagged)
  - how many values were invented (target: 0)
  - a few search checks
- **Constraints:** it uses about 25 Gemini calls (free), and the numbers are measured, not estimated.

## Phase 3: docs, done by me and a subagent
- **`docs/architecture.md`:** a Mermaid component diagram (web → API → Redis/BullMQ → worker → Postgres with pgvector; Gemini and OpenRouter; the embedding endpoint), the processing sequence, and the design decisions with their reasons.
- **`docs/database.md`:** a Mermaid ER diagram of all 8 tables from `schema.prisma`, with what each stores. This covers metadata, text, results, validation errors and history.
- **`docs/ai-disclosure.md`:** the AI tools used (Claude Code), what they were used for, the key prompts, and how the output was checked (tests, review agents, live runs). It also covers the runtime LLM prompts in the worker.
- **`docs/walkthrough-script.md`:** a timed script for a 5-6 minute recording:
  - setup
  - upload a mixed batch
  - progress
  - an invoice with errors
  - correct and approve
  - reprocess a failed file
  - search (keyword, semantic and filters)
  - test results
  - evaluation numbers
- **README:** status set to complete, the web UI, an evaluation summary, links to docs, test results and known limitations.

## Phase 4: verify and hand over
- The full pipeline (build, typecheck, lint, all tests) and format check pass. The test results are saved to `docs/test-results.md`.
- I start Postgres, Redis, the API, the worker and the web app, and prepare a demo sample folder (`eval/demo/`) for your recording.
- You record. Then you commit and push; I don't commit or push.

## Phase 5 (optional): public link
- Cloudflare quick tunnel to `localhost:3000` (`cloudflared`, no account). It works only while your PC is running.

## What I need from you
- Commit milestone 6, then say "go".
