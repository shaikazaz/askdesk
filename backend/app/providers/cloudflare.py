"""bge-m3 embeddings through Cloudflare Workers AI (free daily allowance), for small servers.

The same model as Ollama's bge-m3 (1024 numbers), but it runs at Cloudflare, so the server
needs no memory for it. The texts leave the server: use it only for the public demo's
fictional documents and its questions (config.py refuses it next to private workspaces).
"""

from collections.abc import Sequence
from itertools import batched

import httpx

from app.core.config import Settings
from app.providers.base import EmbeddingError, EmbeddingUnavailable

API = "https://api.cloudflare.com/client/v4"


class CloudflareEmbedder:
    def __init__(
        self,
        *,
        account_id: str,
        api_token: str,
        model: str,
        dim: int,
        batch_size: int = 16,
        timeout: float = 30,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a mock transport
    ) -> None:
        self.url = f"{API}/accounts/{account_id}/ai/run/{model}"
        self.model = model
        self.dim = dim
        self.batch_size = max(1, batch_size)
        self.timeout = timeout
        self._token = api_token
        self._transport = transport

    @classmethod
    def from_settings(cls, s: Settings) -> "CloudflareEmbedder":
        if not s.CLOUDFLARE_ACCOUNT_ID or s.CLOUDFLARE_API_TOKEN is None:
            raise ValueError("EMBED_PROVIDER=cloudflare needs its account ID and API token")
        return cls(
            account_id=s.CLOUDFLARE_ACCOUNT_ID,
            api_token=s.CLOUDFLARE_API_TOKEN.get_secret_value(),
            model=s.CLOUDFLARE_EMBED_MODEL,
            dim=s.EMBED_DIM,
            batch_size=s.EMBED_BATCH_SIZE,
            timeout=min(s.EMBED_TIMEOUT_SECONDS, 30),
        )

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=self.timeout,
            transport=self._transport,
        ) as client:
            for batch in batched(texts, self.batch_size, strict=False):
                vectors.extend(await self._embed_batch(client, list(batch)))
        return vectors

    async def _embed_batch(self, client: httpx.AsyncClient, batch: list[str]) -> list[list[float]]:
        try:
            response = await client.post(self.url, json={"text": batch})
        except httpx.TransportError as exc:
            raise EmbeddingUnavailable(
                f"Could not reach Cloudflare Workers AI ({type(exc).__name__})."
            ) from exc
        status = response.status_code
        if status >= 500 or status == 429:  # 429: busy, or the free daily allowance is used up
            raise EmbeddingUnavailable(f"Cloudflare Workers AI is busy or failing (HTTP {status}).")
        if status >= 400:
            # Only the status: the reply could repeat the text or the account ID.
            raise EmbeddingError(f"Cloudflare Workers AI refused the request (HTTP {status}).")
        try:
            vectors = response.json()["result"]["data"]
        except (ValueError, KeyError, TypeError) as exc:
            raise EmbeddingError("Cloudflare sent a reply without embeddings.") from exc
        if not isinstance(vectors, list) or len(vectors) != len(batch):
            raise EmbeddingError("Cloudflare sent the wrong number of embeddings.")
        if any(not isinstance(v, list) or len(v) != self.dim for v in vectors):
            raise EmbeddingError(f"Expected {self.dim} numbers per embedding from {self.model}.")
        return vectors
