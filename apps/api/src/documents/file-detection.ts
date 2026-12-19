import { open } from 'node:fs/promises';
import path from 'node:path';
import type { DocumentKind } from '@repo/shared';
import { fileTypeFromFile } from 'file-type';

export interface DetectedFile {
  kind: DocumentKind;
  mimeType: string;
  extension: string;
}

const BY_SIGNATURE: Record<string, Omit<DetectedFile, 'extension'>> = {
  pdf: { kind: 'PDF', mimeType: 'application/pdf' },
  jpg: { kind: 'IMAGE', mimeType: 'image/jpeg' },
  png: { kind: 'IMAGE', mimeType: 'image/png' },
  tif: { kind: 'IMAGE', mimeType: 'image/tiff' },
  xlsx: {
    kind: 'SPREADSHEET',
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  },
};

const CSV_SNIFF_BYTES = 8192;

async function looksLikeText(filePath: string): Promise<boolean> {
  const handle = await open(filePath, 'r');
  try {
    const buffer = Buffer.alloc(CSV_SNIFF_BYTES);
    const { bytesRead } = await handle.read(buffer, 0, CSV_SNIFF_BYTES, 0);
    return bytesRead > 0 && !buffer.subarray(0, bytesRead).includes(0);
  } finally {
    await handle.close();
  }
}

/**
 * Identifies a supported upload from its content (magic bytes), not its name.
 * Returns null for anything the pipeline cannot process.
 */
export async function detectFile(
  filePath: string,
  originalName: string,
): Promise<DetectedFile | null> {
  const nameExtension = path.extname(originalName).slice(1).toLowerCase();
  const signature = await fileTypeFromFile(filePath);

  if (signature) {
    const match = BY_SIGNATURE[signature.ext];
    if (match) return { ...match, extension: signature.ext };
    // Legacy .xls files are generic OLE containers; the worker confirms the workbook.
    if (signature.ext === 'cfb' && nameExtension === 'xls') {
      return { kind: 'SPREADSHEET', mimeType: 'application/vnd.ms-excel', extension: 'xls' };
    }
    return null;
  }

  if (nameExtension === 'csv' && (await looksLikeText(filePath))) {
    return { kind: 'CSV', mimeType: 'text/csv', extension: 'csv' };
  }
  return null;
}
