import type { InvoiceRecord } from '../src/documents/types.js';

/** Minimal byte sequences that carry each format's magic signature. */
export const PDF_BYTES = Buffer.from('%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n');
export const PNG_BYTES = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg==',
  'base64',
);
export const JPEG_BYTES = Buffer.concat([
  Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]),
  Buffer.from('JFIF\0'),
  Buffer.alloc(64),
]);
export const TIFF_BYTES = Buffer.concat([Buffer.from([0x49, 0x49, 0x2a, 0x00]), Buffer.alloc(64)]);
export const OLE_BYTES = Buffer.concat([
  Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]),
  Buffer.alloc(504),
]);
export const CSV_BYTES = Buffer.from('invoice_number,total\nINV-1,100.00\n');
export const EXE_BYTES = Buffer.concat([Buffer.from('MZ'), Buffer.alloc(128)]);

/** An extracted invoice as the API returns it; override any field. */
export function invoiceRecord(
  sequence: number,
  overrides: Partial<InvoiceRecord> = {},
): InvoiceRecord {
  return {
    id: `00000000-0000-4000-8000-00000000000${sequence}`,
    sequence,
    pageStart: sequence,
    pageEnd: sequence,
    sheetName: null,
    sourceRows: [],
    method: 'LLM',
    model: 'gemini/gemini-3.5-flash-lite',
    invoiceNumber: `INV-${sequence}`,
    invoiceDate: '2024-03-15',
    dueDate: null,
    supplierName: 'ACME Supplies Ltd',
    supplierAddress: null,
    supplierTaxId: null,
    customerName: null,
    customerAddress: null,
    poNumber: null,
    currency: 'USD',
    subtotal: '1000',
    taxAmount: '200.5',
    totalAmount: '1200.5',
    lineItems: [],
    fieldStatus: { invoiceNumber: { status: 'extracted', source: 'llm' } },
    warnings: [],
    issues: [],
    needsReview: false,
    approvedAt: null,
    approvalNote: null,
    ...overrides,
  };
}
