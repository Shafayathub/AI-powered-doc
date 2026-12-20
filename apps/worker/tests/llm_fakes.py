"""An OpenAI-compatible endpoint stand-in for tests: no network, no quota."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from worker.llm.client import CachedResponse, LlmClient, ProviderConfig

Handler = Callable[[str, dict[str, Any]], httpx.Response]


def chat_response(content: Any, status: int = 200, **headers: str) -> httpx.Response:
    text = content if isinstance(content, str) else json.dumps(content)
    body = {
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
    return httpx.Response(status, json=body, headers=headers)


@dataclass
class FakeEndpoint:
    """Routes requests by provider host to queued responses and records what was sent."""

    responses: dict[str, list[httpx.Response]] = field(default_factory=dict)
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def queue(self, provider: str, *responses: httpx.Response) -> None:
        self.responses.setdefault(provider, []).extend(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        provider = request.url.host.split(".")[0]
        body = json.loads(request.content)
        self.requests.append((provider, body))
        queue = self.responses.get(provider) or []
        if not queue:
            return httpx.Response(500, json={"error": "no response queued"})
        return queue.pop(0)


@dataclass
class MemoryCache:
    entries: dict[str, CachedResponse] = field(default_factory=dict)

    async def get_llm_response(self, cache_key: str) -> CachedResponse | None:
        return self.entries.get(cache_key)

    async def put_llm_response(
        self,
        cache_key: str,
        provider: str,
        model: str,
        data: dict[str, Any],
        prompt_tokens: int | None,
        completion_tokens: int | None,
        latency_ms: int | None,
    ) -> None:
        self.entries[cache_key] = CachedResponse(provider, model, data)


async def _no_sleep(_seconds: float) -> None:
    return None


def make_client(
    endpoint: FakeEndpoint,
    providers: tuple[str, ...] = ("alpha", "beta"),
    cache: MemoryCache | None = None,
    max_retries: int = 1,
) -> LlmClient:
    configs = [
        ProviderConfig(name, f"https://{name}.test/v1", f"key-{name}", f"{name}-model", 600)
        for name in providers
    ]
    http = httpx.AsyncClient(transport=httpx.MockTransport(endpoint))
    return LlmClient(configs, cache=cache, http=http, max_retries=max_retries, sleep=_no_sleep)
