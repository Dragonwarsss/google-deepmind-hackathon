"""The status snapshot: independent degradation and accurate counts."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from local_knowledge.application import status as status_module
from local_knowledge.application.status import StatusService
from local_knowledge.domain.errors import DependencyUnavailableError
from local_knowledge.domain.models import HealthState, SearchIndexMetrics
from tests.conftest import Harness


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class TestHealthAggregation:
    async def test_everything_healthy_reports_a_healthy_service(
        self, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        harness.watcher.start(harness.state.list_roots(), lambda event: None)
        status = await harness.services.status.snapshot()
        assert status.sqlite is HealthState.HEALTHY
        assert status.elasticsearch is HealthState.HEALTHY
        assert status.ollama is HealthState.HEALTHY
        assert status.watcher is HealthState.HEALTHY
        assert status.service is HealthState.HEALTHY

    async def test_a_missing_embedding_model_degrades_but_does_not_disable(
        self, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        harness.watcher.start(harness.state.list_roots(), lambda event: None)
        harness.embedder._health = HealthState.DEGRADED
        status = await harness.services.status.snapshot()
        assert status.ollama is HealthState.DEGRADED
        assert status.service is HealthState.DEGRADED

    async def test_an_unavailable_search_plane_makes_the_service_unavailable(
        self, harness: Harness
    ) -> None:
        harness.index.health_state = HealthState.UNAVAILABLE
        status = await harness.services.status.snapshot()
        assert status.elasticsearch is HealthState.UNAVAILABLE
        assert status.service is HealthState.UNAVAILABLE

    async def test_a_stopped_watcher_degrades_the_service(
        self, harness: Harness
    ) -> None:
        status = await harness.services.status.snapshot()
        # The watcher was never started in this harness.
        assert status.watcher is HealthState.UNAVAILABLE
        assert status.service is HealthState.DEGRADED

    async def test_status_remains_answerable_when_a_probe_raises(
        self, harness: Harness
    ) -> None:
        async def failing_health() -> HealthState:
            raise DependencyUnavailableError("Ollama is not running")

        harness.embedder.health = failing_health  # type: ignore[method-assign]
        status = await harness.services.status.snapshot()
        assert status.ollama is HealthState.UNAVAILABLE

    async def test_a_hanging_probe_times_out_rather_than_blocking_status(
        self, harness: Harness, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def hanging_health() -> HealthState:
            await asyncio.sleep(3600)
            raise AssertionError("unreachable")

        harness.index.health = hanging_health  # type: ignore[method-assign]
        # The real timeout is five seconds; shorten it to keep the test fast.
        monkeypatch.setattr(status_module, "PROBE_TIMEOUT_SECONDS", 0.01)
        status = await harness.services.status.snapshot()
        assert status.elasticsearch is HealthState.UNAVAILABLE

    async def test_unavailable_metrics_do_not_break_the_snapshot(
        self, harness: Harness
    ) -> None:
        async def failing_metrics() -> SearchIndexMetrics:
            raise DependencyUnavailableError("The search service is unavailable")

        harness.index.metrics = failing_metrics  # type: ignore[method-assign]
        status = await harness.services.status.snapshot()
        assert status.chunk_count == 0
        assert status.index_size_bytes == 0


class TestCounts:
    async def test_source_and_chunk_counts_reflect_the_index(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "a.md", "First document content.")
        write(harness.workspace / "b.md", "Second document content.")
        harness.approve(harness.workspace)
        await harness.drain()

        status = await harness.services.status.snapshot()
        assert status.source_count == 2
        assert status.chunk_count == len(harness.index.documents)
        assert status.index_size_bytes > 0

    async def test_failed_sources_are_not_counted_as_indexed(
        self, harness: Harness
    ) -> None:
        (harness.workspace / "broken.pdf").write_bytes(b"not a pdf")
        write(harness.workspace / "good.md", "Fine content.")
        harness.approve(harness.workspace)
        await harness.drain()

        status = await harness.services.status.snapshot()
        assert status.source_count == 1
        assert dict(status.failure_counts) == {"unsupported_source": 1}

    async def test_queued_work_is_visible(self, harness: Harness) -> None:
        write(harness.workspace / "a.md", "Content here.")
        harness.approve(harness.workspace)
        status = await harness.services.status.snapshot()
        assert status.queued_jobs >= 1
        assert status.active_jobs == 0

    async def test_the_last_scan_timestamp_is_reported(self, harness: Harness) -> None:
        harness.approve(harness.workspace)
        assert (await harness.services.status.snapshot()).last_scan_at is None
        await harness.drain()
        assert (await harness.services.status.snapshot()).last_scan_at is not None

    async def test_the_pause_flag_is_reported(self, harness: Harness) -> None:
        assert (await harness.services.status.snapshot()).indexing_paused is False
        harness.services.sources.pause_indexing()
        assert (await harness.services.status.snapshot()).indexing_paused is True


class TestVersions:
    async def test_current_versions_are_reported(self, harness: Harness) -> None:
        status = await harness.services.status.snapshot()
        assert status.schema_version == 1
        assert status.chunking_version == "paragraph-v1"
        assert status.embedding_model == "embeddinggemma"


class TestNoSecrets:
    async def test_the_snapshot_carries_no_secret_or_path(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "a.md", "Content here.")
        harness.approve(harness.workspace)
        await harness.drain()

        service = StatusService(
            state=harness.state,
            search_index=harness.index,
            embedder=harness.embedder,
            watcher=harness.watcher,
        )
        rendered = repr(await service.snapshot())
        assert "test-token" not in rendered
        assert "test-password" not in rendered
        assert str(harness.workspace) not in rendered
