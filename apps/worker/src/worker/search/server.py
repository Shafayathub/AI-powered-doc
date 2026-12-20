"""Query embeddings for the API's semantic search.

The API is TypeScript; the model lives here, so queries and indexed chunks are embedded by
exactly the same model. Listens on localhost by default and requires the shared API key.
"""

import asyncio
import hmac
import logging
from typing import Any

from aiohttp import web

from worker.search.embedder import EMBEDDING_DIMENSIONS, Embedder

logger = logging.getLogger(__name__)

MAX_TEXTS = 16
MAX_TEXT_CHARS = 2_000
MAX_BODY_BYTES = 64 * 1024

EMBEDDER_KEY = web.AppKey("embedder", Embedder)
TOKEN_KEY = web.AppKey("token", str)


def _error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


async def _embed(request: web.Request) -> web.Response:
    supplied = request.headers.get("x-api-key", "")
    # errors="replace": odd header bytes must give 401, not an encoding error (500).
    if not hmac.compare_digest(
        supplied.encode("utf-8", "replace"), request.app[TOKEN_KEY].encode("utf-8", "replace")
    ):
        return _error(401, "Missing or invalid API key")
    try:
        body: Any = await request.json()
    except ValueError:
        return _error(400, "Body must be JSON")
    texts = body.get("texts") if isinstance(body, dict) else None
    if (
        not isinstance(texts, list)
        or not 1 <= len(texts) <= MAX_TEXTS
        or not all(
            isinstance(t, str) and len(t.strip()) > 0 and len(t) <= MAX_TEXT_CHARS for t in texts
        )
    ):
        return _error(
            400,
            f"'texts' must be 1-{MAX_TEXTS} non-empty strings of at most {MAX_TEXT_CHARS} chars",
        )
    embedder = request.app[EMBEDDER_KEY]
    try:
        vectors = await asyncio.to_thread(embedder.embed, texts)
    except Exception:
        logger.exception("Query embedding failed")
        return _error(503, "The embedding model is unavailable")
    return web.json_response(
        {"model": embedder.model_name, "dimensions": EMBEDDING_DIMENSIONS, "vectors": vectors}
    )


async def _health(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


def create_embedding_app(embedder: Embedder, token: str) -> web.Application:
    if len(token) < 16:
        raise ValueError("The embedding endpoint needs the API key (at least 16 characters)")
    app = web.Application(client_max_size=MAX_BODY_BYTES)
    app[EMBEDDER_KEY] = embedder
    app[TOKEN_KEY] = token
    app.router.add_post("/embed", _embed)
    app.router.add_get("/health", _health)
    return app


async def start_embedding_server(app: web.Application, host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    return runner
