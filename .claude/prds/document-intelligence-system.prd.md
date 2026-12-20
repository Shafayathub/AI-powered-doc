# AI-Powered Document Intelligence System

## Problem
Finance staff who handle bills (accounts payable) receive thousands of business documents every day: invoices, receipts, scanned PDFs (some about 1,000 pages long), images, Excel workbooks and CSV files. They type invoice details into internal systems by hand and check the math by hand. This is slow and error-prone. Mistakes lead to wrong payments, duplicate payments and records nobody can trust. Because the data is never structured, it can't be searched either.

## Evidence
- The assignment brief ("AI Engineer Task 1.3") describes the manual process and its error rate. The brief is the only source.
- Assumption: real volumes, error rates and time per document are unknown. TBD, needs checking against real sample documents or the company's operational data.
- Why today's tools fall short: TBD, needs checking by asking the stakeholders or the reviewer.

## Users
- **Primary:** an accounts-payable clerk or finance operations staff member. They receive mixed-format invoice documents in batches and today have to key them in and check them by hand.
- **Secondary:** a finance reviewer who handles records flagged for manual review and corrects the extracted values.
- **Not for:** end customers or suppliers. Not for auditors who need a certified audit trail. Not for teams processing non-financial documents such as contracts or legal files.

## Hypothesis
We believe **an automated pipeline that reads mixed-format documents, uses AI to pull out invoice fields without inventing values, and checks them against rules** will **replace hand-typing and hand-checking invoices** for **accounts-payable clerks**.
We'll know we're right when **at least 90% of fields are extracted correctly on a labeled evaluation set, at least 95% of valid (not corrupted) documents process successfully, and every record with missing or inconsistent data is flagged for review instead of guessed**.

## Success Metrics
| Metric | Target | How measured |
|---|---|---|
| Field-level extraction accuracy | ≥ 90% | Compare extracted fields with a labeled set of ≥ 50 documents covering every supported format |
| Document success rate (valid files) | ≥ 95% | Share of non-corrupted documents in the evaluation run that finish processing |
| Failure handling | 100% of corrupted files rejected cleanly with a reason | Evaluation set includes deliberately corrupted files |
| Hallucination rate | 0 values invented for fields absent from the source | Labeled documents with known missing fields; a value returned where the label is empty counts as a failure |
| Validation recall | ≥ 95% of seeded inconsistencies flagged | Labeled documents with seeded math errors, missing fields and duplicates |
| Processing time | TBD. Report median and p95 per page and per document; no target until a baseline is measured | Timings recorded during the evaluation run |

*Targets were proposed during PRD framing and accepted by the user. Processing-time targets stay TBD until a baseline exists.*

## Scope
**MVP (core features only).** The seven tasks in the brief, each working end to end:
1. **Document processing:** accept several PDF, JPG, PNG, TIFF, XLSX, XLS and CSV files at once. Read text from digital PDFs, run OCR on scans and images, and parse spreadsheets. Handle multi-page PDFs, multiple sheets, poor image quality and corrupted files.
2. **AI extraction:** invoice number, date, supplier, customer, subtotal, tax, total, currency and line items, returned as structured JSON. Missing or uncertain values are left empty and marked, never invented.
3. **Validation:** flag missing fields, bad numbers, duplicate invoices, and mismatches between line items, subtotal, tax and total. Mark those records for manual review.
4. **Backend API:** upload, processing status, results, search, manual corrections and reprocessing of failed jobs. Slow OCR and AI work runs in the background.
5. **Storage and search:** keep document metadata, extracted text, structured results, validation errors and processing history. Support keyword filtering and semantic search.
6. **Web interface:** upload several files, watch progress, inspect extracted data, review validation errors, correct values, and search past documents.
7. **Testing and evaluation:** automated tests for every pipeline stage and failure case, plus an evaluation report with real measured numbers.

Baseline security the brief asks for: upload type and size checks, authenticated API access, and no secrets in the repository.

**Constraint:** delivered as one Turborepo monorepo, as the user decided. Its internal structure is decided in `/plan`.

