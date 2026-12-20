import { DOCUMENT_JOB_NAMES, type DocumentJob } from '@repo/shared';
import type { Queue } from 'bullmq';
import type { DocumentQueue } from '../documents/types.js';

const DAY_SECONDS = 24 * 60 * 60;

export function createBullmqDocumentQueue(queue: Queue<DocumentJob>): DocumentQueue {
  return {
    async enqueue(documentId, kind = 'process') {
      await queue.add(
        kind === 'validate' ? DOCUMENT_JOB_NAMES.validate : DOCUMENT_JOB_NAMES.process,
        { documentId },
        {
          // The first run uses the document id, so a retried upload never queues it twice.
          // Later runs need their own id: BullMQ ignores an id it still remembers.
          jobId: kind === 'process' ? documentId : `${kind}-${documentId}-${Date.now()}`,
          attempts: 3,
          backoff: { type: 'exponential', delay: 5_000 },
          removeOnComplete: { age: 7 * DAY_SECONDS, count: 1_000 },
          removeOnFail: { age: 30 * DAY_SECONDS },
        },
      );
    },
  };
}
