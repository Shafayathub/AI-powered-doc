import type { PrismaClient } from '@repo/db';
import { toInvoiceRecord, toIssues } from '../documents/invoices.js';
import type { DocumentRepository } from '../documents/types.js';

export function createPrismaDocumentRepository(prisma: PrismaClient): DocumentRepository {
  return {
    async create(document) {
      await prisma.document.create({ data: document });
    },

    async delete(id) {
      await prisma.document.deleteMany({ where: { id } });
    },

    async findById(id) {
      const [document, reviewCount] = await prisma.$transaction([
        prisma.document.findUnique({
          where: { id },
          include: {
            _count: { select: { invoices: true } },
            events: {
              orderBy: { createdAt: 'asc' },
              select: {
                stage: true,
                status: true,
                message: true,
                durationMs: true,
                createdAt: true,
              },
            },
          },
        }),
        prisma.invoice.count({ where: { documentId: id, needsReview: true } }),
      ]);
      if (!document) return null;
      const {
        storageKey: _storageKey,
        updatedAt: _updatedAt,
        _count,
        issues,
        ...details
      } = document;
      return { ...details, issues: toIssues(issues), invoiceCount: _count.invoices, reviewCount };
    },

    async listPages(id, offset, limit) {
      const [total, items] = await prisma.$transaction([
        prisma.documentPage.count({ where: { documentId: id } }),
        prisma.documentPage.findMany({
          where: { documentId: id },
          orderBy: { pageNumber: 'asc' },
          skip: offset,
          take: limit,
          select: {
            pageNumber: true,
            sheetName: true,
            method: true,
            text: true,
            tableData: true,
            ocrConfidence: true,
            warnings: true,
          },
        }),
      ]);
      return { total, items };
    },

    async listInvoices(id, offset, limit, filter = {}) {
      const where = {
        documentId: id,
        ...(filter.needsReview === undefined ? {} : { needsReview: filter.needsReview }),
      };
      const [total, rows] = await prisma.$transaction([
        prisma.invoice.count({ where }),
        prisma.invoice.findMany({
          where,
          orderBy: { sequence: 'asc' },
          skip: offset,
          take: limit,
          omit: {
            documentId: true,
            createdAt: true,
            updatedAt: true,
            supplierKey: true,
            duplicateKey: true,
          },
        }),
      ]);
      return { total, items: rows.map(toInvoiceRecord) };
    },
  };
}