**Out of scope**
- PDF-to-PDF and PDF-to-Excel cross-verification. The scenario mentions it, but it isn't one of the 7 tasks, so it's deferred to a stretch milestone and only built if the core is done early.
- Pushing data into real company systems (ERP). Results can be exported instead, because no target system is defined.
- Cloud or production deployment. The deliverable runs locally.
- Model fine-tuning or training. Out of reach in 5 days on free APIs.
- Handwriting recognition and non-English documents. Not required by the brief.
- Multi-tenant accounts and role-based permissions. A single authenticated user is enough to prove the hypothesis.
- Real load testing at thousands of documents a day. The submission will describe how the system scales and include a small benchmark instead.

## Delivery Milestones
<!-- Business outcomes, not engineering tasks. /plan turns each into a plan. -->
<!-- Status: pending | in-progress | complete -->

| # | Milestone | Outcome | Status | Plan |
|---|---|---|---|---|
| 1 | Monorepo foundation | The project starts locally with one command; every service and its storage run | complete | — |
| 2 | Any file in, text out | A user uploads any supported format and gets clean text or table data; corrupted files fail with a clear reason | complete | — |
| 3 | Structured invoice extraction | Every processed document produces invoice JSON with missing or uncertain fields marked, never guessed | complete | — |
| 4 | Validation and review flags | Records with missing fields, math mismatches or duplicates are flagged for manual review with readable reasons | complete | — |
| 5 | API with background processing | Uploads return immediately; status, results, corrections and reprocessing of failed jobs work through the API | complete | — |
| 6 | Searchable history | Past documents can be found by keyword filters and by meaning (semantic search) | complete | — |
| 7 | Review web interface | A clerk can upload, watch progress, inspect results, fix values and search from the browser | complete | `.claude/plans/final-sprint.plan.md` |
| 8 | Measured evaluation and submission package | Tests pass. The evaluation report shows real accuracy, timing, success and failure rates. README, architecture diagram, database schema, AI disclosure and walkthrough script are done | complete (video recorded by the owner) | `.claude/plans/final-sprint.plan.md` |
| 9 | (Stretch) Cross-verification | A user can compare two PDFs, or a PDF and a spreadsheet, and see where invoice data differs | pending | — |

## Open Questions
- [ ] Is a 1,000-page PDF one file holding many invoices, or one long document? This changes how files are split and how many LLM calls each one needs.
- [x] Which backend language goes inside the Turborepo? **Decided (2026-12-19):** Express (TypeScript) API with a separate Python worker for OCR and extraction, connected by a BullMQ queue in Redis.
- [x] Is a $10 OpenRouter credit top-up acceptable? **Decided (2026-12-19): No.** Free tiers only, so the pipeline must batch requests, cache results and fall back to a second free provider.
- [ ] Will a second free LLM provider key (Google AI Studio) be available as a fallback and for reading poor scans with a vision model?
- [ ] Are real or anonymised sample documents available, including a large PDF and Excel/CSV files? If not, the evaluation set will be synthetic plus a public receipt dataset.
- [ ] What does "PDF-to-PDF cross verification" mean exactly? Only matters if the stretch milestone is built.
- [ ] When did the 5-day window start? Needed to date the milestones.
- [ ] Where will the repository be hosted for submission?

## Risks
| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Free LLM request limits block processing or the evaluation run | High | High | Group several invoices into each request, cache results, add a fallback provider, top up credits |
| 1,000-page PDFs exceed time and memory budgets | Medium | High | Process page by page in the background with progress reporting; measure early with one large file |
| Poor scans give weak OCR text, so extraction accuracy drops | High | Medium | Clean up images before OCR; give low-confidence fields a confidence score and flag them for review |
| The LLM invents values that aren't in the source | Medium | High | Allow empty values, check each value against the source text, and treat any invented value as a test failure |
| No labeled dataset, so accuracy can't be measured honestly | Medium | High | Build a labeled synthetic set with known answers early (milestone 2 or 3), not at the end |
| The 5-day deadline squeezes testing and the evaluation | High | High | Core features first; cross-verification is stretch only; tests written alongside each milestone |
| OCR tools are hard to install on Windows or with the newest Python | Medium | Medium | Run OCR and storage in containers, pinned to known-good versions |

---
*Status: DRAFT. Requirements only. Implementation planning pending via /plan.*
