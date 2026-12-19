import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Contract with packages/shared/src/queues.ts (enforced by tests/test_contract.py).
DOCUMENTS_QUEUE = "documents"
PROCESS_DOCUMENT_JOB = "process-document"

# src/worker/config.py -> repository root
REPO_ROOT = Path(__file__).resolve().parents[4]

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
    database_url: str
    storage_dir: Path
    concurrency: int
    ocr_dpi: int
    log_level: int


def parse_log_level(value: str) -> int:
    try:
        return _LOG_LEVELS[value.strip().lower()]
    except KeyError:
        raise RuntimeError(f"Unsupported LOG_LEVEL: {value!r}") from None


def to_libpq_url(url: str) -> str:
    """Drops Prisma-only query parameters (e.g. ?schema=) that libpq rejects."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "schema"]
    return urlunsplit(parts._replace(query=urlencode(query)))


def resolve_storage_dir(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (REPO_ROOT / path).resolve()


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set")
    return value


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    return Settings(
        redis_url=_required(env, "REDIS_URL"),
        database_url=to_libpq_url(_required(env, "DATABASE_URL")),
        storage_dir=resolve_storage_dir(env.get("STORAGE_DIR", "./storage")),
        concurrency=int(env.get("WORKER_CONCURRENCY", "2")),
        ocr_dpi=int(env.get("OCR_DPI", "200")),
        log_level=parse_log_level(env.get("LOG_LEVEL", "info")),
    )
