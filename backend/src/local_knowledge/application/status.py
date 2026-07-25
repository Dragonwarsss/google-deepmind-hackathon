"""The health and progress snapshot behind `GET /v1/status` and the menu bar.

Health probes are gathered concurrently and each one degrades independently: a
stopped Ollama should not make the status endpoint itself unavailable, because
that is exactly the moment the user needs to see what is wrong.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any, Final

from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.domain.errors import DependencyUnavailableError
from local_knowledge.domain.models import (
    HealthState,
    IndexStatus,
    SearchIndexMetrics,
)
from local_knowledge.domain.ports import (
    Embedder,
    SearchIndex,
    StateRepository,
    Watcher,
)

_LOGGER = get_logger("status.service")

PROBE_TIMEOUT_SECONDS: Final = 5.0


def _worst(*states: HealthState) -> HealthState:
    if HealthState.UNAVAILABLE in states:
        return HealthState.UNAVAILABLE
    if HealthState.DEGRADED in states:
        return HealthState.DEGRADED
    return HealthState.HEALTHY


class StatusService:
    def __init__(
        self,
        *,
        state: StateRepository,
        search_index: SearchIndex,
        embedder: Embedder,
        watcher: Watcher,
    ) -> None:
        self._state = state
        self._search_index = search_index
        self._embedder = embedder
        self._watcher = watcher

    async def snapshot(self) -> IndexStatus:
        sqlite_health = self._state.health()
        search_health, embedder_health, metrics = await asyncio.gather(
            self._probe(self._search_index.health()),
            self._probe(self._embedder.health()),
            self._metrics(),
        )
        watcher_health = self._watcher.health()
        settings = self._state.get_settings()
        active, queued = self._state.active_and_queued_jobs()

        # The service is only as healthy as the planes it cannot work without.
        service = _worst(sqlite_health, search_health)
        if _worst(embedder_health, watcher_health) is not HealthState.HEALTHY:
            service = _worst(service, HealthState.DEGRADED)

        return IndexStatus(
            service=service,
            sqlite=sqlite_health,
            elasticsearch=search_health,
            ollama=embedder_health,
            watcher=watcher_health,
            source_count=self._state.count_sources(),
            chunk_count=metrics.chunk_count,
            index_size_bytes=metrics.disk_usage_bytes,
            active_jobs=active,
            queued_jobs=queued,
            failure_counts=self._state.failure_counts(),
            last_scan_at=self._state.last_scan_at(),
            indexing_paused=settings.indexing_paused,
        )

    @staticmethod
    async def _probe(probe: Coroutine[Any, Any, HealthState]) -> HealthState:
        try:
            async with asyncio.timeout(PROBE_TIMEOUT_SECONDS):
                return await probe
        except TimeoutError:
            log_event(_LOGGER, 30, "health_probe_timeout", error_code="probe_timeout")
            return HealthState.UNAVAILABLE
        except DependencyUnavailableError as error:
            log_event(_LOGGER, 30, "health_probe_failed", error_code=error.code)
            return HealthState.UNAVAILABLE

    async def _metrics(self) -> SearchIndexMetrics:
        try:
            async with asyncio.timeout(PROBE_TIMEOUT_SECONDS):
                return await self._search_index.metrics()
        except (TimeoutError, DependencyUnavailableError):
            return SearchIndexMetrics(chunk_count=0, disk_usage_bytes=0)
