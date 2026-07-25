"""Wire models for the REST interface.

These adapt domain values; they are not the source of truth. Two omissions are
deliberate and load-bearing: no response carries an embedding, and no response
carries a raw absolute path. Clients open files by `source_id`, never by path.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from local_knowledge.application.search.service import SourceContext
from local_knowledge.application.sources.service import SuggestedRoot
from local_knowledge.domain.models import (
    DEFAULT_MAX_FILE_BYTES,
    Chunk,
    HealthState,
    IndexStatus,
    SearchQuery,
    SearchResult,
    Settings,
    SourceDocument,
    WatchRoot,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# -- requests ------------------------------------------------------------------


class SearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=1024)
    limit: int = Field(default=10, ge=1, le=50)
    root_ids: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()
    created_after: datetime | None = None
    created_before: datetime | None = None
    modified_after: datetime | None = None
    modified_before: datetime | None = None

    def to_domain(self) -> SearchQuery:
        return SearchQuery(
            text=self.query,
            limit=self.limit,
            root_ids=self.root_ids,
            extensions=self.extensions,
            created_after=self.created_after,
            created_before=self.created_before,
            modified_after=self.modified_after,
            modified_before=self.modified_before,
        )


class AddRootRequest(StrictModel):
    """The path comes from an OS folder picker in the client, never from a guess."""

    path: str = Field(min_length=1, max_length=4096)
    extensions: tuple[str, ...] | None = None
    max_file_bytes: int | None = Field(default=None, ge=1)


class UpdateSettingsRequest(StrictModel):
    extensions: tuple[str, ...] = Field(min_length=1)
    max_file_bytes: int = Field(default=DEFAULT_MAX_FILE_BYTES, ge=1)
    shortcut: str = Field(default="control+option+k", min_length=1, max_length=64)

    def to_domain(self, indexing_paused: bool) -> Settings:
        return Settings(
            extensions=self.extensions,
            max_file_bytes=self.max_file_bytes,
            indexing_paused=indexing_paused,
            shortcut=self.shortcut,
        )


class RescanRequest(StrictModel):
    root_id: str | None = None


# -- responses -----------------------------------------------------------------


class SearchResultResponse(StrictModel):
    source_id: str
    canonical_uri: str
    display_name: str
    extension: str
    created_at: datetime
    modified_at: datetime
    fused_score: float
    snippet: str
    matched_chunk_id: str
    supporting_chunk_ids: tuple[str, ...]
    page_start: int | None
    page_end: int | None
    slide_number: int | None
    heading: str | None

    @classmethod
    def from_domain(cls, result: SearchResult) -> SearchResultResponse:
        return cls(
            source_id=result.source_id,
            canonical_uri=result.canonical_uri,
            display_name=result.display_name,
            extension=result.extension,
            created_at=result.created_at,
            modified_at=result.modified_at,
            fused_score=result.fused_score,
            snippet=result.snippet,
            matched_chunk_id=result.matched_chunk_id,
            supporting_chunk_ids=result.supporting_chunk_ids,
            page_start=result.page_start,
            page_end=result.page_end,
            slide_number=result.slide_number,
            heading=result.heading,
        )


class SearchResponse(StrictModel):
    results: tuple[SearchResultResponse, ...]


class RootResponse(StrictModel):
    root_id: str
    display_path: str
    approved_at: datetime
    enabled: bool
    paused: bool
    extensions: tuple[str, ...] | None
    max_file_bytes: int | None
    last_scan_at: datetime | None
    watcher_health: HealthState
    error_code: str | None

    @classmethod
    def from_domain(cls, root: WatchRoot) -> RootResponse:
        return cls(
            root_id=root.root_id,
            display_path=root.display_path,
            approved_at=root.approved_at,
            enabled=root.enabled,
            paused=root.paused,
            extensions=root.extensions,
            max_file_bytes=root.max_file_bytes,
            last_scan_at=root.last_scan_at,
            watcher_health=root.watcher_health,
            error_code=root.error_code,
        )


class SuggestedRootResponse(StrictModel):
    display_path: str
    already_approved: bool

    @classmethod
    def from_domain(cls, suggestion: SuggestedRoot) -> SuggestedRootResponse:
        return cls(
            display_path=suggestion.display_path,
            already_approved=suggestion.already_approved,
        )


class SourceResponse(StrictModel):
    source_id: str
    root_id: str
    canonical_uri: str
    display_name: str
    extension: str
    mime_type: str
    byte_size: int
    created_at: datetime
    modified_at: datetime
    indexed_at: datetime
    status: str
    error_code: str | None

    @classmethod
    def from_domain(cls, source: SourceDocument) -> SourceResponse:
        return cls(
            source_id=source.source_id,
            root_id=source.root_id,
            canonical_uri=source.canonical_uri,
            display_name=source.display_name,
            extension=source.extension,
            mime_type=source.mime_type,
            byte_size=source.byte_size,
            created_at=source.created_at,
            modified_at=source.modified_at,
            indexed_at=source.indexed_at,
            status=str(source.status),
            error_code=source.error_code,
        )


class SourcesResponse(StrictModel):
    roots: tuple[RootResponse, ...]
    suggestions: tuple[SuggestedRootResponse, ...]


class ChunkResponse(StrictModel):
    chunk_id: str
    ordinal: int
    text: str
    token_count: int
    heading: str | None
    page_start: int | None
    page_end: int | None
    slide_number: int | None

    @classmethod
    def from_domain(cls, chunk: Chunk) -> ChunkResponse:
        return cls(
            chunk_id=chunk.chunk_id,
            ordinal=chunk.ordinal,
            text=chunk.text,
            token_count=chunk.token_count,
            heading=chunk.heading,
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            slide_number=chunk.slide_number,
        )


class SourceContextResponse(StrictModel):
    source_id: str
    canonical_uri: str
    display_name: str
    extension: str
    chunks: tuple[ChunkResponse, ...]

    @classmethod
    def from_domain(cls, context: SourceContext) -> SourceContextResponse:
        return cls(
            source_id=context.source_id,
            canonical_uri=context.canonical_uri,
            display_name=context.display_name,
            extension=context.extension,
            chunks=tuple(ChunkResponse.from_domain(x) for x in context.chunks),
        )


class SettingsResponse(StrictModel):
    extensions: tuple[str, ...]
    max_file_bytes: int
    indexing_paused: bool
    shortcut: str

    @classmethod
    def from_domain(cls, settings: Settings) -> SettingsResponse:
        return cls(
            extensions=settings.extensions,
            max_file_bytes=settings.max_file_bytes,
            indexing_paused=settings.indexing_paused,
            shortcut=settings.shortcut,
        )


class FailureCountResponse(StrictModel):
    error_code: str
    count: int


class StatusResponse(StrictModel):
    service: HealthState
    sqlite: HealthState
    elasticsearch: HealthState
    ollama: HealthState
    watcher: HealthState
    source_count: int
    chunk_count: int
    index_size_bytes: int
    active_jobs: int
    queued_jobs: int
    failures: tuple[FailureCountResponse, ...]
    last_scan_at: datetime | None
    indexing_paused: bool
    schema_version: int
    chunking_version: str
    embedding_model: str

    @classmethod
    def from_domain(cls, status: IndexStatus) -> StatusResponse:
        return cls(
            service=status.service,
            sqlite=status.sqlite,
            elasticsearch=status.elasticsearch,
            ollama=status.ollama,
            watcher=status.watcher,
            source_count=status.source_count,
            chunk_count=status.chunk_count,
            index_size_bytes=status.index_size_bytes,
            active_jobs=status.active_jobs,
            queued_jobs=status.queued_jobs,
            failures=tuple(
                FailureCountResponse(error_code=code, count=count)
                for code, count in status.failure_counts
            ),
            last_scan_at=status.last_scan_at,
            indexing_paused=status.indexing_paused,
            schema_version=status.schema_version,
            chunking_version=status.chunking_version,
            embedding_model=status.embedding_model,
        )


class AcceptedResponse(StrictModel):
    accepted: bool = True
    queued_jobs: int = 0


class ErrorBody(StrictModel):
    code: str
    message: str


class ErrorResponse(StrictModel):
    error: ErrorBody


class HealthResponse(StrictModel):
    status: str
