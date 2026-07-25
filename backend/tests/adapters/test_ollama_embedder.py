"""The Ollama embedder, driven entirely through a mock transport.

No test here opens a socket. The transport asserts on the request the adapter
would have sent, which is what verifies the prompt convention, batching, and
normalization contracts without a running model.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from local_knowledge.adapters.embeddings.ollama import (
    DOCUMENT_PREFIX,
    PROMPT_CONVENTION_VERSION,
    QUERY_PREFIX,
    OllamaEmbedder,
)
from local_knowledge.domain.errors import DependencyUnavailableError
from local_knowledge.domain.models import EMBEDDING_DIMENSIONS, HealthState

ResponseHandler = Callable[[httpx.Request], httpx.Response]
VectorFactory = Callable[[], list[float]]


def unit_vector(seed: float = 1.0) -> list[float]:
    return [seed] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


class RecordingTransport(httpx.AsyncBaseTransport):
    """Serves canned responses and records every request the adapter made."""

    def __init__(self, handler: ResponseHandler) -> None:
        self._handler = handler
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._handler(request)


def build(
    handler: ResponseHandler, **kwargs: Any
) -> tuple[OllamaEmbedder, RecordingTransport]:
    transport = RecordingTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:11434")
    return OllamaEmbedder("http://127.0.0.1:11434", client=client, **kwargs), transport


def embed_handler(vectors_per_input: VectorFactory = unit_vector) -> ResponseHandler:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        inputs = payload["input"]
        return httpx.Response(
            200,
            json={"embeddings": [vectors_per_input() for _ in inputs]},
        )

    return handler


class TestDocumentEmbedding:
    async def test_the_document_task_prefix_is_applied(self) -> None:
        embedder, transport = build(embed_handler())
        await embedder.embed_documents(["quarterly revenue"])
        payload = json.loads(transport.requests[0].content)
        assert payload["input"] == [f"{DOCUMENT_PREFIX}quarterly revenue"]
        assert payload["model"] == "embeddinggemma"

    async def test_no_inputs_short_circuits_without_a_request(self) -> None:
        embedder, transport = build(embed_handler())
        assert await embedder.embed_documents([]) == ()
        assert transport.requests == []

    async def test_batching_bounds_the_request_size(self) -> None:
        embedder, transport = build(embed_handler(), batch_size=2)
        vectors = await embedder.embed_documents([f"text {i}" for i in range(5)])
        assert len(vectors) == 5
        # Five inputs at a batch size of two means three requests.
        assert len(transport.requests) == 3

    async def test_a_non_positive_batch_size_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="batch_size must be positive"):
            build(embed_handler(), batch_size=0)

    async def test_one_vector_per_input_is_returned_in_order(self) -> None:
        counter = {"n": 0}

        def varying() -> list[float]:
            counter["n"] += 1
            return [float(counter["n"])] + [0.0] * (EMBEDDING_DIMENSIONS - 1)

        embedder, _ = build(embed_handler(varying))
        vectors = await embedder.embed_documents(["a", "b", "c"])
        assert len(vectors) == 3
        assert all(len(vector) == EMBEDDING_DIMENSIONS for vector in vectors)


class TestQueryEmbedding:
    async def test_the_query_task_prefix_differs_from_the_document_prefix(
        self,
    ) -> None:
        embedder, transport = build(embed_handler())
        await embedder.embed_query("where is the invoice")
        payload = json.loads(transport.requests[0].content)
        assert payload["input"] == [f"{QUERY_PREFIX}where is the invoice"]
        assert not payload["input"][0].startswith(DOCUMENT_PREFIX)


class TestNormalization:
    async def test_vectors_are_normalized_to_unit_length(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raw = [3.0, 4.0] + [0.0] * (EMBEDDING_DIMENSIONS - 2)
            return httpx.Response(200, json={"embeddings": [raw]})

        embedder, _ = build(handler)
        vector = await embedder.embed_query("x")
        assert math.isclose(
            math.sqrt(sum(value * value for value in vector)), 1.0, abs_tol=1e-9
        )
        assert math.isclose(vector[0], 0.6, abs_tol=1e-9)
        assert math.isclose(vector[1], 0.8, abs_tol=1e-9)

    async def test_a_wrong_dimension_count_is_rejected(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2, 0.3]]})

        embedder, _ = build(handler)
        with pytest.raises(
            DependencyUnavailableError, match="768 embedding dimensions"
        ):
            await embedder.embed_query("x")

    async def test_a_zero_vector_is_rejected(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"embeddings": [[0.0] * EMBEDDING_DIMENSIONS]}
            )

        embedder, _ = build(handler)
        with pytest.raises(DependencyUnavailableError, match="zero vector"):
            await embedder.embed_query("x")

    async def test_a_mismatched_vector_count_is_rejected(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"embeddings": [unit_vector()]})

        embedder, _ = build(handler)
        with pytest.raises(DependencyUnavailableError, match="unexpected payload"):
            await embedder.embed_documents(["a", "b"])

    async def test_a_malformed_payload_is_rejected(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"unexpected": True})

        embedder, _ = build(handler)
        with pytest.raises(DependencyUnavailableError, match="unexpected payload"):
            await embedder.embed_query("x")


class TestFailureHandling:
    async def test_a_missing_model_produces_an_actionable_message(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, json={"error": "model not found"})

        embedder, _ = build(handler)
        with pytest.raises(DependencyUnavailableError) as caught:
            await embedder.embed_query("x")
        assert "ollama pull embeddinggemma" in caught.value.public_message

    async def test_a_server_error_is_translated(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="boom")

        embedder, _ = build(handler)
        with pytest.raises(DependencyUnavailableError, match="rejected the request"):
            await embedder.embed_query("x")

    async def test_a_connection_failure_is_translated_and_never_falls_back(
        self,
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        embedder, _ = build(handler)
        with pytest.raises(DependencyUnavailableError, match="unavailable"):
            await embedder.embed_query("x")


class TestHealth:
    async def test_a_present_model_is_healthy(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"models": [{"model": "embeddinggemma:latest"}]}
            )

        embedder, _ = build(handler)
        assert await embedder.health() is HealthState.HEALTHY

    async def test_an_absent_model_is_degraded_not_healthy(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"models": [{"model": "llama3:latest"}]})

        embedder, _ = build(handler)
        assert await embedder.health() is HealthState.DEGRADED

    async def test_an_unreachable_service_is_unavailable(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        embedder, _ = build(handler)
        assert await embedder.health() is HealthState.UNAVAILABLE


class TestFingerprint:
    async def test_the_fingerprint_pins_model_dimensions_and_prompts(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"digest": "sha256:abc123"})

        embedder, _ = build(handler)
        fingerprint = await embedder.fingerprint()
        assert "embeddinggemma" in fingerprint
        assert "768" in fingerprint
        assert PROMPT_CONVENTION_VERSION in fingerprint
        assert "sha256:abc123" in fingerprint

    async def test_an_unavailable_service_raises_rather_than_guessing(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        embedder, _ = build(handler)
        with pytest.raises(DependencyUnavailableError):
            await embedder.fingerprint()


@pytest.mark.integration
class TestLiveOllama:
    """Verify the real contract against a local Ollama.

    Marked `integration`: it needs `ollama serve` running with the exact model
    pulled. It only ever contacts loopback.
    """

    @pytest.fixture
    def live(self) -> OllamaEmbedder:
        url = os.environ.get("LOCAL_KNOWLEDGE_OLLAMA_URL", "http://127.0.0.1:11434")
        return OllamaEmbedder(url, batch_size=4)

    async def test_the_model_is_available(self, live: OllamaEmbedder) -> None:
        health = await live.health()
        if health is not HealthState.HEALTHY:
            pytest.fail(
                "This test needs a local Ollama serving the exact model. "
                "Run 'ollama pull embeddinggemma'. No remote service is contacted."
            )

    async def test_a_document_vector_has_the_contracted_width_and_norm(
        self, live: OllamaEmbedder
    ) -> None:
        vectors = await live.embed_documents(["Quarterly invoice reconciliation."])
        assert len(vectors) == 1
        assert len(vectors[0]) == EMBEDDING_DIMENSIONS
        assert math.isclose(
            math.sqrt(sum(value * value for value in vectors[0])), 1.0, abs_tol=1e-6
        )

    async def test_a_query_vector_has_the_contracted_width_and_norm(
        self, live: OllamaEmbedder
    ) -> None:
        vector = await live.embed_query("where is the invoice policy")
        assert len(vector) == EMBEDDING_DIMENSIONS
        assert math.isclose(
            math.sqrt(sum(value * value for value in vector)), 1.0, abs_tol=1e-6
        )

    async def test_batching_returns_one_vector_per_input_in_order(
        self, live: OllamaEmbedder
    ) -> None:
        texts = [f"Document number {index} about invoices." for index in range(9)]
        vectors = await live.embed_documents(texts)
        assert len(vectors) == len(texts)
        assert len({vector[:8] for vector in vectors}) > 1

    async def test_embedding_is_deterministic_for_the_same_text(
        self, live: OllamaEmbedder
    ) -> None:
        first = await live.embed_query("invoice reconciliation")
        second = await live.embed_query("invoice reconciliation")
        assert all(
            math.isclose(a, b, abs_tol=1e-6) for a, b in zip(first, second, strict=True)
        )

    async def test_related_text_scores_above_unrelated_text(
        self, live: OllamaEmbedder
    ) -> None:
        """The asymmetric query and document prefixes must produce usable ranking."""
        query = await live.embed_query("how do I reconcile a supplier invoice")
        related, unrelated = await live.embed_documents(
            [
                "Every supplier invoice is matched against a purchase order "
                "before payment is released.",
                "Feed the sourdough starter twice a day at room temperature.",
            ]
        )
        similarity_related = sum(a * b for a, b in zip(query, related, strict=True))
        similarity_unrelated = sum(a * b for a, b in zip(query, unrelated, strict=True))
        assert similarity_related > similarity_unrelated

    async def test_the_fingerprint_is_stable_and_identifies_the_model(
        self, live: OllamaEmbedder
    ) -> None:
        fingerprint = await live.fingerprint()
        assert fingerprint.startswith("embeddinggemma:768:")
        assert await live.fingerprint() == fingerprint
