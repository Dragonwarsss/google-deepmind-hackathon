"""Ingestion orchestration: discovery, durable jobs, and the indexing pipeline.

Two invariants drive the design.

*Idempotence.* Job identifiers are derived from the work to be done, not from the
event that requested it, so a burst of filesystem events collapses into one job.
Chunk identifiers derive from content, so re-running a job that already succeeded
produces byte-identical documents.

*Durability before cost.* A source row and its job are written before any parsing
or embedding happens, so a crash mid-pipeline leaves work that can be resumed
rather than silently lost. Filesystem events are hints; a periodic reconciliation
pass is what guarantees the index eventually matches disk.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

from local_knowledge.application.chunking import SemanticChunker
from local_knowledge.application.config import RuntimeConfig
from local_knowledge.application.indexing.policy import (
    ExclusionReason,
    IngestionPolicy,
    effective_limits,
)
from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.application.security import is_within
from local_knowledge.domain.errors import (
    DependencyUnavailableError,
    EmptyDocumentError,
    ExtractionLimitError,
    LocalKnowledgeError,
    PathSecurityError,
    RootNotFoundError,
    SchemaMismatchError,
    UnsupportedSourceError,
)
from local_knowledge.domain.models import (
    CHUNKING_VERSION,
    EXTRACTION_VERSION,
    Chunk,
    FileStat,
    HealthState,
    IndexJob,
    IndexJobKind,
    IndexJobState,
    Settings,
    SourceDocument,
    SourceStatus,
    WatchEvent,
    WatchEventKind,
    WatchRoot,
)
from local_knowledge.domain.ports import (
    Clock,
    Embedder,
    ExtractorRegistry,
    FileSystemGateway,
    SearchIndex,
    StateRepository,
)

_LOGGER = get_logger("indexing.service")

EMBEDDING_FINGERPRINT_KEY: Final = "embedding_fingerprint"

STABILITY_SAMPLE_SECONDS: Final = 0.5
STABILITY_TIMEOUT_SECONDS: Final = 30.0
MAX_JOB_ATTEMPTS: Final = 5
RETRY_BASE_SECONDS: Final = 60.0
RETRY_CEILING_SECONDS: Final = 3600.0

# Failures that a later attempt could plausibly resolve. Everything else is a
# property of the bytes on disk and will fail identically forever.
_TRANSIENT_ERRORS: Final = (DependencyUnavailableError, OSError, TimeoutError)
_PERMANENT_ERRORS: Final = (
    UnsupportedSourceError,
    EmptyDocumentError,
    ExtractionLimitError,
    PathSecurityError,
    SchemaMismatchError,
)


def _job_id(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:32]


def canonical_file_uri(path: Path) -> str:
    """Percent-encoded canonical `file://` URI."""
    return path.as_uri()


@dataclass(frozen=True, slots=True)
class DiscoveredFile:
    path: Path
    stat: FileStat
    content_sha256: str


@dataclass(frozen=True, slots=True)
class ScanReport:
    root_id: str
    registered: int
    unchanged: int
    excluded: int
    removed: int


class IndexingService:
    def __init__(
        self,
        *,
        state: StateRepository,
        search_index: SearchIndex,
        embedder: Embedder,
        chunker: SemanticChunker,
        extractors: ExtractorRegistry,
        filesystem: FileSystemGateway,
        policy: IngestionPolicy,
        clock: Clock,
        config: RuntimeConfig,
    ) -> None:
        self._state = state
        self._search_index = search_index
        self._embedder = embedder
        self._chunker = chunker
        self._extractors = extractors
        self._filesystem = filesystem
        self._policy = policy
        self._clock = clock
        self._config = config
        self._semaphore = asyncio.Semaphore(config.index_concurrency)

    # -- startup -----------------------------------------------------------

    def recover_interrupted_jobs(self) -> int:
        """Return jobs a crash left running to the queue."""
        count = self._state.requeue_interrupted_jobs(self._clock.now())
        if count:
            log_event(_LOGGER, 20, "jobs_recovered", queued_jobs=count)
        return count

    async def ensure_embedding_fingerprint(self) -> bool:
        """Detect a changed embedding configuration and schedule a rebuild.

        Vectors produced by a different model revision, prompt convention, or
        dimension are not comparable with the ones already stored, so the only
        safe response is a full, explicit rebuild.
        """
        try:
            current = await self._embedder.fingerprint()
        except DependencyUnavailableError:
            log_event(
                _LOGGER,
                30,
                "embedding_fingerprint_unavailable",
                error_code="dependency_unavailable",
            )
            return False
        stored = self._state.get_runtime_value(EMBEDDING_FINGERPRINT_KEY)
        if stored == current:
            return False
        self._state.set_runtime_value(EMBEDDING_FINGERPRINT_KEY, current)
        if stored is None:
            return False
        log_event(_LOGGER, 30, "embedding_fingerprint_changed", error_code="rebuild")
        for root in self._state.list_roots():
            self._enqueue(IndexJobKind.REBUILD, root.root_id, None)
        return True

    # -- job queue ---------------------------------------------------------

    def _enqueue(
        self,
        kind: IndexJobKind,
        root_id: str,
        source_id: str | None,
        *,
        discriminator: str = "",
    ) -> IndexJob:
        """Register durable work, coalescing duplicates.

        An identical job that is still pending or running already covers this
        request, so re-enqueueing would only inflate the queue.
        """
        job_id = _job_id(root_id, str(kind), source_id or "", discriminator)
        existing = self._state.get_job(job_id)
        if existing is not None and existing.state in {
            IndexJobState.PENDING,
            IndexJobState.RUNNING,
        }:
            return existing
        now = self._clock.now()
        job = IndexJob(
            job_id=job_id,
            kind=kind,
            state=IndexJobState.PENDING,
            root_id=root_id,
            source_id=source_id,
            attempt_count=0,
            created_at=now if existing is None else existing.created_at,
            updated_at=now,
            error_code=None,
            retry_at=None,
        )
        self._state.upsert_job(job)
        return job

    def enqueue_root_scan(self, root_id: str) -> IndexJob:
        return self._enqueue(IndexJobKind.SCAN, root_id, None)

    def enqueue_all_root_scans(self) -> tuple[IndexJob, ...]:
        return tuple(
            self.enqueue_root_scan(root.root_id)
            for root in self._state.list_roots()
            if root.enabled
        )

    async def process_due_jobs(self, limit: int | None = None) -> int:
        """Claim and run due jobs with bounded concurrency."""
        if self._state.get_settings().indexing_paused:
            return 0
        batch = limit or self._config.index_concurrency
        jobs = self._state.claim_due_jobs(self._clock.now(), batch)
        if not jobs:
            return 0
        await asyncio.gather(*(self._run_job(job) for job in jobs))
        return len(jobs)

    async def _run_job(self, job: IndexJob) -> None:
        async with self._semaphore:
            try:
                await self._dispatch(job)
            except asyncio.CancelledError:
                # Cancellation must leave durable state consistent: return the
                # job to the queue rather than losing or failing it.
                self._finish(job, IndexJobState.PENDING, None)
                raise
            except LocalKnowledgeError as error:
                self._handle_job_failure(job, error.code, error, error.public_message)
            except OSError as error:
                self._handle_job_failure(
                    job, "filesystem_error", error, "The file could not be read"
                )
            else:
                self._finish(job, IndexJobState.SUCCEEDED, None)

    async def _dispatch(self, job: IndexJob) -> None:
        root = self._state.get_root(job.root_id)
        if root is None:
            # The root was removed while this job waited. Its derived state is
            # already gone, so the job is complete by definition.
            return
        match job.kind:
            case IndexJobKind.SCAN:
                await self.scan_root(root)
            case IndexJobKind.REBUILD:
                await self.rebuild_root(root)
            case IndexJobKind.ADD | IndexJobKind.UPDATE:
                await self._index_source(job.source_id)
            case IndexJobKind.MOVE:
                await self._apply_move(job.source_id)
            case IndexJobKind.DELETE:
                await self._purge_source(job.source_id)

    def _handle_job_failure(
        self,
        job: IndexJob,
        error_code: str,
        error: Exception,
        public_message: str,
    ) -> None:
        transient = isinstance(error, _TRANSIENT_ERRORS) and not isinstance(
            error, _PERMANENT_ERRORS
        )
        retryable = transient and job.attempt_count < MAX_JOB_ATTEMPTS
        if retryable:
            delay = min(
                RETRY_BASE_SECONDS * (2 ** max(job.attempt_count - 1, 0)),
                RETRY_CEILING_SECONDS,
            )
            self._finish(
                job,
                IndexJobState.PENDING,
                error_code,
                retry_at=self._clock.now() + timedelta(seconds=delay),
            )
        else:
            self._finish(job, IndexJobState.FAILED, error_code)
            if job.source_id is not None:
                self._mark_source_failed(job.source_id, error_code, public_message)
        log_event(
            _LOGGER,
            30,
            "job_failed",
            job_id=job.job_id,
            job_kind=str(job.kind),
            root_id=job.root_id,
            error_code=error_code,
            attempt_count=job.attempt_count,
        )

    def _finish(
        self,
        job: IndexJob,
        state: IndexJobState,
        error_code: str | None,
        *,
        retry_at: datetime | None = None,
    ) -> None:
        self._state.upsert_job(
            IndexJob(
                job_id=job.job_id,
                kind=job.kind,
                state=state,
                root_id=job.root_id,
                source_id=job.source_id,
                attempt_count=job.attempt_count,
                created_at=job.created_at,
                updated_at=self._clock.now(),
                error_code=error_code,
                retry_at=retry_at,
            )
        )

    # -- scanning ----------------------------------------------------------

    async def scan_root(self, root: WatchRoot) -> ScanReport:
        """Walk a root, register work for changed files, and drop stale records.

        This is the reconciliation pass. Because it compares the whole tree against
        the registry, a coalesced or dropped filesystem event cannot cause
        permanent drift.
        """
        settings = self._state.get_settings()
        root_path = Path(root.canonical_path)
        if not root_path.is_dir():
            self._state.update_root_health(
                root.root_id, HealthState.UNAVAILABLE, "root_unavailable"
            )
            raise PathSecurityError("The approved folder is no longer available")
        self._state.update_root_health(root.root_id, HealthState.HEALTHY, None)

        seen: set[str] = set()
        registered = 0
        unchanged = 0
        excluded = 0

        for path in self._filesystem.walk_files(root_path):
            stat = self._filesystem.stat(path)
            decision = self._policy.evaluate(path, stat, root, settings)
            if not decision.accepted or stat is None:
                excluded += 1
                self._record_exclusion(path, decision.reason)
                continue
            seen.add(str(path))
            if await self._register_candidate(root, path, stat, settings) is None:
                unchanged += 1
            else:
                registered += 1

        removed = self._retire_missing_sources(root, seen)
        self._state.update_root_scan(root.root_id)
        report = ScanReport(
            root_id=root.root_id,
            registered=registered,
            unchanged=unchanged,
            excluded=excluded,
            removed=removed,
        )
        log_event(
            _LOGGER,
            20,
            "root_scanned",
            root_id=root.root_id,
            source_count=registered + unchanged,
        )
        return report

    async def rebuild_root(self, root: WatchRoot) -> ScanReport:
        """Drop derived chunks for a root and index it again from disk.

        Source identity survives a rebuild. A `source_id` is the stable handle
        clients and MCP callers hold, and the file has not changed just because the
        embedding model or chunker did, so the rows are reset to pending rather
        than deleted and reissued with new identifiers.
        """
        await self._search_index.delete_root(root.root_id)
        for source in self._state.list_sources(root.root_id):
            self._state.upsert_source(
                replace(
                    source,
                    status=SourceStatus.PENDING,
                    error_code=None,
                    error_message=None,
                )
            )
        log_event(_LOGGER, 20, "root_rebuild_started", root_id=root.root_id)
        return await self.scan_root(root)

    def _record_exclusion(self, path: Path, reason: ExclusionReason | None) -> None:
        """Retire a source that no longer qualifies for indexing."""
        existing = self._state.get_source_by_path(str(path))
        if existing is None:
            return
        self._enqueue(IndexJobKind.DELETE, existing.root_id, existing.source_id)
        log_event(
            _LOGGER,
            20,
            "source_excluded",
            source_id=existing.source_id,
            error_code=str(reason) if reason else None,
        )

    def _retire_missing_sources(self, root: WatchRoot, seen: set[str]) -> int:
        removed = 0
        for source in self._state.list_sources(root.root_id):
            if source.canonical_path in seen:
                continue
            self._enqueue(IndexJobKind.DELETE, root.root_id, source.source_id)
            removed += 1
        return removed

    # -- registration ------------------------------------------------------

    async def _register_candidate(
        self,
        root: WatchRoot,
        path: Path,
        stat: FileStat,
        settings: Settings,
    ) -> IndexJob | None:
        """Persist cheap metadata and queue expensive work, or skip unchanged bytes.

        Hashing happens here because change detection needs it and it streams. The
        expensive parse-and-embed step is deferred to the job so a crash before it
        loses nothing.
        """
        limits = effective_limits(root, settings)
        content_sha256 = self._filesystem.sha256(path, limits.max_file_bytes)
        existing = self._state.get_source_by_path(str(path))

        if (
            existing is not None
            and existing.status is SourceStatus.INDEXED
            and existing.content_sha256 == content_sha256
            and existing.byte_size == stat.byte_size
            and existing.modified_at == stat.modified_at
            # A version bump invalidates stored chunks even when the bytes match.
            and existing.chunking_version == CHUNKING_VERSION
            and existing.extraction_version == EXTRACTION_VERSION
        ):
            return None

        if existing is None:
            # A file that vanished from one path and reappeared at another with
            # identical bytes is a rename; keep its identity so saved references
            # and supporting chunk IDs remain meaningful.
            relocated = self._state.find_source_by_content(
                root.root_id, content_sha256, stat.byte_size
            )
            if relocated is not None and not Path(relocated.canonical_path).exists():
                return await self._relocate_source(relocated, root, path, stat)

        source_id = existing.source_id if existing is not None else str(uuid.uuid4())
        # The kind turns on whether anything is in the search index yet, not on
        # whether a row exists. A second event for a source that is still pending
        # must land on the same job as the first, or a burst would queue one ADD
        # plus one UPDATE for identical work.
        kind = (
            IndexJobKind.UPDATE
            if existing is not None and existing.status is SourceStatus.INDEXED
            else IndexJobKind.ADD
        )
        self._state.upsert_source(
            self._pending_source(
                source_id=source_id,
                root=root,
                path=path,
                stat=stat,
                content_sha256=content_sha256,
                created_at=existing.created_at if existing else stat.created_at,
            )
        )
        return self._enqueue(
            kind, root.root_id, source_id, discriminator=content_sha256
        )

    def _pending_source(
        self,
        *,
        source_id: str,
        root: WatchRoot,
        path: Path,
        stat: FileStat,
        content_sha256: str,
        created_at: datetime,
    ) -> SourceDocument:
        return SourceDocument(
            source_id=source_id,
            root_id=root.root_id,
            canonical_uri=canonical_file_uri(path),
            canonical_path=str(path),
            display_name=path.name,
            mime_type=self._filesystem.guess_mime_type(path),
            extension=path.suffix.lower(),
            byte_size=stat.byte_size,
            content_sha256=content_sha256,
            created_at=created_at,
            modified_at=stat.modified_at,
            indexed_at=self._clock.now(),
            status=SourceStatus.PENDING,
        )

    async def _relocate_source(
        self,
        source: SourceDocument,
        root: WatchRoot,
        path: Path,
        stat: FileStat,
    ) -> IndexJob:
        moved = SourceDocument(
            source_id=source.source_id,
            root_id=root.root_id,
            canonical_uri=canonical_file_uri(path),
            canonical_path=str(path),
            display_name=path.name,
            mime_type=self._filesystem.guess_mime_type(path),
            extension=path.suffix.lower(),
            byte_size=stat.byte_size,
            content_sha256=source.content_sha256,
            created_at=source.created_at,
            modified_at=stat.modified_at,
            indexed_at=self._clock.now(),
            status=source.status,
            extraction_version=source.extraction_version,
            chunking_version=source.chunking_version,
            embedding_model=source.embedding_model,
            embedding_dimensions=source.embedding_dimensions,
            schema_version=source.schema_version,
        )
        self._state.upsert_source(moved)
        log_event(_LOGGER, 20, "source_moved", source_id=moved.source_id)
        if moved.extension != source.extension:
            # A different extension means a different extractor and different
            # chunks, so the content must be processed again.
            return self._enqueue(
                IndexJobKind.UPDATE,
                root.root_id,
                moved.source_id,
                discriminator=moved.content_sha256,
            )
        return self._enqueue(
            IndexJobKind.MOVE,
            root.root_id,
            moved.source_id,
            discriminator=moved.canonical_path,
        )

    # -- the pipeline ------------------------------------------------------

    async def _index_source(self, source_id: str | None) -> None:
        if source_id is None:
            raise SchemaMismatchError("This indexing job is missing its source")
        source = self._state.get_source(source_id)
        if source is None:
            return
        root = self._state.get_root(source.root_id)
        if root is None:
            return
        path = Path(source.canonical_path)

        stat = await self._await_stable(path)
        settings = self._state.get_settings()
        decision = self._policy.evaluate(path, stat, root, settings)
        if not decision.accepted or stat is None:
            await self._purge_source(source_id)
            return

        limits = effective_limits(root, settings)
        content_sha256 = self._filesystem.sha256(path, limits.max_file_bytes)

        extractor = self._extractors.for_extension(source.extension)
        blocks = await asyncio.to_thread(extractor.extract, path)
        if not blocks:
            raise EmptyDocumentError("No indexable text was found in this file")

        chunks = await asyncio.to_thread(
            self._chunker.chunk, source_id, content_sha256, blocks
        )
        if not chunks:
            raise EmptyDocumentError("No indexable text was found in this file")

        embedded = await self._embed(chunks)
        indexed = SourceDocument(
            source_id=source.source_id,
            root_id=source.root_id,
            canonical_uri=canonical_file_uri(path),
            canonical_path=str(path),
            display_name=path.name,
            mime_type=source.mime_type,
            extension=source.extension,
            byte_size=stat.byte_size,
            content_sha256=content_sha256,
            created_at=source.created_at,
            modified_at=stat.modified_at,
            indexed_at=self._clock.now(),
            status=SourceStatus.INDEXED,
        )
        await self._search_index.replace_source(indexed, embedded)
        self._state.upsert_source(indexed)
        log_event(
            _LOGGER,
            20,
            "source_indexed",
            source_id=source_id,
            root_id=source.root_id,
            chunk_count=len(embedded),
            extension=source.extension,
        )

    async def _embed(self, chunks: tuple[Chunk, ...]) -> tuple[Chunk, ...]:
        vectors = await self._embedder.embed_documents([chunk.text for chunk in chunks])
        if len(vectors) != len(chunks):
            raise DependencyUnavailableError(
                "The embedding service returned an unexpected number of vectors"
            )
        return tuple(
            chunk.with_embedding(vector)
            for chunk, vector in zip(chunks, vectors, strict=True)
        )

    async def _await_stable(self, path: Path) -> FileStat | None:
        """Wait until two samples agree, so a partial write is never indexed.

        A file being copied or exported grows between samples. Reading it mid-write
        would index truncated text and, worse, record a content hash that looks
        settled.
        """
        deadline = STABILITY_TIMEOUT_SECONDS
        waited = 0.0
        previous = self._filesystem.stat(path)
        while waited < deadline:
            await self._clock.sleep(STABILITY_SAMPLE_SECONDS)
            waited += STABILITY_SAMPLE_SECONDS
            current = self._filesystem.stat(path)
            if current is None:
                return None
            if previous is not None and previous.matches(current):
                return current
            previous = current
        log_event(_LOGGER, 30, "source_never_settled", error_code="unstable_source")
        return previous

    async def _apply_move(self, source_id: str | None) -> None:
        if source_id is None:
            raise SchemaMismatchError("This move job is missing its source")
        source = self._state.get_source(source_id)
        if source is None:
            return
        if source.status is not SourceStatus.INDEXED:
            # Nothing is in the search index yet; the pending add will pick up
            # the new location on its own.
            return
        await self._search_index.update_source_metadata(source)

    async def _purge_source(self, source_id: str | None) -> None:
        if source_id is None:
            raise SchemaMismatchError("This delete job is missing its source")
        await self._search_index.delete_source(source_id)
        self._state.delete_source(source_id)
        log_event(_LOGGER, 20, "source_deleted", source_id=source_id)

    def _mark_source_failed(
        self, source_id: str, error_code: str, public_message: str
    ) -> None:
        """Record a typed, sanitized failure and keep the queue moving."""
        source = self._state.get_source(source_id)
        if source is None:
            return
        self._state.upsert_source(
            SourceDocument(
                source_id=source.source_id,
                root_id=source.root_id,
                canonical_uri=source.canonical_uri,
                canonical_path=source.canonical_path,
                display_name=source.display_name,
                mime_type=source.mime_type,
                extension=source.extension,
                byte_size=source.byte_size,
                content_sha256=source.content_sha256,
                created_at=source.created_at,
                modified_at=source.modified_at,
                indexed_at=source.indexed_at,
                status=SourceStatus.FAILED,
                error_code=error_code,
                error_message=public_message,
            )
        )

    # -- filesystem events -------------------------------------------------

    async def apply_event(self, event: WatchEvent) -> None:
        """Translate one debounced filesystem hint into durable work."""
        path = Path(event.path)
        root = self._root_for(path)
        if event.kind is WatchEventKind.DELETED:
            self._enqueue_delete_for_path(path)
            return
        if event.kind is WatchEventKind.MOVED and event.previous_path:
            previous = Path(event.previous_path)
            if root is None:
                # Moved out of every approved root: its derived state must go.
                self._enqueue_delete_for_path(previous)
                return
            existing = self._state.get_source_by_path(str(previous))
            if existing is not None:
                stat = self._filesystem.stat(path)
                settings = self._state.get_settings()
                decision = self._policy.evaluate(path, stat, root, settings)
                if not decision.accepted or stat is None:
                    self._enqueue(
                        IndexJobKind.DELETE, existing.root_id, existing.source_id
                    )
                    return
                await self._relocate_source(existing, root, path, stat)
                return
        if root is None:
            return
        stat = self._filesystem.stat(path)
        settings = self._state.get_settings()
        decision = self._policy.evaluate(path, stat, root, settings)
        if not decision.accepted or stat is None:
            self._record_exclusion(path, decision.reason)
            return
        await self._register_candidate(root, path, stat, settings)

    def _enqueue_delete_for_path(self, path: Path) -> None:
        existing = self._state.get_source_by_path(str(path))
        if existing is not None:
            self._enqueue(IndexJobKind.DELETE, existing.root_id, existing.source_id)

    def _root_for(self, path: Path) -> WatchRoot | None:
        """Resolve the most specific enabled root containing `path`."""
        candidates = [
            root
            for root in self._state.list_roots()
            if root.enabled
            and not root.paused
            and is_within(path, Path(root.canonical_path))
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda root: len(root.canonical_path))

    def require_root(self, root_id: str) -> WatchRoot:
        root = self._state.get_root(root_id)
        if root is None:
            raise RootNotFoundError("That folder is not registered")
        return root
