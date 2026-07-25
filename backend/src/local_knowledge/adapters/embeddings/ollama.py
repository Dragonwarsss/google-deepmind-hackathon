"""Local embeddings from Ollama running `embeddinggemma`.

There is deliberately no cloud fallback: if the local model is absent, health
reports it and indexing fails with a typed error. EmbeddingGemma is asymmetric,
so documents and queries use different task prefixes. Both prefixes are part of
the fingerprint, because changing either invalidates every stored vector.

References:
  https://docs.ollama.com/capabilities/embeddings
  https://ai.google.dev/gemma/docs/embeddinggemma
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Final

import httpx

from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.domain.errors import DependencyUnavailableError
from local_knowledge.domain.models import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
    HealthState,
)

_LOGGER = get_logger("embeddings.ollama")

DOCUMENT_PREFIX: Final = "title: none | text: "
QUERY_PREFIX: Final = "task: search result | query: "
PROMPT_CONVENTION_VERSION: Final = "embeddinggemma-prompts-v1"

_DEFAULT_TIMEOUT: Final = httpx.Timeout(connect=5.0, read=120.0, write=60.0, pool=5.0)


class OllamaEmbedder:
    def __init__(
        self,
        base_url: str,
        *,
        model: str = EMBEDDING_MODEL,
        dimensions: int = EMBEDDING_DIMENSIONS,
        batch_size: int = 16,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._dimensions = dimensions
        self._batch_size = batch_size
        self._client = client or httpx.AsyncClient(
            base_url=self._base_url, timeout=_DEFAULT_TIMEOUT
        )
        self._owns_client = client is None

    async def embed_documents(
        self, texts: Sequence[str]
    ) -> tuple[tuple[float, ...], ...]:
        if not texts:
            return ()
        vectors: list[tuple[float, ...]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            payload = [f"{DOCUMENT_PREFIX}{text}" for text in batch]
            vectors.extend(await self._embed(payload))
        if len(vectors) != len(texts):
            raise DependencyUnavailableError(
                "The embedding service returned an unexpected number of vectors"
            )
        return tuple(vectors)

    async def embed_query(self, text: str) -> tuple[float, ...]:
        vectors = await self._embed([f"{QUERY_PREFIX}{text}"])
        return vectors[0]

    async def _embed(self, inputs: list[str]) -> tuple[tuple[float, ...], ...]:
        try:
            response = await self._client.post(
                "/api/embed", json={"model": self._model, "input": inputs}
            )
            response.raise_for_status()
            body: Any = response.json()
        except httpx.HTTPStatusError as error:
            if error.response.status_code == httpx.codes.NOT_FOUND:
                raise DependencyUnavailableError(
                    f"Ollama does not have the {self._model} model. "
                    f"Run: ollama pull {self._model}"
                ) from error
            raise DependencyUnavailableError(
                "The local embedding service rejected the request"
            ) from error
        except (httpx.HTTPError, ValueError) as error:
            raise DependencyUnavailableError(
                "The local embedding service is unavailable"
            ) from error

        raw = body.get("embeddings") if isinstance(body, dict) else None
        if not isinstance(raw, list) or len(raw) != len(inputs):
            raise DependencyUnavailableError(
                "The embedding service returned an unexpected payload"
            )
        return tuple(self._normalize(vector) for vector in raw)

    def _normalize(self, vector: Any) -> tuple[float, ...]:
        if not isinstance(vector, list) or len(vector) != self._dimensions:
            received = len(vector) if isinstance(vector, list) else 0
            raise DependencyUnavailableError(
                f"Expected {self._dimensions} embedding dimensions, received {received}"
            )
        values = [float(value) for value in vector]
        norm = math.sqrt(sum(value * value for value in values))
        if norm == 0.0:
            raise DependencyUnavailableError(
                "The embedding service returned a zero vector"
            )
        return tuple(value / norm for value in values)

    async def health(self) -> HealthState:
        try:
            response = await self._client.get("/api/tags", timeout=5.0)
            response.raise_for_status()
            body: Any = response.json()
        except (httpx.HTTPError, ValueError):
            log_event(
                _LOGGER, 30, "ollama_unreachable", error_code="dependency_unavailable"
            )
            return HealthState.UNAVAILABLE
        models = body.get("models", []) if isinstance(body, dict) else []
        names = {
            str(entry.get("model", "")).split(":")[0]
            for entry in models
            if isinstance(entry, dict)
        }
        if self._model not in names:
            log_event(_LOGGER, 30, "ollama_model_missing", error_code="model_missing")
            return HealthState.DEGRADED
        return HealthState.HEALTHY

    async def fingerprint(self) -> str:
        """Identify the exact vector-producing configuration.

        A change to any part of this string requires a controlled full reindex,
        because previously stored vectors are no longer comparable.
        """
        digest = "unknown"
        try:
            response = await self._client.post(
                "/api/show", json={"model": self._model}, timeout=10.0
            )
            response.raise_for_status()
            body: Any = response.json()
            if isinstance(body, dict):
                details = body.get("details")
                digest = str(body.get("digest") or "") or (
                    str(details.get("parent_model") or "unknown")
                    if isinstance(details, dict)
                    else "unknown"
                )
        except (httpx.HTTPError, ValueError) as error:
            raise DependencyUnavailableError(
                "The local embedding service is unavailable"
            ) from error
        return f"{self._model}:{self._dimensions}:{PROMPT_CONVENTION_VERSION}:{digest}"

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
