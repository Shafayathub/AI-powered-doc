import type { DocumentQueue } from '../documents/types.js';

export interface WebhookQueueOptions {
  webhookUrl: string;
  apiKey: string;
  qstashToken?: string;
  fetchImpl?: typeof fetch;
}

/**
 * Triggers the serverless worker over HTTP (directly or through Upstash QStash)
 * when running without a persistent BullMQ worker process.
 */
export function createWebhookDocumentQueue({
  webhookUrl,
  apiKey,
  qstashToken,
  fetchImpl = fetch,
}: WebhookQueueOptions): DocumentQueue {
  const targetUrl = qstashToken
    ? `https://qstash.upstash.io/v2/publish/${webhookUrl}`
    : webhookUrl;

  return {
    async enqueue(documentId, kind = 'process') {
      const headers: Record<string, string> = {
        'content-type': 'application/json',
      };
      if (qstashToken) {
        headers.authorization = `Bearer ${qstashToken}`;
        headers['upstash-forward-x-api-key'] = apiKey;
      } else {
        headers['x-api-key'] = apiKey;
      }

      const response = await fetchImpl(targetUrl, {
        method: 'POST',
        headers,
        body: JSON.stringify({ documentId, kind }),
        signal: AbortSignal.timeout(10_000),
      });
      if (!response.ok) {
        const text = await response.text().catch(() => '');
        throw new Error(`Worker webhook failed (${response.status}): ${text}`);
      }
    },
  };
}

