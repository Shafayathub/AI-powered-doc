import asyncio
import contextlib
import logging
import signal
import sys

from bullmq import Worker
from psycopg_pool import AsyncConnectionPool

from worker.config import DOCUMENTS_QUEUE, Settings, load_settings
from worker.extraction.ocr import RapidOcrEngine
from worker.invoices.extractor import InvoiceExtractor
from worker.jobs import DocumentProcessor
from worker.llm.client import PROVIDER_BASE_URLS, LlmClient, ProviderConfig
from worker.repository import PostgresDocumentRepository
from worker.search.backfill import backfill_pass
from worker.search.embedder import FastEmbedder
from worker.search.indexer import SearchIndexer
from worker.search.server import create_embedding_app, start_embedding_server
from worker.validation.validator import DocumentValidator

logger = logging.getLogger("worker")

# A PROCESSING document whose progress has not moved for this long is treated as abandoned.
STALL_TIMEOUT_SECONDS = 15 * 60
SWEEP_INTERVAL_SECONDS = 5 * 60
# Indexes documents processed before search existed, or whose embedding failed earlier.
BACKFILL_INTERVAL_SECONDS = 10 * 60


def build_llm_client(settings: Settings, repository: PostgresDocumentRepository) -> LlmClient:
    providers = [
        ProviderConfig(
            name=p.name,
            base_url=PROVIDER_BASE_URLS[p.name],
            api_key=p.api_key,
            model=p.model,
            requests_per_minute=settings.llm_requests_per_minute,
            daily_limit=p.daily_limit,
        )
        for p in settings.llm_providers
    ]
    client = LlmClient(providers, cache=repository)
    if client.configured:
        logger.info("Invoice extraction models: %s", client.describe)
    else:
        logger.warning("No LLM API key set: invoices will be extracted with rules only")
    return client


async def sweep_stalled_documents(repository: PostgresDocumentRepository) -> None:
    while True:
        try:
            if failed := await repository.fail_stalled(STALL_TIMEOUT_SECONDS):
                logger.warning("Marked %d stalled document(s) as failed: %s", len(failed), failed)
        except Exception:
            logger.warning("Stalled-document sweep failed", exc_info=True)
        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)


async def backfill_search_index(
    repository: PostgresDocumentRepository, embedder: FastEmbedder, indexer: SearchIndexer
) -> None:
    model_ready = False
    while True:
        try:
            if not model_ready:
                # Downloads the model on the very first run (~220 MB), then loads it from disk.
                await asyncio.to_thread(embedder.load)
                model_ready = True
                logger.info("Embedding model ready: %s", embedder.model_name)
            report = await backfill_pass(repository, indexer)
            if report.indexed or report.failed:
                logger.info(
                    "Search backfill: %d document(s) indexed, %d to retry later",
                    report.indexed,
                    len(report.failed),
                )
        except Exception:
            # Until the model loads, new documents are still indexed for keyword search.
            logger.warning("Search backfill could not run; retrying later", exc_info=True)
        await asyncio.sleep(BACKFILL_INTERVAL_SECONDS)


def install_stop_handlers(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            # Windows event loops do not support add_signal_handler.
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))


async def main() -> None:
    settings = load_settings()
    if not settings.redis_url:
        raise RuntimeError("REDIS_URL is not set")
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # httpx logs every request at INFO; keep model calls out of the normal log.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    pool = AsyncConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=settings.concurrency + 2,
        # Prisma stores timestamps as UTC in "timestamp without time zone" columns.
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
        invoice_extractor=InvoiceExtractor(repository, llm, settings.llm_max_calls_per_document),
        validator=DocumentValidator(repository),
        indexer=indexer,
        s3=settings.s3,
    )
    worker = Worker(
        DOCUMENTS_QUEUE,
        processor,
        {"connection": settings.redis_url, "concurrency": settings.concurrency},
    )
    logger.info(
        "Worker listening on queue '%s' (concurrency %d, storage %s)",
        DOCUMENTS_QUEUE,
        settings.concurrency,
        settings.storage_dir,
    )

    embedding_server = None
    if settings.api_key:
        embedding_server = await start_embedding_server(
            create_embedding_app(embedder, settings.api_key),
            settings.embedding_host,
            settings.embedding_port,
        )
        logger.info(
            "Query embeddings on http://%s:%d/embed",
            settings.embedding_host,
            settings.embedding_port,
        )
    else:
        logger.warning("API_KEY is not set: semantic search queries are disabled")

    stop = asyncio.Event()
    install_stop_handlers(stop)
    background = [
        asyncio.create_task(sweep_stalled_documents(repository)),
        asyncio.create_task(backfill_search_index(repository, embedder, indexer)),
    ]
    try:
        await stop.wait()
    finally:
        logger.info("Shutting down worker")
        for task in background:
            task.cancel()
        if embedding_server is not None:
            await embedding_server.cleanup()
        await worker.close()
        await llm.aclose()
        await pool.close()


def run() -> None:
    # psycopg's async driver cannot use the Proactor loop that Windows uses by default.
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main(), loop_factory=loop_factory)


if __name__ == "__main__":
    run()
