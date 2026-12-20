"""Calls free-tier chat models through OpenAI-compatible endpoints, with fallbacks.

Providers are tried in order. Each is rate-limited on our side, retried on transient
errors (429, 5xx, timeouts), cooled down when its quota runs out, and switched off for
the process when its key or model is rejected. Responses are validated, then cached so
re-running a document never spends quota twice.
"""

import asyncio
import datetime as dt
import hashlib
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)
_MAX_RETRY_AFTER_SECONDS = 30.0
_QUOTA_COOLDOWN_SECONDS = 300.0
# 403/404 can be one document's problem (moderation) or a brief outage: pause, don't disable.
_REFUSAL_COOLDOWN_SECONDS = 1800.0
_DAILY_QUOTA = re.compile(r"per\s*day|perday|daily|requests_per_day", re.IGNORECASE)
_BAD_KEY = re.compile(r"api[\s_-]*key|API_KEY_INVALID|unauthori[sz]ed", re.IGNORECASE)
_SCHEMA_UNSUPPORTED = re.compile(r"response_format|json_schema|structured", re.IGNORECASE)


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    base_url: str
    api_key: str
    model: str
    requests_per_minute: int = 10
    # Our own cap on requests per UTC day, to stay inside the free tier (0 = no cap).
    daily_limit: int = 0

    def __repr__(self) -> str:  # never print the key
        return f"ProviderConfig(name={self.name!r}, model={self.model!r})"


PROVIDER_BASE_URLS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openrouter": "https://openrouter.ai/api/v1",
}


@dataclass(frozen=True)
class CachedResponse:
    provider: str
    model: str
    data: dict[str, Any]


@dataclass(frozen=True)
class LlmResult[T: BaseModel]:
    value: T
    provider: str
    model: str
    cached: bool
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: int | None = None

    @property
    def label(self) -> str:
        return f"{self.provider}/{self.model}"


class ResponseCache(Protocol):
    async def get_llm_response(self, cache_key: str) -> CachedResponse | None: ...

    async def put_llm_response(
        self,
        cache_key: str,
        provider: str,
        model: str,
        data: dict[str, Any],
        prompt_tokens: int | None,
        completion_tokens: int | None,
        latency_ms: int | None,
    ) -> None: ...


class LlmUnavailableError(Exception):
    """No configured provider could produce a valid response."""


class _ProviderFailedError(Exception):
    pass


def cache_key(*parts: str) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()


def parse_json_content(content: str) -> Any:
    match = _FENCE.match(content)
    return json.loads(match.group(1) if match else content)


class _ProviderState:
    def __init__(self, config: ProviderConfig) -> None:
        self.config = config
        self.disabled_reason: str | None = None
        self.cooldown_until = 0.0
        self.next_slot = 0.0
        self.lock = asyncio.Lock()
        self.json_schema_supported = True
        self.day: dt.date | None = None
        self.requests_today = 0

    def usable(self, now: float) -> bool:
        return (
            self.disabled_reason is None
            and now >= self.cooldown_until
            and not self.daily_limit_reached()
        )

    def daily_limit_reached(self) -> bool:
        self._roll_day()
        return 0 < self.config.daily_limit <= self.requests_today

    def count_request(self) -> None:
        self._roll_day()
        self.requests_today += 1

    def _roll_day(self) -> None:
        today = dt.datetime.now(dt.UTC).date()
        if self.day != today:
            self.day, self.requests_today = today, 0


def _seconds_until_utc_midnight() -> float:
    now = dt.datetime.now(dt.UTC)
    tomorrow = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(), dt.UTC)
    return (tomorrow - now).total_seconds()


def _retry_after(response: httpx.Response, attempt: int) -> float:
    header = response.headers.get("retry-after")
    try:
        delay = float(header) if header else 2.0**attempt
    except ValueError:
        delay = 2.0**attempt
    return min(max(delay, 0.5), _MAX_RETRY_AFTER_SECONDS)


