"""Shared fixtures: a fully wired application graph backed by in-memory ports."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from local_knowledge.adapters.filesystem.local import LocalFileSystemGateway
from local_knowledge.adapters.state.sqlite import SqliteStateRepository
from local_knowledge.application.chunking import SemanticChunker
from local_knowledge.application.config import RuntimeConfig
from local_knowledge.application.indexing.policy import IngestionPolicy
from local_knowledge.application.indexing.service import IndexingService
from local_knowledge.application.indexing.worker import IndexingWorker
from local_knowledge.application.search.service import SearchService
from local_knowledge.application.services import ApplicationServices
from local_knowledge.application.sources.service import SourceRegistrationService
from local_knowledge.application.status import StatusService
from local_knowledge.domain.models import ExtractionLimits, WatchRoot
from tests.doubles import (
    FakeClock,
    HashingEmbedder,
    InMemorySearchIndex,
    RecordingOpener,
    RecordingWatcher,
    StubSecretProvider,
    TrackingFileSystem,
    WhitespaceTokenCounter,
)


@dataclass(slots=True)
class Harness:
    """A wired application graph plus the doubles the test can inspect."""

    services: ApplicationServices
    state: SqliteStateRepository
    index: InMemorySearchIndex
    embedder: HashingEmbedder
    watcher: RecordingWatcher
    opener: RecordingOpener
    clock: FakeClock
    filesystem: TrackingFileSystem
    config: RuntimeConfig
    workspace: Path

    async def drain(self, rounds: int = 12) -> int:
        """Run the job queue until it is empty, so assertions see settled state."""
        processed = 0
        for _ in range(rounds):
            handled = await self.services.indexing.process_due_jobs(limit=32)
            if handled == 0:
                break
            processed += handled
        return processed

    def approve(self, path: Path) -> WatchRoot:
        root = self.services.sources.approve_root(path)
        self.services.indexing.enqueue_root_scan(root.root_id)
        return root


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    directory = tmp_path / "workspace"
    directory.mkdir()
    return directory


@pytest.fixture
def harness(tmp_path: Path, workspace: Path) -> Iterator[Harness]:
    config = RuntimeConfig(
        state_dir=tmp_path / "state",
        log_dir=tmp_path / "logs",
        index_concurrency=2,
        limits=ExtractionLimits(max_file_bytes=2 * 1024 * 1024),
    )
    state = SqliteStateRepository(config.database_path)
    state.initialize()

    index = InMemorySearchIndex()
    embedder = HashingEmbedder()
    watcher = RecordingWatcher()
    opener = RecordingOpener()
    clock = FakeClock()
    filesystem = TrackingFileSystem(LocalFileSystemGateway())

    from local_knowledge.adapters.extractors.registry import DefaultExtractorRegistry

    extractors = DefaultExtractorRegistry.with_defaults(config.limits)
    chunker = SemanticChunker(WhitespaceTokenCounter())
    policy = IngestionPolicy(extractors.supported_extensions)

    indexing = IndexingService(
        state=state,
        search_index=index,
        embedder=embedder,
        chunker=chunker,
        extractors=extractors,
        filesystem=filesystem,
        policy=policy,
        clock=clock,
        config=config,
    )
    services = ApplicationServices(
        config=config,
        state=state,
        search_index=index,
        secrets=StubSecretProvider(),
        sources=SourceRegistrationService(
            state=state, search_index=index, watcher=watcher, clock=clock
        ),
        indexing=indexing,
        search=SearchService(
            state=state, search_index=index, embedder=embedder, opener=opener
        ),
        status=StatusService(
            state=state, search_index=index, embedder=embedder, watcher=watcher
        ),
        worker=IndexingWorker(
            indexing=indexing,
            state=state,
            watcher=watcher,
            clock=clock,
            reconcile_interval_seconds=900.0,
            debounce_seconds=0.0,
        ),
    )
    try:
        yield Harness(
            services=services,
            state=state,
            index=index,
            embedder=embedder,
            watcher=watcher,
            opener=opener,
            clock=clock,
            filesystem=filesystem,
            config=config,
            workspace=workspace,
        )
    finally:
        state.close()
