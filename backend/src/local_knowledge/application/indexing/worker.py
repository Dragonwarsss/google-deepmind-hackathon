"""The background loops that keep the index converging on what is on disk.

Three cooperating tasks:

* the *event* task debounces filesystem hints per canonical path and turns each
  settled path into durable work;
* the *job* task drains the durable queue with bounded concurrency;
* the *reconcile* task rescans every root on an interval, which is what makes a
  missed or coalesced FSEvents notification a delay rather than permanent drift.

Watchdog delivers events on its own thread, so `submit_from_thread` is the single
hand-off point into the event loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Final

from local_knowledge.application.indexing.service import IndexingService
from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.domain.errors import LocalKnowledgeError
from local_knowledge.domain.models import HealthState, WatchEvent, WatchRoot
from local_knowledge.domain.ports import Clock, StateRepository, Watcher

_LOGGER = get_logger("indexing.worker")

DEBOUNCE_SECONDS: Final = 1.0
JOB_POLL_SECONDS: Final = 1.0
IDLE_POLL_SECONDS: Final = 5.0
EVENT_QUEUE_LIMIT: Final = 10_000


class IndexingWorker:
    def __init__(
        self,
        *,
        indexing: IndexingService,
        state: StateRepository,
        watcher: Watcher,
        clock: Clock,
        reconcile_interval_seconds: float,
        debounce_seconds: float = DEBOUNCE_SECONDS,
    ) -> None:
        self._indexing = indexing
        self._state = state
        self._watcher = watcher
        self._clock = clock
        self._reconcile_interval = reconcile_interval_seconds
        self._debounce = debounce_seconds
        self._queue: asyncio.Queue[WatchEvent] = asyncio.Queue(EVENT_QUEUE_LIMIT)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._tasks: list[asyncio.Task[None]] = []
        self._pending: dict[str, asyncio.TimerHandle] = {}
        self._dropped_events = 0

    # -- lifecycle ---------------------------------------------------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._indexing.recover_interrupted_jobs()
        await self._indexing.ensure_embedding_fingerprint()
        roots = self._state.list_roots()
        self._watcher.start(roots, self.submit_from_thread)
        self._sync_watcher_health(roots)
        self._tasks = [
            asyncio.create_task(self._drain_events(), name="lks-events"),
            asyncio.create_task(self._drain_jobs(), name="lks-jobs"),
            asyncio.create_task(self._reconcile_forever(), name="lks-reconcile"),
        ]
        log_event(_LOGGER, 20, "worker_started", source_count=len(roots))

    async def stop(self) -> None:
        for handle in self._pending.values():
            handle.cancel()
        self._pending.clear()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        self._watcher.stop()
        log_event(_LOGGER, 20, "worker_stopped")

    def refresh_watches(self) -> None:
        roots = self._state.list_roots()
        self._watcher.refresh(roots)
        self._sync_watcher_health(roots)

    def _sync_watcher_health(self, roots: Sequence[WatchRoot]) -> None:
        health = self._watcher.health()
        for root in roots:
            if not root.enabled or root.paused:
                continue
            self._state.update_root_health(
                root.root_id,
                health,
                None if health is HealthState.HEALTHY else "watcher_degraded",
            )

    # -- event intake ------------------------------------------------------

    def submit_from_thread(self, event: WatchEvent) -> None:
        """Hand an event from the watcher thread to the event loop.

        Bursts are debounced per canonical path: an editor that writes a file in
        five stages should produce one indexing job, not five.
        """
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self._schedule_debounced, event)

    def _schedule_debounced(self, event: WatchEvent) -> None:
        loop = self._loop
        if loop is None:
            return
        key = event.previous_path or event.path
        existing = self._pending.pop(key, None)
        if existing is not None:
            existing.cancel()
        self._pending[key] = loop.call_later(
            self._debounce, self._release_debounced, key, event
        )

    def _release_debounced(self, key: str, event: WatchEvent) -> None:
        self._pending.pop(key, None)
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            # Losing an event is survivable: the reconciliation pass will find
            # the change. Losing it silently is not.
            self._dropped_events += 1
            log_event(
                _LOGGER,
                30,
                "event_queue_full",
                error_code="event_dropped",
                queued_jobs=self._queue.qsize(),
            )

    async def _drain_events(self) -> None:
        while True:
            event = await self._queue.get()
            try:
                await self._indexing.apply_event(event)
            except LocalKnowledgeError as error:
                log_event(_LOGGER, 30, "event_rejected", error_code=error.code)
            except OSError:
                log_event(_LOGGER, 30, "event_rejected", error_code="filesystem_error")
            finally:
                self._queue.task_done()

    # -- job draining ------------------------------------------------------

    async def _drain_jobs(self) -> None:
        while True:
            try:
                processed = await self._indexing.process_due_jobs()
            except LocalKnowledgeError as error:
                log_event(_LOGGER, 40, "job_loop_error", error_code=error.code)
                processed = 0
            await self._clock.sleep(
                JOB_POLL_SECONDS if processed else IDLE_POLL_SECONDS
            )

    # -- reconciliation ----------------------------------------------------

    async def _reconcile_forever(self) -> None:
        while True:
            await self._clock.sleep(self._reconcile_interval)
            if self._state.get_settings().indexing_paused:
                continue
            self.refresh_watches()
            jobs = self._indexing.enqueue_all_root_scans()
            log_event(_LOGGER, 20, "reconcile_scheduled", queued_jobs=len(jobs))
