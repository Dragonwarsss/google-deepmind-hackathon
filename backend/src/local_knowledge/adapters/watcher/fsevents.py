"""Filesystem monitoring for approved roots.

Watchdog selects the FSEvents backend on macOS. This adapter only translates
library events into domain events; debouncing, stability sampling, and change
detection are ingestion policy and live in the application layer, which keeps
them testable without a real filesystem watcher.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from watchdog.events import (
    FileSystemEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer

from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.domain.models import (
    HealthState,
    WatchEvent,
    WatchEventKind,
    WatchRoot,
)

_LOGGER = get_logger("watcher.fsevents")

_EVENT_KINDS = {
    "created": WatchEventKind.CREATED,
    "modified": WatchEventKind.MODIFIED,
    "deleted": WatchEventKind.DELETED,
    "moved": WatchEventKind.MOVED,
}


class _RootEventHandler(FileSystemEventHandler):
    def __init__(self, callback: Callable[[WatchEvent], None]) -> None:
        self._callback = callback

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        kind = _EVENT_KINDS.get(event.event_type)
        if kind is None:
            return
        if kind is WatchEventKind.MOVED:
            destination = str(getattr(event, "dest_path", "") or "")
            if not destination:
                return
            self._callback(
                WatchEvent(
                    kind=kind, path=destination, previous_path=str(event.src_path)
                )
            )
            return
        self._callback(WatchEvent(kind=kind, path=str(event.src_path)))


class FsEventsWatcher:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._observer: Any = None
        self._watches: dict[str, Any] = {}
        self._callback: Callable[[WatchEvent], None] | None = None
        self._failed = False

    def start(
        self,
        roots: Sequence[WatchRoot],
        callback: Callable[[WatchEvent], None],
    ) -> None:
        with self._lock:
            if self._observer is not None:
                self.refresh(roots)
                return
            self._callback = callback
            observer = Observer()
            observer.daemon = True
            self._observer = observer
            self._failed = False
            self._apply(roots)
            observer.start()
            log_event(_LOGGER, 20, "watcher_started", source_count=len(self._watches))

    def refresh(self, roots: Sequence[WatchRoot]) -> None:
        with self._lock:
            if self._observer is None:
                return
            self._apply(roots)

    def _apply(self, roots: Sequence[WatchRoot]) -> None:
        """Reconcile scheduled watches with the currently enabled roots."""
        observer = self._observer
        callback = self._callback
        if observer is None or callback is None:
            return
        wanted = {
            root.canonical_path: root
            for root in roots
            if root.enabled and not root.paused
        }
        for path in tuple(self._watches):
            if path not in wanted:
                observer.unschedule(self._watches.pop(path))
        handler = _RootEventHandler(callback)
        for path, root in wanted.items():
            if path in self._watches:
                continue
            if not Path(path).is_dir():
                self._failed = True
                log_event(
                    _LOGGER,
                    30,
                    "watcher_root_unavailable",
                    root_id=root.root_id,
                    error_code="root_unavailable",
                )
                continue
            try:
                # Watchdog 6's FSEvents observer exposes no symlink option, so
                # containment is not enforced here. It does not need to be: the
                # ingestion policy re-canonicalizes and rejects symlinks and
                # out-of-root paths for every event before anything is read.
                self._watches[path] = observer.schedule(handler, path, recursive=True)
            except OSError:
                self._failed = True
                log_event(
                    _LOGGER,
                    40,
                    "watcher_schedule_failed",
                    root_id=root.root_id,
                    error_code="watcher_unavailable",
                )

    def stop(self) -> None:
        with self._lock:
            observer = self._observer
            self._observer = None
            self._watches.clear()
            self._callback = None
        if observer is not None:
            observer.stop()
            observer.join(timeout=5.0)
            log_event(_LOGGER, 20, "watcher_stopped")

    def health(self) -> HealthState:
        with self._lock:
            observer = self._observer
            failed = self._failed
        if observer is None:
            return HealthState.UNAVAILABLE
        if not observer.is_alive():
            return HealthState.UNAVAILABLE
        return HealthState.DEGRADED if failed else HealthState.HEALTHY
