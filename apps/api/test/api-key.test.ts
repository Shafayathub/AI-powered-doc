import request from 'supertest';
import { describe, expect, it } from 'vitest';
import { createTestContext, TEST_API_KEY } from './helpers.js';

async function buildTestApp() {
  return (await createTestContext()).app;
}

describe('API key protection on /api/v1', () => {
  it('rejects requests without an API key', async () => {
    const res = await request(await buildTestApp()).get('/api/v1/anything');
    expect(res.status).toBe(401);
    expect(res.body.error.message).toBe('Missing or invalid API key');
  });

  it('rejects requests with a wrong API key', async () => {
    const res = await request(await buildTestApp())
      .get('/api/v1/anything')
      .set('x-api-key', 'wrong');
    expect(res.status).toBe(401);
  });

  it('lets requests with the correct API key through to routing', async () => {
    const res = await request(await buildTestApp())
      .get('/api/v1/anything')
      .set('x-api-key', TEST_API_KEY);
    expect(res.status).toBe(404);
  });
});

describe('security headers', () => {
  it('does not advertise the framework', async () => {
    const res = await request(await buildTestApp()).get('/health');
    expect(res.headers['x-powered-by']).toBeUndefined();
  });
});
