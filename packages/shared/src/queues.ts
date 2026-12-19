import { z } from 'zod';

export const QUEUE_NAMES = {
  documents: 'documents',
} as const;

export type QueueName = (typeof QUEUE_NAMES)[keyof typeof QUEUE_NAMES];

export const DOCUMENT_JOB_NAMES = {
  process: 'process-document',
} as const;

export const documentJobSchema = z.object({
  documentId: z.uuid(),
});

export type DocumentJob = z.infer<typeof documentJobSchema>;
