import 'server-only';

/**
 * Server-side proxy to the REST API: the browser calls /api/v1/..., and this handler adds the
 * API key, which therefore never reaches the browser. Only the resources the UI needs are
 * forwarded.
 */
const ALLOWED_ROOTS = new Set(['documents', 'invoices', 'search']);
const REQUEST_TIMEOUT_MS = 120_000;

async function forward(request: Request, path: string[]): Promise<Response> {
  const apiUrl = process.env.API_URL;
  const apiKey = process.env.API_KEY;
  if (!apiUrl || !apiKey) {
    return Response.json(
      { error: { message: 'API_URL and API_KEY must be set' } },
      { status: 500 },
    );
  }
  // Browsers mark cross-site requests; a page on another site must not upload, edit or approve here.
  const fetchSite = request.headers.get('sec-fetch-site');
  if (
    request.method !== 'GET' &&
    fetchSite &&
    fetchSite !== 'same-origin' &&
    fetchSite !== 'none'
  ) {
    return Response.json({ error: { message: 'Cross-site request refused' } }, { status: 403 });
  }
  if (!ALLOWED_ROOTS.has(path[0] ?? '') || path.some((part) => part === '..' || part === '')) {
    return Response.json({ error: { message: 'Not found' } }, { status: 404 });
  }

  const target = new URL(`/api/v1/${path.map(encodeURIComponent).join('/')}`, apiUrl);
  target.search = new URL(request.url).search;
  const headers = new Headers({ 'x-api-key': apiKey });
  const contentType = request.headers.get('content-type');
  if (contentType) headers.set('content-type', contentType);

  const hasBody = request.method !== 'GET' && request.method !== 'HEAD';
  try {
    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? request.body : undefined,
      // Streams uploads through instead of buffering them in memory.
      ...(hasBody ? { duplex: 'half' } : {}),
      cache: 'no-store',
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    } as RequestInit);
    return new Response(upstream.body, {
      status: upstream.status,
      headers: { 'content-type': upstream.headers.get('content-type') ?? 'application/json' },
    });
  } catch (error) {
    console.error('API proxy request failed', error);
    return Response.json(
      { error: { message: 'The API is not reachable. Is it running?' } },
      { status: 502 },
    );
  }
}

type Context = { params: Promise<{ path: string[] }> };

export async function GET(request: Request, { params }: Context) {
  return forward(request, (await params).path);
}

export async function POST(request: Request, { params }: Context) {
  return forward(request, (await params).path);
}

export async function PATCH(request: Request, { params }: Context) {
  return forward(request, (await params).path);
}
