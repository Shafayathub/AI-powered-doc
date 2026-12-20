import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Contract with packages/shared/src/queues.ts (enforced by tests/test_contract.py).
DOCUMENTS_QUEUE = "documents"
PROCESS_DOCUMENT_JOB = "process-document"
VALIDATE_DOCUMENT_JOB = "validate-document"

# src/worker/config.py -> repository root (falls back to cwd in packaged containers like Modal)
_HERE = Path(__file__).resolve()
REPO_ROOT = _HERE.parents[4] if len(_HERE.parents) > 4 else Path.cwd()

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


DEFAULT_MODELS = {"gemini": "gemini-3.5-flash-lite", "openrouter": "z-ai/glm-5.3:free"}
# Requests per UTC day we allow ourselves. OpenRouter's free tier is about 50 a day without
# credits; Gemini's free limits vary by model, so this is a conservative default.
DEFAULT_DAILY_LIMITS = {"gemini": 500, "openrouter": 45}
_DAILY_LIMIT_VARS = {"gemini": "GEMINI_DAILY_LIMIT", "openrouter": "OPENROUTER_DAILY_LIMIT"}
_API_KEY_VARS = {"gemini": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY"}
_MODEL_VARS = {"gemini": "GEMINI_MODEL", "openrouter": "OPENROUTER_MODEL"}


@dataclass(frozen=True)
class LlmProviderSettings:
    name: Literal["gemini", "openrouter"]
    api_key: str
    model: str
    daily_limit: int = 0

    def __repr__(self) -> str:  # never print the key
        return f"LlmProviderSettings(name={self.name!r}, model={self.model!r})"


@dataclass(frozen=True)
class S3Settings:
    bucket: str
    region: str = "auto"
    endpoint: str | None = None
    access_key_id: str | None = field(default=None, repr=False)
    secret_access_key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Settings:
    redis_url: str
    database_url: str
    storage_dir: Path
    concurrency: int
    ocr_dpi: int
    log_level: int
    llm_providers: tuple[LlmProviderSettings, ...] = ()
    llm_requests_per_minute: int = 10
    llm_max_calls_per_document: int = 50
    # Shared with the API: it authenticates the API's calls to the query-embedding endpoint.
    api_key: str | None = field(default=None, repr=False)
    embedding_host: str = "127.0.0.1"
    embedding_port: int = 4200
    model_cache_dir: Path = REPO_ROOT / "storage" / "models"
    s3: S3Settings | None = None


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


def parse_llm_providers(env: Mapping[str, str]) -> tuple[LlmProviderSettings, ...]:
    """Providers in LLM_PROVIDERS order; those without an API key are skipped."""
    providers: list[LlmProviderSettings] = []
    for raw in env.get("LLM_PROVIDERS", "gemini,openrouter").split(","):
        name = raw.strip().lower()
        if not name:
            continue
        if name not in DEFAULT_MODELS:
            raise RuntimeError(f"Unsupported LLM provider in LLM_PROVIDERS: {name!r}")
        key = env.get(_API_KEY_VARS[name], "").strip()
        if key:
            model = env.get(_MODEL_VARS[name], "").strip() or DEFAULT_MODELS[name]
            limit = int(env.get(_DAILY_LIMIT_VARS[name], "") or DEFAULT_DAILY_LIMITS[name])
            providers.append(LlmProviderSettings(name, key, model, limit))  # type: ignore[arg-type]
    return tuple(providers)


def parse_s3_settings(env: Mapping[str, str]) -> S3Settings | None:
    bucket = env.get("S3_BUCKET", "").strip()
    if not bucket:
        return None
    return S3Settings(
        bucket=bucket,
        region=env.get("S3_REGION", "auto").strip() or "auto",
        endpoint=env.get("S3_ENDPOINT", "").strip() or None,
        access_key_id=env.get("S3_ACCESS_KEY_ID", "").strip() or None,
        secret_access_key=env.get("S3_SECRET_ACCESS_KEY", "").strip() or None,
    )


def load_settings(
    environ: Mapping[str, str] | None = None, *, require_redis: bool = True
) -> Settings:
    env = os.environ if environ is None else environ
    redis_url = _required(env, "REDIS_URL") if require_redis else env.get("REDIS_URL", "")
    return Settings(
        redis_url=redis_url,
        database_url=to_libpq_url(_required(env, "DATABASE_URL")),
        storage_dir=resolve_storage_dir(env.get("STORAGE_DIR", "./storage")),
        concurrency=int(env.get("WORKER_CONCURRENCY", "2")),
        ocr_dpi=int(env.get("OCR_DPI", "200")),
        log_level=parse_log_level(env.get("LOG_LEVEL", "info")),
        llm_providers=parse_llm_providers(env),
        llm_requests_per_minute=int(env.get("LLM_REQUESTS_PER_MINUTE", "10")),
        llm_max_calls_per_document=int(env.get("LLM_MAX_CALLS_PER_DOCUMENT", "50")),
        api_key=env.get("API_KEY") or None,
        embedding_host=env.get("EMBEDDING_HOST", "127.0.0.1"),
        embedding_port=int(env.get("EMBEDDING_PORT", "4200")),
        model_cache_dir=resolve_storage_dir(env.get("MODEL_CACHE_DIR", "./storage/models")),
        s3=parse_s3_settings(env),
    )
