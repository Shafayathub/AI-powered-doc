import { Prisma, type PrismaClient } from '@repo/db';
import type { DocumentStatus, InvoiceField } from '@repo/shared';
import { isDateField, type CorrectionPlan } from '../documents/corrections.js';
import { toInvoiceRecord, toIssues } from '../documents/invoices.js';
import {
  REVIEWABLE_STATUSES,
  type DocumentRepository,
  type InvoiceDetails,
  type ReviewRepository,
} from '../documents/types.js';

type Tx = Prisma.TransactionClient;

const INVOICE_OMIT = {
  createdAt: true,
  updatedAt: true,
  supplierKey: true,
  duplicateKey: true,
} as const;

/** Locks the document row so corrections, approvals and reprocessing never interleave. */
async function lockDocument(tx: Tx, documentId: string): Promise<DocumentStatus | null> {
  const rows = await tx.$queryRaw<{ status: DocumentStatus }[]>`
    SELECT status::text AS status FROM documents WHERE id = ${documentId}::uuid FOR UPDATE`;
  return rows[0]?.status ?? null;
}

async function invoiceDetails(tx: Tx, id: string): Promise<InvoiceDetails | null> {
  const row = await tx.invoice.findUnique({
    where: { id },
    omit: INVOICE_OMIT,
    include: {
      document: { select: { status: true } },
      corrections: {
        orderBy: { createdAt: 'desc' },
        take: 200,
        select: { field: true, previousValue: true, newValue: true, note: true, createdAt: true },
      },
    },
  });
  if (!row) return null;
  const { document, corrections, documentId, ...invoice } = row;
  return {
    ...toInvoiceRecord(invoice),
    documentId,
    documentStatus: document.status,
    corrections,
  };
}

/**
 * NEEDS_REVIEW while an invoice needs review or a document-level error is not yet accepted;
 * otherwise COMPLETED. Documents that are queued, processing or failed are left alone.
 */
async function refreshReviewStatus(tx: Tx, documentId: string): Promise<void> {
  const document = await tx.document.findUnique({
    where: { id: documentId },
    select: { status: true, issues: true, approvedAt: true },
  });
  if (!document || !REVIEWABLE_STATUSES.includes(document.status)) return;
  const pending = await tx.invoice.count({ where: { documentId, needsReview: true } });
  const documentErrors =
    document.approvedAt === null && toIssues(document.issues).some((i) => i.severity === 'error');
  const status: DocumentStatus = pending > 0 || documentErrors ? 'NEEDS_REVIEW' : 'COMPLETED';
  if (status !== document.status) {
    await tx.document.update({ where: { id: documentId }, data: { status } });
  }
}

function toColumn(field: InvoiceField, value: string | null): string | Date | null {
  if (value === null) return null;
  if (isDateField(field)) return new Date(`${value}T00:00:00.000Z`);
  return value; // text, currency and amounts (Prisma takes decimal strings exactly)
}

function json(value: unknown): Prisma.InputJsonValue | typeof Prisma.JsonNull {
  return value === null || value === undefined ? Prisma.JsonNull : (value as Prisma.InputJsonValue);
}

function correctionData(plan: CorrectionPlan, current: InvoiceDetails): Prisma.InvoiceUpdateInput {
  const fieldStatus = { ...current.fieldStatus };
  const columns: Record<string, unknown> = {};
  for (const [field, value] of Object.entries(plan.values) as [InvoiceField, string | null][]) {
    columns[field] = toColumn(field, value);
    fieldStatus[field] = { status: 'corrected', source: 'manual' };
  }
  return {
    ...columns,
    ...(plan.lineItems === undefined
      ? {}
      : { lineItems: plan.lineItems as unknown as Prisma.InputJsonValue }),
    fieldStatus: fieldStatus as Prisma.InputJsonValue,
    // Unchecked until the worker re-validates; a correction also withdraws an approval.
    needsReview: true,
    approvedAt: null,
    approvalNote: null,
  };
}

