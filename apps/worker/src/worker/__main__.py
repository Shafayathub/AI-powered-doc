import asyncio
import contextlib
import logging
import signal

from bullmq import Worker

from worker.config import DOCUMENTS_QUEUE, load_settings
from worker.jobs import process_document

logger = logging.getLogger("worker")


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

    worker = Worker(
        DOCUMENTS_QUEUE,
        process_document,
        {"connection": settings.redis_url, "concurrency": settings.concurrency},
    )
    logger.info("Worker listening on queue '%s'", DOCUMENTS_QUEUE)

    stop = asyncio.Event()
    install_stop_handlers(stop)
    try:
        await stop.wait()
    finally:
        logger.info("Shutting down worker")
        await worker.close()


def run() -> None:
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())


if __name__ == "__main__":
    run()
