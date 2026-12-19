import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass

# Contract with packages/shared/src/queues.ts (enforced by tests/test_contract.py).
DOCUMENTS_QUEUE = "documents"
PROCESS_DOCUMENT_JOB = "process-document"

# LOG_LEVEL is shared with the API, which uses pino level names.
_LOG_LEVELS = {
    "fatal": logging.CRITICAL,
    "error": logging.ERROR,
    "warn": logging.WARNING,
    "warning": logging.WARNING,
    "info": logging.INFO,
    "debug": logging.DEBUG,
    "trace": logging.DEBUG,
    "silent": logging.CRITICAL + 10,
}


@dataclass(frozen=True)
class Settings:
    redis_url: str
    concurrency: int
    log_level: int


def parse_log_level(value: str) -> int:
    try:
        return _LOG_LEVELS[value.strip().lower()]
    except KeyError:
        raise RuntimeError(f"Unsupported LOG_LEVEL: {value!r}") from None


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    redis_url = env.get("REDIS_URL")
    if not redis_url:
        raise RuntimeError("REDIS_URL is not set")
    return Settings(
        redis_url=redis_url,
        concurrency=int(env.get("WORKER_CONCURRENCY", "2")),
        log_level=parse_log_level(env.get("LOG_LEVEL", "info")),
    )
