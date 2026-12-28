"""bge-m3 embeddings through Ollama's /api/embed endpoint (SPEC C5).

Texts are sent in small batches so Ollama never holds a huge request in memory (8 GB RAM).
Inside Docker, Ollama on the laptop is reached at http://host.docker.internal:11434.
"""

from collections.abc import Sequence
from itertools import batched

import httpx

from app.core.config import Settings
from app.providers.base import EmbeddingError, EmbeddingUnavailable


class OllamaEmbedder:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        dim: int,
        batch_size: int = 16,
        timeout: float = 120,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a mock transport
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.dim = dim
        self.batch_size = max(1, batch_size)
        self.timeout = timeout
        self._transport = transport

    @classmethod
    def from_settings(cls, s: Settings) -> "OllamaEmbedder":
        return cls(
            base_url=s.OLLAMA_BASE_URL,
            model=s.OLLAMA_EMBED_MODEL,
            dim=s.EMBED_DIM,
            batch_size=s.EMBED_BATCH_SIZE,
            timeout=s.EMBED_TIMEOUT_SECONDS,
        )

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(
            base_url=self.base_url, timeout=self.timeout, transport=self._transport
        ) as client:
            for batch in batched(texts, self.batch_size, strict=False):
                vectors.extend(await self._embed_batch(client, list(batch)))
        return vectors

    async def _embed_batch(self, client: httpx.AsyncClient, batch: list[str]) -> list[list[float]]:
        try:
            response = await client.post("/api/embed", json={"model": self.model, "input": batch})
        except httpx.TransportError as exc:  # refused, DNS, timeout
            raise EmbeddingUnavailable(
                f"Could not reach Ollama at {self.base_url} ({type(exc).__name__})."
            ) from exc
        if response.status_code >= 500 or response.status_code == 429:
            raise EmbeddingUnavailable(f"Ollama is busy or failing (HTTP {response.status_code}).")
        if response.status_code >= 400:
            raise EmbeddingError(
                f"Ollama refused the request (HTTP {response.status_code}): {_error_text(response)}"
            )
        try:
            embeddings = response.json()["embeddings"]
        except (ValueError, KeyError, TypeError) as exc:
            raise EmbeddingError("Ollama sent a reply without embeddings.") from exc
        if not isinstance(embeddings, list) or len(embeddings) != len(batch):
            raise EmbeddingError("Ollama sent the wrong number of embeddings.")
        for vector in embeddings:
            if not isinstance(vector, list) or len(vector) != self.dim:
                raise EmbeddingError(
                    f"Expected {self.dim} numbers per embedding from {self.model}; "
                    "check OLLAMA_EMBED_MODEL and EMBED_DIM."
                )
        return embeddings


def _error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    # 9C2 AN3: a list or null body is not an error object
    return str(body.get("error", "") if isinstance(body, dict) else body)[:200]
