"""Retrieval, context expansion, and validated opening.

This is the only place ranking happens. REST, MCP, and the macOS client all call
these methods, so a change to filtering or ordering reaches every surface at once
and cannot drift between them.

Fusion runs here rather than in Elasticsearch so ranking behavior does not depend
on a license tier and the search backend stays replaceable.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.application.ranking import reciprocal_rank_fusion
from local_knowledge.application.security import canonical_file
from local_knowledge.domain.errors import (
    PathSecurityError,
    SourceNotFoundError,
    ValidationError,
)
from local_knowledge.domain.models import (
    Chunk,
    SearchQuery,
    SearchResult,
    SourceDocument,
    SourceStatus,
    WatchRoot,
    normalize_extension,
)
from local_knowledge.domain.ports import (
    Embedder,
    FileOpener,
    SearchIndex,
    StateRepository,
)

_LOGGER = get_logger("search.service")

# Retrieve well beyond `limit` from each branch: fusion and per-source grouping
# both discard candidates, so a narrow branch would starve the final page.
CANDIDATE_MULTIPLIER: Final = 5
MIN_CANDIDATES: Final = 50
MAX_CANDIDATES: Final = 200
MAX_CONTEXT_NEIGHBORS: Final = 5
MAX_CONTEXT_CHUNK_IDS: Final = 10
MAX_RECENT_LIMIT: Final = 50


@dataclass(frozen=True, slots=True)
class SourceContext:
    """Indexed text around a hit. Never re-reads the original file."""

    source_id: str
    canonical_uri: str
    display_name: str
    extension: str
    chunks: tuple[Chunk, ...]


class SearchService:
    def __init__(
        self,
        *,
        state: StateRepository,
        search_index: SearchIndex,
        embedder: Embedder,
        opener: FileOpener,
    ) -> None:
        self._state = state
        self._search_index = search_index
        self._embedder = embedder
        self._opener = opener

    # -- search ------------------------------------------------------------

    async def search(self, query: SearchQuery) -> tuple[SearchResult, ...]:
        scoped = self._scope_to_approved_roots(query)
        if scoped is None:
            return ()
        candidates = min(
            max(scoped.limit * CANDIDATE_MULTIPLIER, MIN_CANDIDATES), MAX_CANDIDATES
        )
        # The query embedding is required: falling back to lexical-only would
        # silently change what the user is shown without telling them.
        vector = await self._embedder.embed_query(scoped.text)
        lexical, semantic = await asyncio.gather(
            self._search_index.lexical_search(scoped, candidates),
            self._search_index.vector_search(scoped, vector, candidates),
        )
        results = reciprocal_rank_fusion(lexical, semantic, scoped.limit)
        log_event(
            _LOGGER,
            20,
            "search_completed",
            limit=scoped.limit,
            candidates=candidates,
            result_count=len(results),
        )
        return results

    def _scope_to_approved_roots(self, query: SearchQuery) -> SearchQuery | None:
        """Constrain every query to roots the user has approved and enabled.

        An empty root filter means "everywhere I approved", not "everywhere", so
        the filter is always populated explicitly before it reaches the index.
        """
        enabled = {root.root_id for root in self._state.list_roots() if root.enabled}
        if not enabled:
            return None
        if query.root_ids:
            unknown = set(query.root_ids) - enabled
            if unknown:
                raise ValidationError("One of the requested folders is not available")
            allowed = tuple(sorted(set(query.root_ids)))
        else:
            allowed = tuple(sorted(enabled))
        return replace(query, root_ids=allowed)

    # -- context -----------------------------------------------------------

    async def source_context(
        self,
        source_id: str,
        chunk_ids: tuple[str, ...] = (),
        neighbors: int = 1,
    ) -> SourceContext:
        source = self._require_indexed_source(source_id)
        if neighbors < 0:
            raise ValidationError("The neighbor count cannot be negative")
        bounded_ids = tuple(chunk_ids)[:MAX_CONTEXT_CHUNK_IDS]
        chunks = await self._search_index.source_chunks(
            source_id, bounded_ids, min(neighbors, MAX_CONTEXT_NEIGHBORS)
        )
        return SourceContext(
            source_id=source.source_id,
            canonical_uri=source.canonical_uri,
            display_name=source.display_name,
            extension=source.extension,
            chunks=chunks,
        )

    # -- recent ------------------------------------------------------------

    def recent_sources(
        self,
        limit: int = 10,
        root_ids: tuple[str, ...] = (),
        extensions: tuple[str, ...] = (),
    ) -> tuple[SourceDocument, ...]:
        if not 1 <= limit <= MAX_RECENT_LIMIT:
            raise ValidationError(f"The limit must be between 1 and {MAX_RECENT_LIMIT}")
        enabled = {root.root_id for root in self._state.list_roots() if root.enabled}
        if not enabled:
            return ()
        if root_ids:
            unknown = set(root_ids) - enabled
            if unknown:
                raise ValidationError("One of the requested folders is not available")
            scoped = tuple(sorted(set(root_ids)))
        else:
            scoped = tuple(sorted(enabled))
        normalized = tuple(sorted({normalize_extension(x) for x in extensions}))
        return self._state.recent_sources(limit, scoped, normalized)

    # -- opening -----------------------------------------------------------

    async def open_source(self, source_id: str) -> SourceDocument:
        """Open an indexed source on this Mac after re-validating it.

        The caller supplies an identifier and nothing else. The path is resolved
        from trusted local state and re-checked from scratch, because the file may
        have been replaced by a symlink, moved outside its root, or deleted since
        it was indexed.
        """
        source = self._require_indexed_source(source_id)
        root = self._state.get_root(source.root_id)
        if root is None or not root.enabled:
            raise PathSecurityError("This file's folder is no longer approved")
        resolved = self._validated_path(source, root)
        # A blocking launch must not stall the event loop.
        await asyncio.to_thread(self._opener.open, resolved)
        log_event(_LOGGER, 20, "open_source_authorized", source_id=source_id)
        return source

    def _validated_path(self, source: SourceDocument, root: WatchRoot) -> Path:
        resolved = canonical_file(Path(source.canonical_path), root)
        if resolved.suffix.lower() != source.extension:
            raise PathSecurityError("This file no longer matches its indexed type")
        settings = self._state.get_settings()
        allowed = (
            root.extensions if root.extensions is not None else settings.extensions
        )
        if source.extension not in allowed:
            raise PathSecurityError("This file type is no longer allowed")
        return resolved

    def _require_indexed_source(self, source_id: str) -> SourceDocument:
        source = self._state.get_source(source_id)
        if source is None:
            raise SourceNotFoundError("That source is not in the index")
        if source.status is not SourceStatus.INDEXED:
            raise SourceNotFoundError("That source is not currently indexed")
        return source
