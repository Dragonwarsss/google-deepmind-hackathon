"""In-memory implementations of every port.

These let the application contract, security, and parity suites exercise real
orchestration logic with no Docker, no Ollama, and no network. Each double is a
faithful but simple implementation, not a mock that asserts on call order, so a
test failure points at behavior rather than at wiring.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from local_knowledge.domain.errors import (
    DependencyUnavailableError,
    SourceNotFoundError,
)
from local_knowledge.domain.models import (
    EMBEDDING_DIMENSIONS,
    Chunk,
    FileStat,
    HealthState,
    RankedChunk,
    SearchIndexMetrics,
    SearchQuery,
    SourceDocument,
    SourceStatus,
    WatchEvent,
    WatchRoot,
)

_WORD = re.compile(r"\w+", re.UNICODE)


def tokenize(text: str) -> list[str]:
    return [match.group(0).lower() for match in _WORD.finditer(text)]


class FakeClock:
    """Deterministic time. `sleep` advances the clock instead of waiting.

    `sleep` always yields to the event loop, even when it consumes no real time.
    A sleep that never suspends would let a polling loop monopolise the loop and
    starve everything else, which would hang a test rather than fail it.

    `real_sleep_seconds` adds a small genuine delay for tests that drive the
    background worker, where a zero-delay poll loop would spin hot.
    """

    def __init__(
        self,
        start: datetime | None = None,
        *,
        real_sleep_seconds: float = 0.0,
    ) -> None:
        self._now = start or datetime(2026, 1, 1, tzinfo=UTC)
        self._real_sleep_seconds = real_sleep_seconds
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.advance(seconds)
        await asyncio.sleep(self._real_sleep_seconds)


class WhitespaceTokenCounter:
    """A stand-in for the embeddinggemma tokenizer.

    Real token counts require model assets that must never be downloaded during a
    unit test. Whitespace words are a deterministic proxy: golden chunk tests
    assert against this counter, so they verify the chunker's packing and overlap
    logic rather than the tokenizer's vocabulary.
    """

    def count(self, text: str) -> int:
        return len(text.split())

    def split(self, text: str, max_tokens: int) -> tuple[str, ...]:
        words = text.split()
        if not words:
            return ()
        return tuple(
            " ".join(words[start : start + max_tokens])
            for start in range(0, len(words), max_tokens)
        )


class HashingEmbedder:
    """Bag-of-words hashing into the real vector width.

    Shared vocabulary produces genuine cosine similarity, which is what lets the
    retrieval regression suite assert on semantic ordering without a model.
    """

    def __init__(self, *, health: HealthState = HealthState.HEALTHY) -> None:
        self._health = health
        self.fingerprint_value = "fake-embedder:768:v1"
        self.document_calls = 0

    def _vector(self, text: str) -> tuple[float, ...]:
        buckets = [0.0] * EMBEDDING_DIMENSIONS
        for word in tokenize(text):
            digest = hashlib.sha256(word.encode()).digest()
            index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSIONS
            buckets[index] += 1.0
        norm = math.sqrt(sum(value * value for value in buckets))
        if norm == 0.0:
            # A vector must never be all zeros: cosine similarity is undefined.
            buckets[0] = 1.0
            norm = 1.0
        return tuple(value / norm for value in buckets)

    async def embed_documents(
        self, texts: Sequence[str]
    ) -> tuple[tuple[float, ...], ...]:
        if self._health is HealthState.UNAVAILABLE:
            raise DependencyUnavailableError("The embedding service is unavailable")
        self.document_calls += 1
        return tuple(self._vector(text) for text in texts)

    async def embed_query(self, text: str) -> tuple[float, ...]:
        if self._health is HealthState.UNAVAILABLE:
            raise DependencyUnavailableError("The embedding service is unavailable")
        return self._vector(text)

    async def health(self) -> HealthState:
        return self._health

    async def fingerprint(self) -> str:
        if self._health is HealthState.UNAVAILABLE:
            raise DependencyUnavailableError("The embedding service is unavailable")
        return self.fingerprint_value


class InMemorySearchIndex:
    """A dict-backed chunk index with the same filter and ranking semantics."""

    def __init__(self) -> None:
        self.documents: dict[str, tuple[SourceDocument, Chunk]] = {}
        self.initialized = False
        self.health_state = HealthState.HEALTHY

    async def initialize(self) -> None:
        self.initialized = True

    async def replace_source(
        self, source: SourceDocument, chunks: Sequence[Chunk]
    ) -> None:
        await self.delete_source(source.source_id)
        for chunk in chunks:
            if not chunk.embedding:
                raise AssertionError("Chunks must be embedded before indexing")
            self.documents[chunk.chunk_id] = (source, chunk)

    async def update_source_metadata(self, source: SourceDocument) -> None:
        for chunk_id, (stored, chunk) in tuple(self.documents.items()):
            if stored.source_id == source.source_id:
                self.documents[chunk_id] = (source, chunk)

    async def delete_source(self, source_id: str) -> None:
        for chunk_id, (source, _) in tuple(self.documents.items()):
            if source.source_id == source_id:
                del self.documents[chunk_id]

    async def delete_root(self, root_id: str) -> None:
        for chunk_id, (source, _) in tuple(self.documents.items()):
            if source.root_id == root_id:
                del self.documents[chunk_id]

    def _matches(self, source: SourceDocument, query: SearchQuery) -> bool:
        if source.status is not SourceStatus.INDEXED:
            return False
        if query.root_ids and source.root_id not in query.root_ids:
            return False
        if query.extensions and source.extension not in query.extensions:
            return False
        if query.created_after and source.created_at < query.created_after:
            return False
        if query.created_before and source.created_at > query.created_before:
            return False
        if query.modified_after and source.modified_at < query.modified_after:
            return False
        return not (
            query.modified_before and source.modified_at > query.modified_before
        )

    async def lexical_search(
        self, query: SearchQuery, candidates: int
    ) -> tuple[RankedChunk, ...]:
        terms = set(tokenize(query.text))
        scored: list[tuple[float, str, RankedChunk]] = []
        for chunk_id, (source, chunk) in self.documents.items():
            if not self._matches(source, query):
                continue
            words = tokenize(f"{chunk.heading or ''} {chunk.text}")
            overlap = sum(1 for word in words if word in terms)
            if overlap == 0:
                continue
            scored.append(
                (overlap / max(len(words), 1), chunk_id, _rank(source, chunk))
            )
        scored.sort(key=lambda item: (-item[0], item[1]))
        return tuple(item[2] for item in scored[:candidates])

    async def vector_search(
        self, query: SearchQuery, vector: tuple[float, ...], candidates: int
    ) -> tuple[RankedChunk, ...]:
        embedder = HashingEmbedder()
        scored: list[tuple[float, str, RankedChunk]] = []
        for chunk_id, (source, chunk) in self.documents.items():
            if not self._matches(source, query):
                continue
            stored = chunk.embedding or embedder._vector(chunk.text)
            similarity = sum(a * b for a, b in zip(vector, stored, strict=True))
            scored.append((similarity, chunk_id, _rank(source, chunk)))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return tuple(item[2] for item in scored[:candidates])

    async def source_chunks(
        self, source_id: str, chunk_ids: tuple[str, ...], neighbors: int
    ) -> tuple[Chunk, ...]:
        owned = sorted(
            (
                chunk
                for source, chunk in self.documents.values()
                if source.source_id == source_id
            ),
            key=lambda chunk: chunk.ordinal,
        )
        if not owned:
            return ()
        anchors = [c for c in owned if c.chunk_id in chunk_ids] if chunk_ids else owned
        wanted: set[int] = set()
        for anchor in anchors:
            wanted.update(
                range(anchor.ordinal - neighbors, anchor.ordinal + neighbors + 1)
            )
        # Reads never expose vectors.
        return tuple(
            chunk.with_embedding(()) for chunk in owned if chunk.ordinal in wanted
        )

    async def health(self) -> HealthState:
        return self.health_state

    async def metrics(self) -> SearchIndexMetrics:
        return SearchIndexMetrics(
            chunk_count=len(self.documents),
            disk_usage_bytes=sum(
                len(chunk.text) for _, chunk in self.documents.values()
            ),
        )

    async def close(self) -> None:
        return None


def _rank(source: SourceDocument, chunk: Chunk) -> RankedChunk:
    return RankedChunk(
        chunk_id=chunk.chunk_id,
        source_id=source.source_id,
        text=chunk.text,
        display_name=source.display_name,
        canonical_uri=source.canonical_uri,
        extension=source.extension,
        created_at=source.created_at,
        modified_at=source.modified_at,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        slide_number=chunk.slide_number,
        heading=chunk.heading,
    )


class RecordingWatcher:
    def __init__(self) -> None:
        self.started = False
        self.watched: tuple[str, ...] = ()
        self.callback: Callable[[WatchEvent], None] | None = None
        self.health_state = HealthState.HEALTHY
        self.refresh_count = 0

    def start(
        self, roots: Sequence[WatchRoot], callback: Callable[[WatchEvent], None]
    ) -> None:
        self.started = True
        self.callback = callback
        self.refresh(roots)

    def refresh(self, roots: Sequence[WatchRoot]) -> None:
        self.refresh_count += 1
        self.watched = tuple(
            sorted(
                root.canonical_path
                for root in roots
                if root.enabled and not root.paused
            )
        )

    def stop(self) -> None:
        self.started = False
        self.watched = ()

    def health(self) -> HealthState:
        return self.health_state if self.started else HealthState.UNAVAILABLE


class RecordingOpener:
    """Records what would have been opened. Never launches anything."""

    def __init__(self) -> None:
        self.opened: list[Path] = []

    def open(self, path: Path) -> None:
        self.opened.append(path)


class RefusingOpener:
    def open(self, path: Path) -> None:
        raise AssertionError(f"open must not be reached for {path}")


class StubSecretProvider:
    def __init__(self, token: str = "test-token") -> None:
        self.token = token

    def api_token(self) -> str:
        return self.token

    def elasticsearch_password(self) -> str:
        return "test-password"


class TrackingFileSystem:
    """Wraps the real read-only gateway and records what it touched.

    Consent tests assert on `visited`: a folder that was never approved must not
    appear, which proves the code did not stat or walk it.
    """

    def __init__(self, delegate: object) -> None:
        self._delegate = delegate
        self.visited: list[str] = []

    def walk_files(self, root: Path) -> Iterator[Path]:
        self.visited.append(str(root))
        walk = self._delegate.walk_files  # type: ignore[attr-defined]
        yield from walk(root)

    def stat(self, path: Path) -> FileStat | None:
        self.visited.append(str(path))
        result: FileStat | None = self._delegate.stat(path)  # type: ignore[attr-defined]
        return result

    def sha256(self, path: Path, max_bytes: int) -> str:
        self.visited.append(str(path))
        digest: str = self._delegate.sha256(path, max_bytes)  # type: ignore[attr-defined]
        return digest

    def guess_mime_type(self, path: Path) -> str:
        mime: str = self._delegate.guess_mime_type(path)  # type: ignore[attr-defined]
        return mime


def require_source(index: InMemorySearchIndex, source_id: str) -> SourceDocument:
    for source, _ in index.documents.values():
        if source.source_id == source_id:
            return source
    raise SourceNotFoundError(f"{source_id} is not indexed")


def chunk_ids_for(index: InMemorySearchIndex, source_id: str) -> tuple[str, ...]:
    return tuple(
        sorted(
            chunk.chunk_id
            for source, chunk in index.documents.values()
            if source.source_id == source_id
        )
    )
