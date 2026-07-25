"""The composition root: the one place concrete adapters are chosen.

This module lives in `interfaces/` rather than `application/` on purpose. It is
the only component that legitimately depends outward on every adapter, and putting
it here keeps the inward dependency rule literal: nothing under `application/` or
`domain/` names a framework, a driver, or an operating-system API.

Every service receives its collaborators through its constructor, so tests build
the same object graph with in-memory doubles and no module-level singleton or
hidden global client exists to leak between them.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from local_knowledge.adapters.clock import SystemClock
from local_knowledge.adapters.embeddings.ollama import OllamaEmbedder
from local_knowledge.adapters.extractors.registry import DefaultExtractorRegistry
from local_knowledge.adapters.filesystem.local import LocalFileSystemGateway
from local_knowledge.adapters.macos.opener import MacOsFileOpener
from local_knowledge.adapters.search.elasticsearch import (
    ElasticsearchSearchIndex,
    build_client,
)
from local_knowledge.adapters.secrets.keychain import KeychainSecretProvider
from local_knowledge.adapters.state.sqlite import SqliteStateRepository
from local_knowledge.adapters.tokenizer.gemma import LazyTokenCounter
from local_knowledge.adapters.watcher.fsevents import FsEventsWatcher
from local_knowledge.application.chunking import SemanticChunker
from local_knowledge.application.config import RuntimeConfig
from local_knowledge.application.indexing.policy import IngestionPolicy
from local_knowledge.application.indexing.service import IndexingService
from local_knowledge.application.indexing.worker import IndexingWorker
from local_knowledge.application.logging import configure_logging, get_logger, log_event
from local_knowledge.application.search.service import SearchService
from local_knowledge.application.services import ApplicationServices
from local_knowledge.application.sources.service import SourceRegistrationService
from local_knowledge.application.status import StatusService
from local_knowledge.domain.ports import SecretProvider

_LOGGER = get_logger("container")


def build_services(
    config: RuntimeConfig,
    *,
    secrets: SecretProvider | None = None,
) -> ApplicationServices:
    """Wire the production object graph. Performs no I/O beyond opening SQLite."""
    secret_provider = secrets or KeychainSecretProvider()
    clock = SystemClock()

    state = SqliteStateRepository(config.database_path)
    state.initialize()

    search_client = build_client(
        config.elasticsearch_url,
        config.elasticsearch_username,
        secret_provider.elasticsearch_password(),
        config.elasticsearch_ca_certs,
    )
    search_index = ElasticsearchSearchIndex(search_client, config.naming)
    embedder = OllamaEmbedder(config.ollama_url, batch_size=config.embedding_batch_size)
    extractors = DefaultExtractorRegistry.with_defaults(config.limits)
    chunker = SemanticChunker(LazyTokenCounter(config.tokenizer_dir))
    filesystem = LocalFileSystemGateway()
    watcher = FsEventsWatcher()
    policy = IngestionPolicy(extractors.supported_extensions)

    indexing = IndexingService(
        state=state,
        search_index=search_index,
        embedder=embedder,
        chunker=chunker,
        extractors=extractors,
        filesystem=filesystem,
        policy=policy,
        clock=clock,
        config=config,
    )
    return ApplicationServices(
        config=config,
        state=state,
        search_index=search_index,
        secrets=secret_provider,
        sources=SourceRegistrationService(
            state=state, search_index=search_index, watcher=watcher, clock=clock
        ),
        indexing=indexing,
        search=SearchService(
            state=state,
            search_index=search_index,
            embedder=embedder,
            opener=MacOsFileOpener(),
        ),
        status=StatusService(
            state=state,
            search_index=search_index,
            embedder=embedder,
            watcher=watcher,
        ),
        worker=IndexingWorker(
            indexing=indexing,
            state=state,
            watcher=watcher,
            clock=clock,
            reconcile_interval_seconds=config.reconcile_interval_seconds,
        ),
    )


@asynccontextmanager
async def running_services(
    config: RuntimeConfig,
    *,
    secrets: SecretProvider | None = None,
    start_worker: bool = True,
) -> AsyncIterator[ApplicationServices]:
    """Own the full lifecycle: prepare the index, run the worker, shut down cleanly."""
    configure_logging(config.log_dir)
    services = build_services(config, secrets=secrets)
    try:
        await services.search_index.initialize()
        if start_worker:
            await services.worker.start()
        log_event(_LOGGER, 20, "services_started")
        yield services
    finally:
        if start_worker:
            await services.worker.stop()
        await services.search_index.close()
        services.state.close()
        log_event(_LOGGER, 20, "services_stopped")
