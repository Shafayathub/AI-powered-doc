import httpx
import pytest
from pydantic import BaseModel

from worker.llm.client import LlmUnavailableError, ProviderConfig, parse_json_content, strict_schema

from .llm_fakes import FakeEndpoint, MemoryCache, chat_response, make_client


class Answer(BaseModel):
    invoice_number: str | None
    total: float | None
    items: list[str]


GOOD = {"invoice_number": "INV-1", "total": 10.5, "items": []}


async def _ask(client: object, key: str = "k1") -> object:
    return await client.complete_json(  # type: ignore[attr-defined]
        system="s", user="u", response_model=Answer, key=key
    )


async def test_returns_the_validated_answer_and_usage() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", chat_response(GOOD))
    result = await _ask(make_client(endpoint))
    assert result.value == Answer(**GOOD)  # type: ignore[attr-defined]
    assert result.label == "alpha/alpha-model"  # type: ignore[attr-defined]
    assert result.prompt_tokens == 10  # type: ignore[attr-defined]

    provider, body = endpoint.requests[0]
    assert body["temperature"] == 0
    assert body["response_format"]["json_schema"]["strict"] is True


async def test_sends_the_key_only_as_a_bearer_header() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return chat_response(GOOD)

    endpoint = FakeEndpoint()
    client = make_client(endpoint, providers=("alpha",))
    client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await _ask(client)
    assert seen[0].headers["authorization"] == "Bearer key-alpha"
    assert "key-alpha" not in str(seen[0].url)


async def test_retries_rate_limits_then_succeeds() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", httpx.Response(429, headers={"retry-after": "1"}), chat_response(GOOD))
    result = await _ask(make_client(endpoint))
    assert result.provider == "alpha"  # type: ignore[attr-defined]
    assert len(endpoint.requests) == 2


async def test_falls_back_to_the_next_provider() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", httpx.Response(503), httpx.Response(503))
    endpoint.queue("beta", chat_response(GOOD))
    result = await _ask(make_client(endpoint))
    assert result.provider == "beta"  # type: ignore[attr-defined]


async def test_a_refused_request_pauses_the_provider_instead_of_disabling_it() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", httpx.Response(404, json={"error": "no endpoints found"}))
    endpoint.queue("beta", chat_response(GOOD), chat_response(GOOD))
    client = make_client(endpoint)
    await _ask(client, "k1")
    await _ask(client, "k2")
    assert [provider for provider, _ in endpoint.requests] == ["alpha", "beta", "beta"]
    alpha = client._providers[0]
    assert alpha.disabled_reason is None and alpha.cooldown_until > 0


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={"error": "unauthorized"}),
        httpx.Response(
            400, json={"error": {"message": "API key not valid", "status": "INVALID_ARGUMENT"}}
        ),
    ],
)
async def test_a_rejected_key_disables_the_provider(response: httpx.Response) -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", response)
    endpoint.queue("beta", chat_response(GOOD))
    client = make_client(endpoint)
    await _ask(client)
    assert client._providers[0].disabled_reason is not None


async def test_models_without_json_schema_fall_back_to_json_mode() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue(
        "alpha",
        httpx.Response(400, json={"error": "response_format json_schema is not supported"}),
        chat_response(GOOD),
    )
    result = await _ask(make_client(endpoint, providers=("alpha",)))
    assert result.provider == "alpha"  # type: ignore[attr-defined]
    assert endpoint.requests[1][1]["response_format"] == {"type": "json_object"}


async def test_a_spent_daily_quota_pauses_the_provider_until_tomorrow() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", httpx.Response(429, json={"error": "Quota exceeded: requests per day"}))
    endpoint.queue("beta", chat_response(GOOD))
    client = make_client(endpoint)
    await _ask(client)
    assert len([p for p, _ in endpoint.requests if p == "alpha"]) == 1  # no pointless retries
    assert client._providers[0].cooldown_until > client._clock() + 60


async def test_our_own_daily_limit_is_enforced() -> None:
    from worker.llm.client import LlmClient

    endpoint = FakeEndpoint()
    endpoint.queue("alpha", chat_response(GOOD), chat_response(GOOD))
    http = httpx.AsyncClient(transport=httpx.MockTransport(endpoint))
    client = LlmClient(
        [ProviderConfig("alpha", "https://alpha.test/v1", "k", "m", 600, daily_limit=1)], http=http
    )
    await _ask(client, "k1")
    with pytest.raises(LlmUnavailableError):
        await _ask(client, "k2")
    assert len(endpoint.requests) == 1


async def test_empty_answers_are_not_cached() -> None:
    endpoint = FakeEndpoint()
    empty = {"invoice_number": None, "total": None, "items": []}
    endpoint.queue("alpha", chat_response(empty), chat_response(GOOD))
    cache = MemoryCache()
    client = make_client(endpoint, cache=cache)
    await _ask(client)
    second = await _ask(client)
    assert not second.cached  # type: ignore[attr-defined]
    assert len(endpoint.requests) == 2


async def test_nan_in_an_answer_is_refused() -> None:
    from worker.invoices.prompt import LlmInvoiceBatch

    endpoint = FakeEndpoint()
    endpoint.queue("alpha", chat_response('{"invoices": [{"total_amount": NaN}]}'))
    client = make_client(endpoint, providers=("alpha",))
    with pytest.raises(LlmUnavailableError, match="invalid response"):
        await client.complete_json(system="s", user="u", response_model=LlmInvoiceBatch, key="k")


async def test_invalid_json_moves_on_to_the_next_provider() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", chat_response("not json at all"))
    endpoint.queue("beta", chat_response({"invoice_number": 5}))  # wrong shape
    with pytest.raises(
        LlmUnavailableError, match="alpha: invalid response.*beta: invalid response"
    ):
        await _ask(make_client(endpoint))


async def test_answers_wrapped_in_code_fences_are_accepted() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue(
        "alpha", chat_response('```json\n{"invoice_number": null, "total": null, "items": []}\n```')
    )
    result = await _ask(make_client(endpoint))
    assert result.value.invoice_number is None  # type: ignore[attr-defined]


async def test_cached_answers_spend_no_quota() -> None:
    endpoint = FakeEndpoint()
    endpoint.queue("alpha", chat_response(GOOD))
    cache = MemoryCache()
    client = make_client(endpoint, cache=cache)
    first = await _ask(client)
    second = await _ask(client)
    assert not first.cached and second.cached  # type: ignore[attr-defined]
    assert second.value == first.value  # type: ignore[attr-defined]
    assert len(endpoint.requests) == 1


async def test_providers_without_keys_are_ignored() -> None:
    from worker.llm.client import LlmClient

    client = LlmClient([ProviderConfig("gemini", "https://x.test", "", "m")])
    assert not client.configured
    with pytest.raises(LlmUnavailableError):
        await _ask(client)
    await client.aclose()


def test_provider_config_never_prints_its_key() -> None:
    assert "secret" not in repr(ProviderConfig("gemini", "https://x.test", "secret", "m"))


def test_strict_schema_requires_every_property_and_inlines_nullables() -> None:
    schema = strict_schema(Answer)
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["invoice_number", "total", "items"]
    assert schema["properties"]["invoice_number"]["type"] == ["string", "null"]


def test_parse_json_content_strips_fences() -> None:
    assert parse_json_content('```\n{"a": 1}\n```') == {"a": 1}
