import { describe, expect, it } from 'vitest';
import { documentJobSchema } from '../src/queues.js';

describe('documentJobSchema', () => {
  it('accepts a payload with a UUID document id', () => {
    const payload = { documentId: '7f2c1a4e-9b3d-4c8a-a1f0-2d6e5b8c9a10' };
    expect(documentJobSchema.parse(payload)).toEqual(payload);
  });

  it('rejects a payload whose document id is not a UUID', () => {
    expect(documentJobSchema.safeParse({ documentId: 'not-a-uuid' }).success).toBe(false);
  });
});
