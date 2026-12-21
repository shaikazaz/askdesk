"""OllamaEmbedder (SPEC C5): batched calls to /api/embed, clear errors. No real Ollama needed."""

import json

import httpx
import pytest

from app.core.config import Settings
from app.providers.base import EmbeddingError, EmbeddingUnavailable
from app.providers.factory import get_embedder
from app.providers.ollama import OllamaEmbedder

DIM = 1024


def embedder(handler, **kw) -> OllamaEmbedder:
    return OllamaEmbedder(
        base_url="http://host.docker.internal:11434/",
        model="bge-m3",
        dim=kw.pop("dim", DIM),
        batch_size=kw.pop("batch_size", 2),
        transport=httpx.MockTransport(handler),
    )


def good_reply(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((str(request.url), body))
        return httpx.Response(200, json={"embeddings": [[0.1] * DIM for _ in body["input"]]})

    return handler


async def test_texts_are_sent_in_batches_in_order():
    calls = []
    vectors = await embedder(good_reply(calls)).embed(["a", "b", "c", "d", "e"])
    assert len(vectors) == 5 and all(len(v) == DIM for v in vectors)
    assert [body["input"] for _, body in calls] == [["a", "b"], ["c", "d"], ["e"]]
    assert all(url == "http://host.docker.internal:11434/api/embed" for url, _ in calls)
    assert all(body["model"] == "bge-m3" for _, body in calls)


async def test_connection_refused_is_unavailable_so_it_is_retried():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(EmbeddingUnavailable, match=r"host\.docker\.internal"):
        await embedder(handler).embed(["a"])


@pytest.mark.parametrize("status", [500, 503, 429])
async def test_server_errors_are_unavailable(status):
    with pytest.raises(EmbeddingUnavailable):
        await embedder(lambda r: httpx.Response(status)).embed(["a"])


async def test_missing_model_is_a_permanent_error_with_ollamas_message():
    reply = httpx.Response(404, json={"error": 'model "bge-m3" not found, try pulling it first'})
    with pytest.raises(EmbeddingError, match="not found") as info:
        await embedder(lambda r: reply).embed(["a"])
    assert not isinstance(info.value, EmbeddingUnavailable)


@pytest.mark.parametrize(
    "body",
    [
        {"nothing": []},
        {"embeddings": [[0.1] * DIM]},  # one vector for two texts
        {"embeddings": [[0.1] * 768, [0.1] * 768]},  # wrong model size
    ],
)
async def test_bad_replies_are_refused(body):
    with pytest.raises(EmbeddingError):
        await embedder(lambda r: httpx.Response(200, json=body)).embed(["a", "b"])


async def test_empty_input_makes_no_call():
    calls = []
    assert await embedder(good_reply(calls)).embed([]) == []
    assert calls == []


def test_factory_builds_ollama_from_settings():
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        DATABASE_URL="postgresql+asyncpg://u:p@db/x",
        REDIS_URL="redis://r:6379/0",
        JWT_SECRET="s" * 40,
        EMBED_PROVIDER="ollama",
        OLLAMA_BASE_URL="http://host.docker.internal:11434",
        EMBED_BATCH_SIZE=8,
    )
    built = get_embedder(settings)
    assert isinstance(built, OllamaEmbedder)
    assert (built.model, built.dim, built.batch_size) == ("bge-m3", 1024, 8)


@pytest.mark.parametrize("body", [b"[1, 2]", b"null", b'"text"'])
async def test_an_error_body_that_is_not_an_object_is_still_an_embedding_error(body):
    # 9G AN3: the Ollama embedder had the same .get()-on-a-list crash as the chat client
    def handler(request):
        return httpx.Response(400, content=body, headers={"content-type": "application/json"})

    with pytest.raises(EmbeddingError):
        await embedder(handler).embed(["a"])
