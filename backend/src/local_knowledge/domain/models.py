"""Immutable domain values shared by all interfaces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Self

DEFAULT_EXTENSIONS = (".md", ".pdf", ".pptx", ".txt")
DEFAULT_MAX_FILE_BYTES = 100 * 1024 * 1024
SCHEMA_VERSION = 1
CHUNKING_VERSION = "paragraph-v1"
EXTRACTION_VERSION = "extractors-v1"
EMBEDDING_MODEL = "embeddinggemma"
EMBEDDING_DIMENSIONS = 768


def utc_now() -> datetime:
    return datetime.now(UTC)


def require_utc(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(UTC)


class SourceStatus(StrEnum):
    PENDING = "pending"
    INDEXED = "indexed"
    FAILED = "failed"
    MISSING = "missing"
    EXCLUDED = "excluded"


class IndexJobKind(StrEnum):
    SCAN = "scan"
    ADD = "add"
    UPDATE = "update"
    MOVE = "move"
    DELETE = "delete"
    REBUILD = "rebuild"


class IndexJobState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WatchEventKind(StrEnum):
    CREATED = "created"
    MODIFIED = "modified"
    DELETED = "deleted"
    MOVED = "moved"


class HealthState(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class Settings:
    extensions: tuple[str, ...] = DEFAULT_EXTENSIONS
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    indexing_paused: bool = False
    shortcut: str = "control+option+k"

    def __post_init__(self) -> None:
        normalized = tuple(sorted({normalize_extension(x) for x in self.extensions}))
        if not normalized:
            raise ValueError("At least one extension is required")
        if self.max_file_bytes <= 0:
            raise ValueError("max_file_bytes must be positive")
        object.__setattr__(self, "extensions", normalized)


def normalize_extension(value: str) -> str:
    extension = value.strip().lower()
    if not extension:
        raise ValueError("Extension cannot be empty")
    if not extension.startswith("."):
        extension = f".{extension}"
    if "/" in extension or "\\" in extension or len(extension) > 16:
        raise ValueError("Invalid extension")
    return extension


@dataclass(frozen=True, slots=True)
class WatchRoot:
    root_id: str
    canonical_path: str
    display_path: str
    approved_at: datetime
    enabled: bool = True
    paused: bool = False
    extensions: tuple[str, ...] | None = None
    max_file_bytes: int | None = None
    last_scan_at: datetime | None = None
    watcher_health: HealthState = HealthState.HEALTHY
    error_code: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "approved_at", require_utc(self.approved_at, "approved_at")
        )
        if self.last_scan_at is not None:
            object.__setattr__(
                self, "last_scan_at", require_utc(self.last_scan_at, "last_scan_at")
            )
        if self.extensions is not None:
            object.__setattr__(
                self,
                "extensions",
                tuple(sorted({normalize_extension(x) for x in self.extensions})),
            )
        if self.max_file_bytes is not None and self.max_file_bytes <= 0:
            raise ValueError("max_file_bytes must be positive")


@dataclass(frozen=True, slots=True)
class SourceDocument:
    source_id: str
    root_id: str
    canonical_uri: str
    canonical_path: str
    display_name: str
    mime_type: str
    extension: str
    byte_size: int
    content_sha256: str
    created_at: datetime
    modified_at: datetime
    indexed_at: datetime
    status: SourceStatus
    source_type: str = "local_file"
    extraction_version: str = EXTRACTION_VERSION
    chunking_version: str = CHUNKING_VERSION
    embedding_model: str = EMBEDDING_MODEL
    embedding_dimensions: int = EMBEDDING_DIMENSIONS
    schema_version: int = SCHEMA_VERSION
    error_code: str | None = None
    error_message: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "extension", normalize_extension(self.extension))
        for field_name in ("created_at", "modified_at", "indexed_at"):
            object.__setattr__(
                self, field_name, require_utc(getattr(self, field_name), field_name)
            )
        if self.byte_size < 0:
            raise ValueError("byte_size cannot be negative")
        if len(self.content_sha256) != 64:
            raise ValueError("content_sha256 must be a SHA-256 hex digest")
        if self.embedding_dimensions <= 0:
            raise ValueError("embedding_dimensions must be positive")


@dataclass(frozen=True, slots=True)
class WatchEvent:
    """A filesystem hint. Events are advisory, never an authoritative log."""

    kind: WatchEventKind
    path: str
    previous_path: str | None = None

    def __post_init__(self) -> None:
        if not self.path:
            raise ValueError("Watch events require a path")
        if self.kind is WatchEventKind.MOVED and not self.previous_path:
            raise ValueError("Move events require a previous path")


@dataclass(frozen=True, slots=True)
class FileStat:
    """A single filesystem observation used for change detection."""

    byte_size: int
    modified_at: datetime
    created_at: datetime
    is_regular_file: bool
    is_symlink: bool
    # True when the file is a cloud placeholder whose contents are not on disk.
    # Reading such a file makes the operating system download it, so ingestion has
    # to recognise it and leave it alone.
    is_dataless: bool = False

    def __post_init__(self) -> None:
        for field_name in ("modified_at", "created_at"):
            object.__setattr__(
                self, field_name, require_utc(getattr(self, field_name), field_name)
            )

    def matches(self, other: FileStat) -> bool:
        """Two samples are identical when size and modification time agree."""
        return (
            self.byte_size == other.byte_size and self.modified_at == other.modified_at
        )


@dataclass(frozen=True, slots=True)
class ExtractionLimits:
    """Bounds protecting parsers from malformed or adversarial input."""

    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_expanded_bytes: int = 512 * 1024 * 1024
    max_archive_members: int = 4096
    max_xml_depth: int = 64
    max_blocks: int = 200_000
    max_pages: int = 5_000
    max_seconds: float = 60.0
    max_decoded_characters: int = 40_000_000

    def __post_init__(self) -> None:
        for field_name in (
            "max_file_bytes",
            "max_expanded_bytes",
            "max_archive_members",
            "max_xml_depth",
            "max_blocks",
            "max_pages",
            "max_decoded_characters",
        ):
            if getattr(self, field_name) <= 0:
                raise ValueError(f"{field_name} must be positive")
        if self.max_seconds <= 0:
            raise ValueError("max_seconds must be positive")


@dataclass(frozen=True, slots=True)
class ExtractedBlock:
    text: str
    heading: str | None = None
    page_number: int | None = None
    slide_number: int | None = None
    char_start: int | None = None
    char_end: int | None = None

    def __post_init__(self) -> None:
        normalized = (
            " ".join(self.text.split()) if "\n" not in self.text else self.text.strip()
        )
        object.__setattr__(self, "text", normalized)
        if self.page_number is not None and self.page_number < 1:
            raise ValueError("page_number must be one-based")
        if self.slide_number is not None and self.slide_number < 1:
            raise ValueError("slide_number must be one-based")


@dataclass(frozen=True, slots=True)
class Chunk:
    chunk_id: str
    source_id: str
    ordinal: int
    text: str
    token_count: int
    embedding: tuple[float, ...] = ()
    heading: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    slide_number: int | None = None
    char_start: int | None = None
    char_end: int | None = None

    def __post_init__(self) -> None:
        if self.ordinal < 0:
            raise ValueError("ordinal cannot be negative")
        if not self.text.strip():
            raise ValueError("Chunk text cannot be empty")
        if self.token_count <= 0:
            raise ValueError("token_count must be positive")
        if self.embedding and len(self.embedding) != EMBEDDING_DIMENSIONS:
            raise ValueError(
                f"Expected {EMBEDDING_DIMENSIONS} embedding dimensions, "
                f"received {len(self.embedding)}"
            )

    def with_embedding(self, embedding: tuple[float, ...]) -> Self:
        return self.__class__(
            chunk_id=self.chunk_id,
            source_id=self.source_id,
            ordinal=self.ordinal,
            text=self.text,
            token_count=self.token_count,
            embedding=embedding,
            heading=self.heading,
            page_start=self.page_start,
            page_end=self.page_end,
            slide_number=self.slide_number,
            char_start=self.char_start,
            char_end=self.char_end,
        )


@dataclass(frozen=True, slots=True)
class IndexJob:
    job_id: str
    kind: IndexJobKind
    state: IndexJobState
    root_id: str
    source_id: str | None
    attempt_count: int
    created_at: datetime
    updated_at: datetime
    error_code: str | None = None
    retry_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "created_at", require_utc(self.created_at, "created_at")
        )
        object.__setattr__(
            self, "updated_at", require_utc(self.updated_at, "updated_at")
        )
        if self.retry_at is not None:
            object.__setattr__(self, "retry_at", require_utc(self.retry_at, "retry_at"))
        if self.attempt_count < 0:
            raise ValueError("attempt_count cannot be negative")


@dataclass(frozen=True, slots=True)
class SearchQuery:
    text: str
    limit: int = 10
    root_ids: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()
    created_after: datetime | None = None
    created_before: datetime | None = None
    modified_after: datetime | None = None
    modified_before: datetime | None = None

    def __post_init__(self) -> None:
        normalized_text = self.text.strip()
        if not normalized_text:
            raise ValueError("Search text cannot be empty")
        if not 1 <= self.limit <= 50:
            raise ValueError("Search limit must be between 1 and 50")
        object.__setattr__(self, "text", normalized_text)
        object.__setattr__(
            self,
            "extensions",
            tuple(sorted({normalize_extension(x) for x in self.extensions})),
        )
        for field_name in (
            "created_after",
            "created_before",
            "modified_after",
            "modified_before",
        ):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, require_utc(value, field_name))


@dataclass(frozen=True, slots=True)
class RankedChunk:
    chunk_id: str
    source_id: str
    text: str
    display_name: str
    canonical_uri: str
    extension: str
    created_at: datetime
    modified_at: datetime
    page_start: int | None = None
    page_end: int | None = None
    slide_number: int | None = None
    heading: str | None = None


@dataclass(frozen=True, slots=True)
class SearchResult:
    source_id: str
    canonical_uri: str
    display_name: str
    extension: str
    created_at: datetime
    modified_at: datetime
    fused_score: float
    snippet: str
    matched_chunk_id: str
    supporting_chunk_ids: tuple[str, ...] = ()
    page_start: int | None = None
    page_end: int | None = None
    slide_number: int | None = None
    heading: str | None = None


@dataclass(frozen=True, slots=True)
class SearchIndexMetrics:
    chunk_count: int
    disk_usage_bytes: int

    def __post_init__(self) -> None:
        if self.chunk_count < 0 or self.disk_usage_bytes < 0:
            raise ValueError("Search-index metrics cannot be negative")


@dataclass(frozen=True, slots=True)
class IndexStatus:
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
    failure_counts: tuple[tuple[str, int], ...]
    last_scan_at: datetime | None
    indexing_paused: bool
    schema_version: int = SCHEMA_VERSION
    chunking_version: str = CHUNKING_VERSION
    embedding_model: str = EMBEDDING_MODEL
