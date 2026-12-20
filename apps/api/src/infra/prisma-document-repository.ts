import type { PrismaClient } from '@repo/db';
import { toInvoiceRecord } from '../documents/invoices.js';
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
      const document = await prisma.document.findUnique({
        where: { id },
        include: {
          _count: { select: { invoices: true } },
          events: {
            orderBy: { createdAt: 'asc' },
            select: { stage: true, status: true, message: true, durationMs: true, createdAt: true },
          },
        },
      });
      if (!document) return null;
      const { storageKey: _storageKey, updatedAt: _updatedAt, _count, ...details } = document;
      return { ...details, invoiceCount: _count.invoices };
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

    async listInvoices(id, offset, limit) {
      const [total, rows] = await prisma.$transaction([
        prisma.invoice.count({ where: { documentId: id } }),
        prisma.invoice.findMany({
          where: { documentId: id },
          orderBy: { sequence: 'asc' },
          skip: offset,
          take: limit,
          omit: { documentId: true, createdAt: true, updatedAt: true },
        }),
      ]);
      return { total, items: rows.map(toInvoiceRecord) };
    },
  };
}