export function createPrismaReviewRepository(
  prisma: PrismaClient,
  documents: DocumentRepository,
): ReviewRepository {
  async function ownerOf(invoiceId: string): Promise<string | null> {
    const owner = await prisma.invoice.findUnique({
      where: { id: invoiceId },
      select: { documentId: true },
    });
    return owner?.documentId ?? null;
  }

  return {
    async findInvoice(id) {
      return prisma.$transaction((tx) => invoiceDetails(tx, id));
    },

    async correctInvoice(id, makePlan, note) {
      const documentId = await ownerOf(id);
      if (documentId === null) return { kind: 'not_found' };
      return prisma.$transaction(async (tx) => {
        const status = await lockDocument(tx, documentId);
        if (status === null) return { kind: 'not_found' } as const;
        if (!REVIEWABLE_STATUSES.includes(status)) return { kind: 'busy', status } as const;
        // Re-read under the lock: the plan is made from the invoice as it is now.
        const current = await invoiceDetails(tx, id);
        if (!current) return { kind: 'not_found' } as const;

        const plan = makePlan(current);
        if (plan.changes.length === 0) return { kind: 'unchanged', invoice: current } as const;

        await tx.invoice.update({ where: { id }, data: correctionData(plan, current) });
        await tx.invoiceCorrection.createMany({
          data: plan.changes.map((change) => ({
            invoiceId: id,
            field: change.field,
            previousValue: json(change.previous),
            newValue: json(change.next),
            note: note ?? null,
          })),
        });
        await refreshReviewStatus(tx, documentId);
        const invoice = (await invoiceDetails(tx, id)) as InvoiceDetails;
        return { kind: 'corrected', invoice, changed: plan.changes.map((c) => c.field) } as const;
      });
    },

    async approveInvoice(id, note) {
      const documentId = await ownerOf(id);
      if (documentId === null) return { kind: 'not_found' };
      return prisma.$transaction(async (tx) => {
        const status = await lockDocument(tx, documentId);
        if (status === null) return { kind: 'not_found' } as const;
        if (!REVIEWABLE_STATUSES.includes(status)) return { kind: 'busy', status } as const;
        await tx.invoice.update({
          where: { id },
          data: { approvedAt: new Date(), approvalNote: note ?? null, needsReview: false },
        });
        await refreshReviewStatus(tx, documentId);
        const invoice = (await invoiceDetails(tx, id)) as InvoiceDetails;
        return { kind: 'approved', result: invoice } as const;
      });
    },

    async approveDocument(id, note) {
      const outcome = await prisma.$transaction(async (tx) => {
        const status = await lockDocument(tx, id);
        if (status === null) return { kind: 'not_found' } as const;
        if (!REVIEWABLE_STATUSES.includes(status)) return { kind: 'busy', status } as const;
        await tx.document.update({
          where: { id },
          data: { approvedAt: new Date(), approvalNote: note ?? null },
        });
        await refreshReviewStatus(tx, id);
        return { kind: 'approved' } as const;
      });
      if (outcome.kind !== 'approved') return outcome;
      const details = await documents.findById(id);
      return details ? { kind: 'approved', result: details } : { kind: 'not_found' };
    },

    async requestReprocess(id, discardReviewWork) {
      return prisma.$transaction(async (tx) => {
        const status = await lockDocument(tx, id);
        if (status === null) return { kind: 'not_found' } as const;
        if (status === 'QUEUED' || status === 'PROCESSING') {
          return { kind: 'busy', status } as const;
        }
        // Reprocessing deletes the invoices, and with them corrections and approvals.
        const corrections = await tx.invoiceCorrection.findMany({
          where: { invoice: { documentId: id } },
          orderBy: { createdAt: 'asc' },
          select: {
            field: true,
            previousValue: true,
            newValue: true,
            invoice: { select: { sequence: true } },
          },
        });
        const previous = await tx.document.findUniqueOrThrow({
          where: { id },
          select: { status: true, errorCode: true, errorMessage: true, approvedAt: true },
        });
        const approvedInvoices = await tx.invoice.count({
          where: { documentId: id, approvedAt: { not: null } },
        });
        const approvals = approvedInvoices + (previous.approvedAt === null ? 0 : 1);
        if ((corrections.length > 0 || approvals > 0) && !discardReviewWork) {
          return { kind: 'has_review_work', corrections: corrections.length, approvals } as const;
        }
        if (corrections.length > 0 || approvals > 0) {
          // The audit rows go with the invoices; keep a trace of what was discarded.
          const changes = corrections
            .map(
              (c) =>
                `#${c.invoice.sequence} ${c.field}: ${JSON.stringify(c.previousValue)} -> ` +
                JSON.stringify(c.newValue),
            )
            .join('; ');
          await tx.processingEvent.create({
            data: {
              documentId: id,
              stage: 'reprocess_requested',
              status: 'SUCCEEDED',
              message:
                `Discarded ${corrections.length} correction(s) and ${approvals} approval(s)` +
                (changes ? `: ${changes}` : '').slice(0, 4000),
            },
          });
        }
        await tx.document.update({
          where: { id },
          data: { status: 'QUEUED', errorCode: null, errorMessage: null },
        });
        const { approvedAt: _approvedAt, ...rollback } = previous;
        return { kind: 'queued', previous: rollback } as const;
      });
    },

    async cancelReprocess(id, previous) {
      await prisma.document.updateMany({
        where: { id, status: 'QUEUED' },
        data: {
          status: previous.status,
          errorCode: previous.errorCode,
          errorMessage: previous.errorMessage,
        },
      });
    },
  };
}
