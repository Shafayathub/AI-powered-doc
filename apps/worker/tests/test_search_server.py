from collections.abc import AsyncIterator

import pytest
from aiohttp.test_utils import TestClient, TestServer

from worker.search.embedder import EMBEDDING_DIMENSIONS
from worker.search.server import MAX_TEXT_CHARS, MAX_TEXTS, create_embedding_app

from .search_fakes import FakeEmbedder, hashed_vector

TOKEN = "test-api-key-0123456789"
HEADERS = {"x-api-key": TOKEN}


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
async def client(embedder: FakeEmbedder) -> AsyncIterator[TestClient]:  # type: ignore[type-arg]
    async with TestClient(TestServer(create_embedding_app(embedder, TOKEN))) as client:
        yield client


async def test_embeds_queries(client: TestClient) -> None:  # type: ignore[type-arg]
    response = await client.post("/embed", json={"texts": ["office supplies"]}, headers=HEADERS)
    assert response.status == 200
    body = await response.json()
    assert body["dimensions"] == EMBEDDING_DIMENSIONS
    assert body["model"] == "fake/hash-embedder"
    assert body["vectors"] == [pytest.approx(hashed_vector("office supplies"))]


@pytest.mark.parametrize(
    "headers",
    [{}, {"x-api-key": "wrong-key-0123456789"}, {"x-api-key": "caf\u00e9-\udcff"}],
)
async def test_requires_the_api_key(
    client: TestClient,  # type: ignore[type-arg]
    embedder: FakeEmbedder,
    headers: dict[str, str],
) -> None:
    response = await client.post("/embed", json={"texts": ["x"]}, headers=headers)
    assert response.status == 401
    assert embedder.calls == []


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        [],
        {},
        {"texts": []},
        {"texts": "office"},
        {"texts": [" "]},
        {"texts": [1]},
        {"texts": ["x"] * (MAX_TEXTS + 1)},
        {"texts": ["x" * (MAX_TEXT_CHARS + 1)]},
    ],
)
async def test_rejects_malformed_requests(
    client: TestClient,  # type: ignore[type-arg]
    body: object,
) -> None:
    kwargs = {"data": body} if isinstance(body, str) else {"json": body}
    response = await client.post("/embed", headers=HEADERS, **kwargs)  # type: ignore[arg-type]
    assert response.status == 400


async def test_rejects_oversized_bodies(client: TestClient) -> None:  # type: ignore[type-arg]
    response = await client.post("/embed", data="x" * 70_000, headers=HEADERS)
    assert response.status == 413


async def test_model_failures_are_reported_as_unavailable(
    client: TestClient,  # type: ignore[type-arg]
    embedder: FakeEmbedder,
) -> None:
    embedder.fail = True
    response = await client.post("/embed", json={"texts": ["x"]}, headers=HEADERS)
    assert response.status == 503


async def test_health_needs_no_key(client: TestClient) -> None:  # type: ignore[type-arg]
    assert (await client.get("/health")).status == 200


def test_refuses_to_start_without_a_real_key() -> None:
    with pytest.raises(ValueError):
        create_embedding_app(FakeEmbedder(), "short")
