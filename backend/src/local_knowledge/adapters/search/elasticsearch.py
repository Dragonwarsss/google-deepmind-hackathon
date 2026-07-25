"""Elasticsearch chunk index: BM25 text, kNN vectors, and filterable metadata.

The physical index name embeds a fingerprint of the schema, chunking, extraction,
and embedding configuration, and is always reached through read and write aliases.
An incompatible change therefore lands in a new physical index that is built,
validated, and switched atomically instead of being mutated in place.

Fusion is deliberately absent here: ranking lives in the application layer so this
adapter can be replaced without changing REST, MCP, or UI behavior.
"""

from __future__ import annotations

import ssl
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from elasticsearch import AsyncElasticsearch, NotFoundError
from elasticsearch import exceptions as es_exceptions

from local_knowledge.application.config import IndexNaming
from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.domain.errors import (
    DependencyUnavailableError,
    SchemaMismatchError,
)
from local_knowledge.domain.models import (
    EMBEDDING_DIMENSIONS,
    Chunk,
    HealthState,
    RankedChunk,
    SearchIndexMetrics,
    SearchQuery,
    SourceDocument,
    require_utc,
)

_LOGGER = get_logger("search.elasticsearch")

BULK_CHUNK_SIZE: Final = 200
MAX_NEIGHBORS: Final = 5

_SETTINGS: Final[dict[str, Any]] = {
    "number_of_shards": 1,
    "number_of_replicas": 0,
    "refresh_interval": "1s",
}

_MAPPING: Final[dict[str, Any]] = {
    "dynamic": "strict",
    "properties": {
        "chunk_id": {"type": "keyword"},
        "source_id": {"type": "keyword"},
        "root_id": {"type": "keyword"},
        "ordinal": {"type": "integer"},
        "text": {"type": "text", "analyzer": "standard"},
        "heading": {"type": "text", "analyzer": "standard"},
        "embedding": {
            "type": "dense_vector",
            "dims": EMBEDDING_DIMENSIONS,
            "index": True,
            "similarity": "cosine",
        },
        "token_count": {"type": "integer"},
        "page_start": {"type": "integer"},
        "page_end": {"type": "integer"},
        "slide_number": {"type": "integer"},
        "char_start": {"type": "integer"},
        "char_end": {"type": "integer"},
        "display_name": {"type": "keyword"},
        "canonical_uri": {"type": "keyword"},
        "extension": {"type": "keyword"},
        "mime_type": {"type": "keyword"},
        "status": {"type": "keyword"},
        "created_at": {"type": "date"},
        "modified_at": {"type": "date"},
        "indexed_at": {"type": "date"},
        "schema_version": {"type": "integer"},
        "chunking_version": {"type": "keyword"},
        "extraction_version": {"type": "keyword"},
        "embedding_model": {"type": "keyword"},
    },
}


def build_client(
    url: str,
    username: str,
    password: str,
    ca_certs: Path | None,
) -> AsyncElasticsearch:
    """Create a loopback client. TLS verification is never disabled."""
    verify: bool | ssl.SSLContext = True
    if ca_certs is not None:
        if not ca_certs.is_file():
            raise DependencyUnavailableError(
                "The configured Elasticsearch CA certificate was not found"
            )
        context = ssl.create_default_context(cafile=str(ca_certs))
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        verify = context
    return AsyncElasticsearch(
        url,
        basic_auth=(username, password),
        ssl_context=verify if isinstance(verify, ssl.SSLContext) else None,
        verify_certs=True,
        request_timeout=30,
        max_retries=2,
        retry_on_timeout=True,
    )


