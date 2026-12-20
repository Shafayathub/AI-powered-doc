import { Writable } from 'node:stream';
import request from 'supertest';
import { describe, expect, it } from 'vitest';
import { createApp } from '../src/app.js';
import { createLocalStorage } from '../src/documents/storage.js';
import { createLogger } from '../src/logger.js';
import { InMemoryDocuments, TEST_API_KEY } from './helpers.js';
import { createSearchService } from '../src/search/service.js';
import { FakeQueryEmbedder, FakeSearchRepository } from './search-fakes.js';
import os from 'node:os';
import path from 'node:path';

describe('request logging', () => {
  it('never writes the API key or auth headers to the log', async () => {
    let output = '';
    const sink = new Writable({
      write(chunk: Buffer, _encoding, callback) {
        output += chunk.toString();
        callback();
      },
    });
    const app = createApp({
      apiKey: TEST_API_KEY,
      corsOrigin: 'http://localhost:3000',
      healthChecks: [],
      documents: {
        repository: new InMemoryDocuments(),
        review: new InMemoryDocuments(),
        queue: new InMemoryDocuments(),
        storage: await createLocalStorage(path.join(os.tmpdir(), 'doc-intel-logging-test')),
        maxUploadBytes: 1024,
        maxFilesPerUpload: 1,
      },
      search: createSearchService(new FakeSearchRepository(), new FakeQueryEmbedder()),
      logger: createLogger('info', sink),
    });

    await request(app)
      .get('/api/v1/anything')
      .set('x-api-key', TEST_API_KEY)
      .set('authorization', 'Bearer secret-token')
      .set('cookie', 'session=secret-cookie');

    expect(output).toContain('[redacted]');
    expect(output).not.toContain(TEST_API_KEY);
    expect(output).not.toContain('secret-token');
    expect(output).not.toContain('secret-cookie');
  });
});
