import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('server-only', () => ({}));

const { GET, POST } = await import('../src/app/api/v1/[...path]/route');

const context = (path: string[]) => ({ params: Promise.resolve({ path }) });

describe('API proxy', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubEnv('API_URL', 'http://api.test');
    vi.stubEnv('API_KEY', 'secret-key');
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockResolvedValue(
      new Response('{"ok":true}', { status: 200, headers: { 'content-type': 'application/json' } }),
    );
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    fetchMock.mockReset();
  });

  it('forwards allowed resources with the API key and the query string', async () => {
    const response = await GET(
      new Request('http://web.test/api/v1/search?q=toner&mode=semantic'),
      context(['search']),
    );
    expect(response.status).toBe(200);
    const [url, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(String(url)).toBe('http://api.test/api/v1/search?q=toner&mode=semantic');
    expect(new Headers(init.headers).get('x-api-key')).toBe('secret-key');
  });

  it('refuses resources the UI does not use, without calling the API', async () => {
    const response = await GET(new Request('http://web.test/api/v1/health'), context(['health']));
    expect(response.status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('rejects path traversal', async () => {
    const response = await GET(
      new Request('http://web.test/api/v1/documents/..'),
      context(['documents', '..']),
    );
    expect(response.status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('reports an unreachable API as 502 without leaking details', async () => {
    fetchMock.mockRejectedValue(new Error('connect ECONNREFUSED'));
    const response = await POST(
      new Request('http://web.test/api/v1/documents/1/approve', { method: 'POST', body: '{}' }),
      context(['documents', '1', 'approve']),
    );
    expect(response.status).toBe(502);
    expect(JSON.stringify(await response.json())).not.toContain('ECONNREFUSED');
  });
});

describe('API proxy cross-site protection', () => {
  beforeEach(() => {
    vi.stubEnv('API_URL', 'http://api.test');
    vi.stubEnv('API_KEY', 'secret-key');
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('refuses state-changing requests from another site', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const request = new Request('http://web.test/api/v1/documents/1/approve', {
      method: 'POST',
      body: '{}',
      headers: { 'sec-fetch-site': 'cross-site' },
    });
    const response = await POST(request, context(['documents', '1', 'approve']));
    expect(response.status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