class ElasticsearchSearchIndex:
    def __init__(
        self,
        client: AsyncElasticsearch,
        naming: IndexNaming | None = None,
    ) -> None:
        self._client = client
        self._naming = naming or IndexNaming()

    # -- lifecycle ---------------------------------------------------------

    async def initialize(self) -> None:
        naming = self._naming
        try:
            if not await self._client.indices.exists(index=naming.physical_index):
                await self._client.indices.create(
                    index=naming.physical_index,
                    settings=_SETTINGS,
                    mappings=_MAPPING,
                )
                log_event(
                    _LOGGER, 20, "search_index_created", version=naming.fingerprint
                )
            await self._ensure_aliases()
        except es_exceptions.ApiError as error:
            raise DependencyUnavailableError(
                "The local search index could not be prepared"
            ) from error
        except es_exceptions.TransportError as error:
            raise DependencyUnavailableError(
                "The local search service is unavailable"
            ) from error

    async def _ensure_aliases(self) -> None:
        """Point both aliases at the current physical index, atomically.

        If an alias already resolves to a different physical index, the stored
        vectors were produced by an incompatible configuration. Switching without
        a rebuild would mix generations, so this raises instead.
        """
        naming = self._naming
        actions: list[dict[str, Any]] = []
        for alias in (naming.read_alias, naming.write_alias):
            existing = await self._alias_targets(alias)
            stale = existing - {naming.physical_index}
            if stale:
                raise SchemaMismatchError(
                    "The search index was built with an incompatible configuration. "
                    "Rebuild the index to adopt the current schema."
                )
            if naming.physical_index not in existing:
                actions.append(
                    {"add": {"index": naming.physical_index, "alias": alias}}
                )
        if actions:
            await self._client.indices.update_aliases(actions=actions)
            log_event(_LOGGER, 20, "search_aliases_updated", version=naming.fingerprint)

    async def _alias_targets(self, alias: str) -> set[str]:
        try:
            response = await self._client.indices.get_alias(name=alias)
        except NotFoundError:
            return set()
        return set(response.body)

    async def switch_alias(self, physical_index: str) -> None:
        """Atomically move the read alias to a freshly rebuilt index."""
        naming = self._naming
        current = await self._alias_targets(naming.read_alias)
        actions: list[dict[str, Any]] = [
            {"remove": {"index": index, "alias": naming.read_alias}}
            for index in sorted(current)
            if index != physical_index
        ]
        actions.append({"add": {"index": physical_index, "alias": naming.read_alias}})
        await self._client.indices.update_aliases(actions=actions)

    async def close(self) -> None:
        await self._client.close()

    # -- writes ------------------------------------------------------------

    async def replace_source(
        self, source: SourceDocument, chunks: Sequence[Chunk]
    ) -> None:
        """Make the index match `chunks` exactly for this source.

        Deleting the previous generation first is what makes reindexing idempotent
        when chunk boundaries shift: no orphan chunk from an older extraction can
        survive and be returned as a hit.
        """
        await self.delete_source(source.source_id)
        if not chunks:
            await self._refresh()
            return
        operations: list[dict[str, Any]] = []
        for chunk in chunks:
            if not chunk.embedding:
                raise SchemaMismatchError(
                    "Chunks must be embedded before they are indexed"
                )
            operations.append(
                {"index": {"_index": self._naming.write_alias, "_id": chunk.chunk_id}}
            )
            operations.append(_to_document(source, chunk))
        try:
            for start in range(0, len(operations), BULK_CHUNK_SIZE * 2):
                window = operations[start : start + BULK_CHUNK_SIZE * 2]
                response = await self._client.bulk(operations=window, refresh=False)
                if response.get("errors"):
                    raise DependencyUnavailableError(
                        "The search index rejected part of this document"
                    )
            await self._refresh()
        except es_exceptions.TransportError as error:
            raise DependencyUnavailableError(
                "The local search service is unavailable"
            ) from error

    async def update_source_metadata(self, source: SourceDocument) -> None:
        """Refresh denormalized source fields without re-embedding.

        A rename changes only where a file lives, not what it says, so the vectors
        and chunk text stay valid. The script body is a fixed literal and every
        value travels as a parameter.
        """
        try:
            await self._client.update_by_query(
                index=self._naming.write_alias,
                query={"term": {"source_id": source.source_id}},
                script={
                    "source": (
                        "ctx._source.canonical_uri = params.canonical_uri;"
                        " ctx._source.display_name = params.display_name;"
                        " ctx._source.extension = params.extension;"
                        " ctx._source.mime_type = params.mime_type;"
                        " ctx._source.root_id = params.root_id;"
                        " ctx._source.status = params.status;"
                        " ctx._source.modified_at = params.modified_at;"
                        " ctx._source.indexed_at = params.indexed_at;"
                    ),
                    "lang": "painless",
                    "params": {
                        "canonical_uri": source.canonical_uri,
                        "display_name": source.display_name,
                        "extension": source.extension,
                        "mime_type": source.mime_type,
                        "root_id": source.root_id,
                        "status": str(source.status),
                        "modified_at": source.modified_at.isoformat(),
                        "indexed_at": source.indexed_at.isoformat(),
                    },
                },
                conflicts="proceed",
                refresh=True,
            )
        except NotFoundError:
            return
        except es_exceptions.TransportError as error:
            raise DependencyUnavailableError(
                "The local search service is unavailable"
            ) from error

    async def delete_source(self, source_id: str) -> None:
        await self._delete_by_term("source_id", source_id)

    async def delete_root(self, root_id: str) -> None:
        await self._delete_by_term("root_id", root_id)

    async def _delete_by_term(self, field: str, value: str) -> None:
        try:
            await self._client.delete_by_query(
                index=self._naming.write_alias,
                query={"term": {field: value}},
                conflicts="proceed",
                refresh=True,
            )
        except NotFoundError:
            return
        except es_exceptions.TransportError as error:
            raise DependencyUnavailableError(
                "The local search service is unavailable"
            ) from error

    async def _refresh(self) -> None:
        try:
            await self._client.indices.refresh(index=self._naming.write_alias)
        except NotFoundError:
            return

    # -- reads -------------------------------------------------------------

    async def lexical_search(
        self, query: SearchQuery, candidates: int
    ) -> tuple[RankedChunk, ...]:
        body: dict[str, Any] = {
            "bool": {
                "must": [
                    {
                        "multi_match": {
                            "query": query.text,
                            "fields": ["text", "heading^1.5"],
                            "type": "best_fields",
                        }
                    }
                ],
                "filter": _filters(query),
            }
        }
        hits = await self._search(query=body, size=candidates)
        return tuple(_to_ranked_chunk(hit) for hit in hits)

    async def vector_search(
        self,
        query: SearchQuery,
        vector: tuple[float, ...],
        candidates: int,
    ) -> tuple[RankedChunk, ...]:
        if len(vector) != EMBEDDING_DIMENSIONS:
            raise SchemaMismatchError(
                "The query vector does not match the indexed dimensions"
            )
        knn: dict[str, Any] = {
            "field": "embedding",
            "query_vector": list(vector),
            "k": candidates,
            "num_candidates": min(max(candidates * 4, 50), 10_000),
        }
        filters = _filters(query)
        if filters:
            knn["filter"] = {"bool": {"filter": filters}}
        hits = await self._search(knn=knn, size=candidates)
        return tuple(_to_ranked_chunk(hit) for hit in hits)

    async def source_chunks(
        self,
        source_id: str,
        chunk_ids: tuple[str, ...],
        neighbors: int,
    ) -> tuple[Chunk, ...]:
        bounded = max(0, min(neighbors, MAX_NEIGHBORS))
        anchors = await self._search(
            query={
                "bool": {
                    "filter": [
                        {"term": {"source_id": source_id}},
                        *(
                            [{"terms": {"chunk_id": list(chunk_ids)}}]
                            if chunk_ids
                            else []
                        ),
                    ]
                }
            },
            size=len(chunk_ids) or MAX_NEIGHBORS,
            sort=[{"ordinal": "asc"}],
        )
        if not anchors:
            return ()
        wanted: set[int] = set()
        for hit in anchors:
            ordinal = int(hit["_source"]["ordinal"])
            wanted.update(range(ordinal - bounded, ordinal + bounded + 1))
        hits = await self._search(
            query={
                "bool": {
                    "filter": [
                        {"term": {"source_id": source_id}},
                        {"terms": {"ordinal": sorted(x for x in wanted if x >= 0)}},
                    ]
                }
            },
            size=len(wanted) or 1,
            sort=[{"ordinal": "asc"}],
        )
        return tuple(_to_chunk(hit) for hit in hits)

    async def _search(
        self,
        *,
        size: int,
        query: dict[str, Any] | None = None,
        knn: dict[str, Any] | None = None,
        sort: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        try:
            response = await self._client.search(
                index=self._naming.read_alias,
                query=query,
                knn=knn,
                size=size,
                sort=sort,
                # Embeddings must never leave this adapter.
                source_excludes=["embedding"],
                track_total_hits=False,
            )
        except NotFoundError:
            return []
        except es_exceptions.TransportError as error:
            raise DependencyUnavailableError(
                "The local search service is unavailable"
            ) from error
        hits: Any = response.get("hits", {}).get("hits", [])
        return list(hits)

    async def health(self) -> HealthState:
        try:
            response = await self._client.cluster.health(
                index=self._naming.read_alias, timeout="5s"
            )
        except NotFoundError:
            return HealthState.DEGRADED
        except (es_exceptions.TransportError, es_exceptions.ApiError):
            log_event(
                _LOGGER,
                30,
                "elasticsearch_unreachable",
                error_code="dependency_unavailable",
            )
            return HealthState.UNAVAILABLE
        status = str(response.get("status", "red"))
        if status == "green":
            return HealthState.HEALTHY
        return HealthState.DEGRADED if status == "yellow" else HealthState.UNAVAILABLE

    async def metrics(self) -> SearchIndexMetrics:
        try:
            count = await self._client.count(index=self._naming.read_alias)
            stats = await self._client.indices.stats(
                index=self._naming.read_alias, metric="store"
            )
        except NotFoundError:
            return SearchIndexMetrics(chunk_count=0, disk_usage_bytes=0)
        except (es_exceptions.TransportError, es_exceptions.ApiError) as error:
            raise DependencyUnavailableError(
                "The local search service is unavailable"
            ) from error
        total: Any = stats.get("_all", {}).get("primaries", {}).get("store", {})
        return SearchIndexMetrics(
            chunk_count=int(count.get("count", 0)),
            disk_usage_bytes=int(total.get("size_in_bytes", 0)),
        )


def _filters(query: SearchQuery) -> list[dict[str, Any]]:
    """Apply the same access and metadata filters to both retrieval branches."""
    filters: list[dict[str, Any]] = [{"term": {"status": "indexed"}}]
    if query.root_ids:
        filters.append({"terms": {"root_id": list(query.root_ids)}})
    if query.extensions:
        filters.append({"terms": {"extension": list(query.extensions)}})
    created = _range(query.created_after, query.created_before)
    if created:
        filters.append({"range": {"created_at": created}})
    modified = _range(query.modified_after, query.modified_before)
    if modified:
        filters.append({"range": {"modified_at": modified}})
    return filters


def _range(after: datetime | None, before: datetime | None) -> dict[str, str]:
    bounds: dict[str, str] = {}
    if after is not None:
        bounds["gte"] = require_utc(after, "after").isoformat()
    if before is not None:
        bounds["lte"] = require_utc(before, "before").isoformat()
    return bounds


def _to_document(source: SourceDocument, chunk: Chunk) -> dict[str, Any]:
    return {
        "chunk_id": chunk.chunk_id,
        "source_id": source.source_id,
        "root_id": source.root_id,
        "ordinal": chunk.ordinal,
        "text": chunk.text,
        "heading": chunk.heading,
        "embedding": list(chunk.embedding),
        "token_count": chunk.token_count,
        "page_start": chunk.page_start,
        "page_end": chunk.page_end,
        "slide_number": chunk.slide_number,
        "char_start": chunk.char_start,
        "char_end": chunk.char_end,
        "display_name": source.display_name,
        "canonical_uri": source.canonical_uri,
        "extension": source.extension,
        "mime_type": source.mime_type,
        "status": str(source.status),
        "created_at": source.created_at.isoformat(),
        "modified_at": source.modified_at.isoformat(),
        "indexed_at": source.indexed_at.isoformat(),
        "schema_version": source.schema_version,
        "chunking_version": source.chunking_version,
        "extraction_version": source.extraction_version,
        "embedding_model": source.embedding_model,
    }


def _to_ranked_chunk(hit: dict[str, Any]) -> RankedChunk:
    document = hit["_source"]
    return RankedChunk(
        chunk_id=str(document["chunk_id"]),
        source_id=str(document["source_id"]),
        text=str(document["text"]),
        display_name=str(document["display_name"]),
        canonical_uri=str(document["canonical_uri"]),
        extension=str(document["extension"]),
        created_at=require_utc(
            datetime.fromisoformat(str(document["created_at"])), "created_at"
        ),
        modified_at=require_utc(
            datetime.fromisoformat(str(document["modified_at"])), "modified_at"
        ),
        page_start=document.get("page_start"),
        page_end=document.get("page_end"),
        slide_number=document.get("slide_number"),
        heading=document.get("heading"),
    )


def _to_chunk(hit: dict[str, Any]) -> Chunk:
    document = hit["_source"]
    return Chunk(
        chunk_id=str(document["chunk_id"]),
        source_id=str(document["source_id"]),
        ordinal=int(document["ordinal"]),
        text=str(document["text"]),
        token_count=int(document["token_count"]),
        heading=document.get("heading"),
        page_start=document.get("page_start"),
        page_end=document.get("page_end"),
        slide_number=document.get("slide_number"),
        char_start=document.get("char_start"),
        char_end=document.get("char_end"),
    )
