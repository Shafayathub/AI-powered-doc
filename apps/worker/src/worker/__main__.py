import asyncio
import contextlib
import logging
import signal
import sys

from bullmq import Worker
from psycopg_pool import AsyncConnectionPool

from worker.config import DOCUMENTS_QUEUE, load_settings
from worker.extraction.ocr import RapidOcrEngine
from worker.jobs import DocumentProcessor
from worker.repository import PostgresDocumentRepository

logger = logging.getLogger("worker")

# A PROCESSING document whose progress has not moved for this long is treated as abandoned.
STALL_TIMEOUT_SECONDS = 15 * 60
SWEEP_INTERVAL_SECONDS = 5 * 60


async def sweep_stalled_documents(repository: PostgresDocumentRepository) -> None:
    while True:
        try:
            if failed := await repository.fail_stalled(STALL_TIMEOUT_SECONDS):
                logger.warning("Marked %d stalled document(s) as failed: %s", len(failed), failed)
        except Exception:
            logger.warning("Stalled-document sweep failed", exc_info=True)
        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)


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
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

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
    processor = DocumentProcessor(
        repository,
        settings.storage_dir,
        RapidOcrEngine(),
        settings.ocr_dpi,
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

    stop = asyncio.Event()
    install_stop_handlers(stop)
    sweeper = asyncio.create_task(sweep_stalled_documents(repository))
    try:
        await stop.wait()
    finally:
        logger.info("Shutting down worker")
        sweeper.cancel()
        await worker.close()
        await pool.close()


def run() -> None:
    # psycopg's async driver cannot use the Proactor loop that Windows uses by default.
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main(), loop_factory=loop_factory)


if __name__ == "__main__":
    run()
