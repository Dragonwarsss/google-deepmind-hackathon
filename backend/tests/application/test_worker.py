"""The background worker: debouncing, thread hand-off, and reconciliation."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from local_knowledge.application.indexing.worker import IndexingWorker
from local_knowledge.domain.models import HealthState, WatchEvent, WatchEventKind
from tests.conftest import Harness


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def build_worker(harness: Harness, *, debounce: float = 0.02) -> IndexingWorker:
    # The worker's poll loops need a clock whose sleeps consume a little real time,
    # otherwise the loop spins as fast as the scheduler allows for the duration of
    # the test.
    from tests.doubles import FakeClock

    return IndexingWorker(
        indexing=harness.services.indexing,
        state=harness.state,
        watcher=harness.watcher,
        clock=FakeClock(real_sleep_seconds=0.005),
        reconcile_interval_seconds=900.0,
        debounce_seconds=debounce,
    )


class TestLifecycle:
    async def test_starting_the_worker_starts_the_watcher(
        self, harness: Harness
    ) -> None:
        harness.services.sources.approve_root(harness.workspace)
        worker = build_worker(harness)
        await worker.start()
        try:
            assert harness.watcher.started is True
            assert harness.watcher.watched == (str(harness.workspace.resolve()),)
        finally:
            await worker.stop()
        assert harness.watcher.started is False

    async def test_starting_records_the_embedding_fingerprint(
        self, harness: Harness
    ) -> None:
        from local_knowledge.application.indexing.service import (
            EMBEDDING_FINGERPRINT_KEY,
        )

        worker = build_worker(harness)
        await worker.start()
        try:
            assert harness.state.get_runtime_value(EMBEDDING_FINGERPRINT_KEY)
        finally:
            await worker.stop()

    async def test_starting_recovers_interrupted_jobs(self, harness: Harness) -> None:
        write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        harness.state.claim_due_jobs(harness.clock.now(), 10)
        assert harness.state.active_and_queued_jobs()[0] >= 1

        worker = build_worker(harness)
        await worker.start()
        try:
            # The requeued scan job is drained by the running job loop.
            await asyncio.sleep(0.05)
        finally:
            await worker.stop()
        assert harness.state.active_and_queued_jobs()[0] == 0

    async def test_stopping_twice_is_safe(self, harness: Harness) -> None:
        worker = build_worker(harness)
        await worker.start()
        await worker.stop()
        await worker.stop()

    async def test_root_health_is_recorded_from_the_watcher(
        self, harness: Harness
    ) -> None:
        root = harness.services.sources.approve_root(harness.workspace)
        harness.watcher.health_state = HealthState.DEGRADED
        worker = build_worker(harness)
        await worker.start()
        try:
            stored = harness.state.get_root(root.root_id)
            assert stored is not None
            assert stored.watcher_health is HealthState.DEGRADED
            assert stored.error_code == "watcher_degraded"
        finally:
            await worker.stop()


class TestDebouncing:
    async def test_a_burst_of_events_produces_one_indexing_job(
        self, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        worker = build_worker(harness, debounce=0.05)
        await worker.start()
        try:
            await harness.drain()
            path = write(harness.workspace / "burst.md", "Content written in stages.")

            # An editor saving in five stages, faster than the debounce window.
            for _ in range(5):
                worker.submit_from_thread(
                    WatchEvent(kind=WatchEventKind.MODIFIED, path=str(path))
                )
            # Only the last event should survive the debounce window.
            await asyncio.sleep(0.15)
            await harness.drain()
        finally:
            await worker.stop()

        assert len(harness.state.list_sources()) == 1

    async def test_an_event_is_applied_after_the_debounce_window(
        self, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        worker = build_worker(harness, debounce=0.02)
        await worker.start()
        try:
            await harness.drain()
            path = write(harness.workspace / "new.md", "Fresh content here.")
            worker.submit_from_thread(
                WatchEvent(kind=WatchEventKind.CREATED, path=str(path))
            )
            assert harness.state.list_sources() == ()

            await asyncio.sleep(0.1)
            await harness.drain()
        finally:
            await worker.stop()

        assert [s.display_name for s in harness.state.list_sources()] == ["new.md"]

    async def test_events_for_different_paths_are_debounced_independently(
        self, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        worker = build_worker(harness, debounce=0.02)
        await worker.start()
        try:
            await harness.drain()
            first = write(harness.workspace / "one.md", "First content.")
            second = write(harness.workspace / "two.md", "Second content.")
            worker.submit_from_thread(
                WatchEvent(kind=WatchEventKind.CREATED, path=str(first))
            )
            worker.submit_from_thread(
                WatchEvent(kind=WatchEventKind.CREATED, path=str(second))
            )
            await asyncio.sleep(0.1)
            await harness.drain()
        finally:
            await worker.stop()

        names = {source.display_name for source in harness.state.list_sources()}
        assert names == {"one.md", "two.md"}

    async def test_submitting_before_start_is_ignored_rather_than_crashing(
        self, harness: Harness
    ) -> None:
        worker = build_worker(harness)
        worker.submit_from_thread(
            WatchEvent(kind=WatchEventKind.CREATED, path="/tmp/whatever.md")
        )
        assert harness.state.list_sources() == ()

    async def test_a_rejected_event_does_not_kill_the_event_loop(
        self, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        worker = build_worker(harness, debounce=0.01)
        await worker.start()
        try:
            # A path outside every approved root is dropped, and the loop survives.
            worker.submit_from_thread(
                WatchEvent(kind=WatchEventKind.CREATED, path="/nowhere/at/all.md")
            )
            await asyncio.sleep(0.05)

            path = write(harness.workspace / "good.md", "Valid content.")
            worker.submit_from_thread(
                WatchEvent(kind=WatchEventKind.CREATED, path=str(path))
            )
            await asyncio.sleep(0.05)
            await harness.drain()
        finally:
            await worker.stop()

        assert [s.display_name for s in harness.state.list_sources()] == ["good.md"]


class TestWatchRefresh:
    async def test_refreshing_picks_up_a_newly_approved_root(
        self, harness: Harness
    ) -> None:
        worker = build_worker(harness)
        await worker.start()
        try:
            assert not harness.watcher.watched
            harness.services.sources.approve_root(harness.workspace)
            worker.refresh_watches()
            assert harness.watcher.watched == (str(harness.workspace.resolve()),)
        finally:
            await worker.stop()

    async def test_a_paused_root_is_not_watched(self, harness: Harness) -> None:
        root = harness.services.sources.approve_root(harness.workspace)
        worker = build_worker(harness)
        await worker.start()
        try:
            harness.services.sources.set_root_paused(root.root_id, True)
            worker.refresh_watches()
            assert harness.watcher.watched == ()
        finally:
            await worker.stop()


class TestPauseInteraction:
    async def test_a_paused_index_does_not_drain_jobs(self, harness: Harness) -> None:
        write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        harness.services.sources.pause_indexing()

        worker = build_worker(harness)
        await worker.start()
        try:
            await asyncio.sleep(0.05)
        finally:
            await worker.stop()

        assert harness.index.documents == {}


@pytest.mark.parametrize("kind", list(WatchEventKind))
async def test_every_event_kind_is_accepted_by_the_intake(
    harness: Harness, kind: WatchEventKind
) -> None:
    harness.approve(harness.workspace)
    worker = build_worker(harness, debounce=0.01)
    await worker.start()
    try:
        path = write(harness.workspace / "notes.md", "Body content.")
        previous = (
            str(harness.workspace / "old.md") if kind is WatchEventKind.MOVED else None
        )
        worker.submit_from_thread(
            WatchEvent(kind=kind, path=str(path), previous_path=previous)
        )
        await asyncio.sleep(0.05)
        await harness.drain()
    finally:
        await worker.stop()