class LlmClient:
    def __init__(
        self,
        providers: list[ProviderConfig],
        cache: ResponseCache | None = None,
        http: httpx.AsyncClient | None = None,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._providers = [_ProviderState(p) for p in providers if p.api_key]
        self._cache = cache
        self._http = http or httpx.AsyncClient(timeout=timeout_seconds)
        self._max_retries = max_retries
        self._sleep = sleep
        self._clock = clock

    @property
    def configured(self) -> bool:
        return any(p.disabled_reason is None for p in self._providers)

    @property
    def describe(self) -> str:
        return ", ".join(f"{p.config.name}/{p.config.model}" for p in self._providers) or "none"

    async def aclose(self) -> None:
        await self._http.aclose()

    async def complete_json[T: BaseModel](
        self,
        *,
        system: str,
        user: str,
        response_model: type[T],
        key: str,
    ) -> LlmResult[T]:
        if self._cache is not None:
            cached = await self._cache.get_llm_response(key)
            if cached is not None:
                try:
                    value = response_model.model_validate(cached.data)
                    return LlmResult(value, cached.provider, cached.model, cached=True)
                except ValidationError:
                    logger.warning("Ignoring cached response that no longer validates")

        errors: list[str] = []
        for provider in self._providers:
            if not provider.usable(self._clock()):
                continue
            try:
                result = await self._call(provider, system, user, response_model)
            except _ProviderFailedError as error:
                errors.append(f"{provider.config.name}: {error}")
                continue
            if self._cache is not None and _worth_caching(result.value):
                try:
                    await self._cache.put_llm_response(
                        key,
                        result.provider,
                        result.model,
                        result.value.model_dump(mode="json"),
                        result.prompt_tokens,
                        result.completion_tokens,
                        result.latency_ms,
                    )
                except Exception:
                    logger.warning("Could not cache model response", exc_info=True)
            return result
        raise LlmUnavailableError("; ".join(errors) or "no language model provider is available")

    async def _wait_for_slot(self, provider: _ProviderState) -> None:
        interval = 60.0 / max(provider.config.requests_per_minute, 1)
        async with provider.lock:
            now = self._clock()
            wait = provider.next_slot - now
            provider.next_slot = max(now, provider.next_slot) + interval
        if wait > 0:
            await self._sleep(wait)

    def _body(
        self, provider: _ProviderState, system: str, user: str, model: type[BaseModel]
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": provider.config.model,
            "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if provider.json_schema_supported:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": model.__name__,
                    "strict": True,
                    "schema": strict_schema(model),
                },
            }
        else:
            # Plain JSON mode; the shape is still enforced by pydantic validation.
            body["response_format"] = {"type": "json_object"}
            body["messages"][0]["content"] = (
                f"{system}\nReply with JSON matching this schema:\n"
                f"{json.dumps(strict_schema(model))}"
            )
        return body

    async def _call[T: BaseModel](
        self, provider: _ProviderState, system: str, user: str, response_model: type[T]
    ) -> LlmResult[T]:
        config = provider.config
        headers = {"Authorization": f"Bearer {config.api_key}"}
        last_error = "no attempt made"
        attempt = 0
        while attempt <= self._max_retries:
            final = attempt == self._max_retries
            if provider.daily_limit_reached():
                raise _ProviderFailedError("daily request limit reached")
            await self._wait_for_slot(provider)
            provider.count_request()
            body = self._body(provider, system, user, response_model)
            started = time.perf_counter()
            try:
                response = await self._http.post(
                    f"{config.base_url}/chat/completions", json=body, headers=headers
                )
            except httpx.HTTPError as error:
                last_error = f"{type(error).__name__}"
                if not final:
                    await self._sleep(2.0**attempt)
                attempt += 1
                continue
            latency_ms = round((time.perf_counter() - started) * 1000)
            status = response.status_code

            if status == 200:
                return self._parse(provider, response, response_model, latency_ms)
            if status == 401 or (status in (400, 403) and _BAD_KEY.search(response.text)):
                self._disable(provider, f"HTTP {status}: API key rejected")
                raise _ProviderFailedError(f"HTTP {status}")
            if (
                status == 400
                and provider.json_schema_supported
                and _SCHEMA_UNSUPPORTED.search(response.text)
            ):
                logger.warning(
                    "%s/%s rejects json_schema; using JSON mode", config.name, config.model
                )
                provider.json_schema_supported = False
                continue  # same attempt number: this was a format negotiation, not a failure
            if status in (403, 404):
                provider.cooldown_until = self._clock() + _REFUSAL_COOLDOWN_SECONDS
                logger.warning(
                    "%s/%s refused the request (HTTP %d); pausing it for %.0f min",
                    config.name,
                    config.model,
                    status,
                    _REFUSAL_COOLDOWN_SECONDS / 60,
                )
                raise _ProviderFailedError(f"HTTP {status}")
            if status == 429 or status >= 500:
                last_error = f"HTTP {status}"
                if status == 429 and _DAILY_QUOTA.search(response.text):
                    provider.cooldown_until = self._clock() + _seconds_until_utc_midnight()
                    logger.warning(
                        "%s daily quota used up; pausing it until UTC midnight", config.name
                    )
                    break
                if not final:
                    await self._sleep(_retry_after(response, attempt))
                    attempt += 1
                    continue
                if status == 429:
                    cooldown = max(_retry_after(response, attempt), _QUOTA_COOLDOWN_SECONDS)
                    provider.cooldown_until = self._clock() + cooldown
                    logger.warning(
                        "%s is rate limited; pausing it for %.0fs", config.name, cooldown
                    )
                break
            raise _ProviderFailedError(f"HTTP {status}: {response.text[:200]}")
        raise _ProviderFailedError(last_error)

    def _disable(self, provider: _ProviderState, reason: str) -> None:
        provider.disabled_reason = reason
        logger.error(
            "Disabling %s/%s: %s (check the API key)",
            provider.config.name,
            provider.config.model,
            reason,
        )

    def _parse[T: BaseModel](
        self, provider: _ProviderState, response: httpx.Response, model: type[T], latency_ms: int
    ) -> LlmResult[T]:
        try:
            payload = response.json()
            content = payload["choices"][0]["message"]["content"]
            value = model.model_validate(parse_json_content(content))
        except (ValueError, KeyError, IndexError, TypeError, ValidationError) as error:
            raise _ProviderFailedError(f"invalid response ({type(error).__name__})") from error
        usage = payload.get("usage") or {}
        return LlmResult(
            value,
            provider.config.name,
            provider.config.model,
            cached=False,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            latency_ms=latency_ms,
        )


def _has_content(value: Any) -> bool:
    if isinstance(value, dict):
        return any(
            _has_content(v) for k, v in value.items() if k not in ("document_id", "is_invoice")
        )
    if isinstance(value, list):
        return any(_has_content(v) for v in value)
    return value is not None and value != ""


def _worth_caching(value: BaseModel) -> bool:
    """An all-empty answer may be a model failure; leave it uncached so a retry can do better."""
    return _has_content(value.model_dump(mode="json"))


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic's JSON schema, inlined and tightened for strict structured-output modes."""
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(definitions[node["$ref"].rsplit("/", 1)[-1]])
            node = {k: resolve(v) for k, v in node.items() if k not in ("title", "default")}
            if "anyOf" in node and all(set(o) <= {"type"} for o in node["anyOf"]):
                node["type"] = [o["type"] for o in node.pop("anyOf")]
            if node.get("type") == "object":
                node["additionalProperties"] = False
                node["required"] = list(node.get("properties", {}))
            return node
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    resolved: dict[str, Any] = resolve(schema)
    return resolved
