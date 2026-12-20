# Test results

Run on 2026-12-21 with `pnpm turbo run build typecheck lint test` from the repository root, against local Postgres 17 (pgvector) and Redis 7 started by `pnpm infra:up`. Every task passed. Build, type checking (`tsc`, mypy) and linting (ESLint, Ruff) all pass too, as does `pnpm format:check`.

| Package                 | Runner             | Test files | Tests   | Result         |
| ----------------------- | ------------------ | ---------- | ------- | -------------- |
| `apps/worker` (Python)  | pytest             | 29         | 321     | passed         |
| `apps/api` (TypeScript) | Vitest + Supertest | 12         | 137     | passed         |
| `apps/web` (TypeScript) | Vitest             | 2          | 10      | passed         |
| `packages/shared`       | Vitest             | 1          | 2       | passed         |
| **Total**               |                    | **44**     | **470** | **all passed** |

Integration tests run against the real database: `apps/api/test/prisma-*.integration.test.ts` and `apps/worker/tests/test_repository_integration.py`.

## What the tests cover

The assignment asks for coverage of each area below. These are the files that cover each one.

| Area                                                                                                                      | Tests                                                                                                                                                                              |
| ------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Document processing (PDF text layer, multi-page, limits, corrupted and encrypted files)                                   | `worker/tests/test_pdf.py`, `test_pipeline.py`, `test_limits.py`, `test_guarded_reader.py`, `test_storage.py`, `api/test/documents.test.ts`, `api/test/storage.test.ts`            |
| OCR and poor-quality images (scans, photos, TIFF, preprocessing)                                                          | `worker/tests/test_ocr.py`, `test_images.py`, `test_preprocess.py`                                                                                                                 |
| Spreadsheets and CSV (several sheets, encodings, tables)                                                                  | `worker/tests/test_spreadsheets.py`, `test_csv.py`, `test_tables.py`                                                                                                               |
| AI extraction (LLM client, fallback, caching, grounding against the source text, rule-based fallback, splitting invoices) | `worker/tests/test_llm_client.py`, `test_invoice_extractor.py`, `test_grounding.py`, `test_rules.py`, `test_segments.py`, `test_text.py`                                           |
| Validation (missing fields, math, line items, dates, duplicates)                                                          | `worker/tests/test_validation_checks.py`, `test_validator.py`, `test_validation_keys.py`                                                                                           |
| API (upload, status, results, corrections, approval, reprocessing, search, auth, errors, logging)                         | `api/test/documents.test.ts`, `invoices.test.ts`, `corrections.test.ts`, `review.test.ts`, `search.test.ts`, `api-key.test.ts`, `health.test.ts`, `logging.test.ts`, `env.test.ts` |
| Background jobs and failures (retries, permanent failures, stall sweeper, re-validation, indexing)                        | `worker/tests/test_jobs.py`, `test_repository_integration.py`, `test_search_backfill.py`                                                                                           |
| Search (chunking, indexing, embeddings endpoint, SQL against Postgres)                                                    | `worker/tests/test_search_chunks.py`, `test_search_indexer.py`, `test_search_server.py`, `api/test/prisma-search.integration.test.ts`                                              |
| Web app (API proxy: key handling, allowed routes, path traversal, cross-site refusal; formatting)                         | `web/test/proxy.test.ts`, `web/test/format.test.ts`                                                                                                                                |
| Cross-language contract (queue names and payloads shared by TypeScript and Python)                                        | `worker/tests/test_contract.py`, `shared/test/queues.test.ts`                                                                                                                      |

End-to-end quality on real files is measured separately. See [`evaluation.md`](evaluation.md).

## Reproduce

```bash
pnpm infra:up
pnpm turbo run build typecheck lint test
```
