"""Modal serverless entrypoint for the doc-intel Python worker.

Exposes:
  - GET  /health   Health check
  - POST /embed    Query embeddings for the API's semantic search (EMBEDDING_URL)
  - POST /process  Document processing webhook (WORKER_WEBHOOK_URL / Upstash QStash)

Deploy with:
  modal deploy apps/worker/modal_app.py
"""

from __future__ import annotations

import asyncio
import hmac
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import modal

app = modal.App("doc-intel-worker")

model_volume = modal.Volume.from_name("doc-intel-models", create_if_missing=True)
WORKER_SRC = Path(__file__).resolve().parent / "src" / "worker"

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("libgl1", "libglib2.0-0")
    .pip_install(
        "aiohttp>=3.14,<4",
        "boto3>=1.35",
        "bullmq>=3.7,<4",
        "charset-normalizer>=3.4",
        "fastapi[standard]>=0.115",
        "fastembed>=0.10,<0.11",
        "httpx>=0.28,<1",
        "onnxruntime>=1.20",
        "opencv-python-headless>=4.10",
        "openpyxl>=3.1,<4",
        "pillow>=11",
        "psycopg-pool>=3.2,<4",
        "psycopg[binary]>=3.2,<4",
        "pydantic>=2.10,<3",
        "pypdfium2>=5,<6",
        "rapidocr>=3.10,<4",
        "xlrd>=2,<3",
    )
    .add_local_dir(WORKER_SRC, remote_path="/root/worker", copy=True)
)


def _check_api_key(supplied: str, expected: str | None) -> bool:
    if not expected or len(expected) < 16:
        return False
    return hmac.compare_digest(
        supplied.encode("utf-8", "replace"),
        expected.encode("utf-8", "replace"),
    )


@app.function(
    image=image,
    secrets=[modal.Secret.from_name("doc-intel-secrets")],
    volumes={"/models": model_volume},
    timeout=600,
)
@modal.asgi_app()
def web_app() -> Any:
    from fastapi import FastAPI, Header, HTTPException
    from psycopg_pool import AsyncConnectionPool
    from pydantic import BaseModel

    from worker.__main__ import build_llm_client
    from worker.config import PROCESS_DOCUMENT_JOB, VALIDATE_DOCUMENT_JOB, load_settings
    from worker.extraction.ocr import RapidOcrEngine
    from worker.invoices.extractor import InvoiceExtractor
    from worker.jobs import DocumentProcessor, HttpJob
    from worker.repository import PostgresDocumentRepository
    from worker.search.embedder import EMBEDDING_DIMENSIONS, FastEmbedder
    from worker.search.indexer import SearchIndexer
    from worker.search.server import MAX_TEXT_CHARS, MAX_TEXTS
    from worker.validation.validator import DocumentValidator

    settings = load_settings(require_redis=False)
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    state: dict[str, Any] = {}
    init_lock = asyncio.Lock()

    async def get_runtime() -> dict[str, Any]:
        if state:
            return state
        async with init_lock:
            if state:
                return state
            pool = AsyncConnectionPool(
                settings.database_url,
                min_size=1,
                max_size=settings.concurrency + 2,
                kwargs={"options": "-c timezone=UTC"},
                check=AsyncConnectionPool.check_connection,
                open=False,
            )
            await pool.open(wait=True)
            repository = PostgresDocumentRepository(pool)
            llm = build_llm_client(settings, repository)
            embedder = FastEmbedder(settings.model_cache_dir)
            indexer = SearchIndexer(repository, embedder)
            processor = DocumentProcessor(
                repository,
                settings.storage_dir,
                RapidOcrEngine(),
                settings.ocr_dpi,
                invoice_extractor=InvoiceExtractor(
                    repository, llm, settings.llm_max_calls_per_document
                ),
                validator=DocumentValidator(repository),
                indexer=indexer,
                s3=settings.s3,
            )
            state.update(
                pool=pool,
                llm=llm,
                embedder=embedder,
                processor=processor,
            )
            return state

    @asynccontextmanager
    async def lifespan(_app: FastAPI):  # type: ignore[no-untyped-def]
        yield
        if "llm" in state:
            await state["llm"].aclose()
        if "pool" in state:
            await state["pool"].close()

    api = FastAPI(title="doc-intel-worker", lifespan=lifespan)

    class EmbedRequest(BaseModel):
        texts: list[str]

    class ProcessRequest(BaseModel):
        documentId: str
        kind: str = "process"

    @api.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @api.post("/embed")
    async def embed(
        body: EmbedRequest, x_api_key: str = Header(default="")
    ) -> dict[str, Any]:
        if not _check_api_key(x_api_key, settings.api_key):
            raise HTTPException(status_code=401, detail="Missing or invalid API key")
        if (
            not 1 <= len(body.texts) <= MAX_TEXTS
            or not all(
                isinstance(t, str) and len(t.strip()) > 0 and len(t) <= MAX_TEXT_CHARS
                for t in body.texts
            )
        ):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"'texts' must be 1-{MAX_TEXTS} non-empty strings "
                    f"of at most {MAX_TEXT_CHARS} chars"
                ),
            )
        rt = await get_runtime()
        embedder: FastEmbedder = rt["embedder"]
        vectors = await asyncio.to_thread(embedder.embed, body.texts)
        return {
            "model": embedder.model_name,
            "dimensions": EMBEDDING_DIMENSIONS,
            "vectors": vectors,
        }

    @api.post("/process")
    async def process(
        body: ProcessRequest, x_api_key: str = Header(default="")
    ) -> dict[str, Any]:
        if not _check_api_key(x_api_key, settings.api_key):
            raise HTTPException(status_code=401, detail="Missing or invalid API key")
        job_name = VALIDATE_DOCUMENT_JOB if body.kind == "validate" else PROCESS_DOCUMENT_JOB
        rt = await get_runtime()
        processor: DocumentProcessor = rt["processor"]
        return await processor(HttpJob(name=job_name, data={"documentId": body.documentId}))

    return api
