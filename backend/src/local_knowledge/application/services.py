"""The bundle of application services every interface is allowed to depend on.

This module names only application types and domain ports, never a concrete
adapter. Choosing adapters is the composition root's job and lives in
`interfaces/container.py`, which is the one place allowed to depend outward.
"""

from __future__ import annotations

from dataclasses import dataclass

from local_knowledge.application.config import RuntimeConfig
from local_knowledge.application.indexing.service import IndexingService
from local_knowledge.application.indexing.worker import IndexingWorker
from local_knowledge.application.search.service import SearchService
from local_knowledge.application.sources.service import SourceRegistrationService
from local_knowledge.application.status import StatusService
from local_knowledge.domain.ports import SearchIndex, SecretProvider, StateRepository


@dataclass(frozen=True, slots=True)
class ApplicationServices:
    config: RuntimeConfig
    state: StateRepository
    search_index: SearchIndex
    secrets: SecretProvider
    sources: SourceRegistrationService
    indexing: IndexingService
    search: SearchService
    status: StatusService
    worker: IndexingWorker
