"""Framework-independent domain contracts."""

from local_knowledge.domain.models import (
    Chunk,
    ExtractedBlock,
    HealthState,
    IndexJob,
    IndexJobKind,
    IndexJobState,
    IndexStatus,
    SearchQuery,
    SearchResult,
    Settings,
    SourceDocument,
    SourceStatus,
    WatchRoot,
)

__all__ = [
    "Chunk",
    "ExtractedBlock",
    "HealthState",
    "IndexJob",
    "IndexJobKind",
    "IndexJobState",
    "IndexStatus",
    "SearchQuery",
    "SearchResult",
    "Settings",
    "SourceDocument",
    "SourceStatus",
    "WatchRoot",
]
