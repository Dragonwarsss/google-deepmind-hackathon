"""The filesystem watcher adapter.

Event translation and watch bookkeeping are pure logic and are tested directly.
One end-to-end test drives a real observer and is marked `integration`, because
FSEvents delivery timing depends on the operating system.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from watchdog.events import (
    DirCreatedEvent,
    DirModifiedEvent,
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
)

from local_knowledge.adapters.watcher.fsevents import FsEventsWatcher, _RootEventHandler
from local_knowledge.domain.models import (
    HealthState,
    WatchEvent,
    WatchEventKind,
    WatchRoot,
    utc_now,
)


def make_root(path: Path, *, enabled: bool = True, paused: bool = False) -> WatchRoot:
    return WatchRoot(
        root_id=f"root-{path.name}",
        canonical_path=str(path),
        display_path=f"~/{path.name}",
        approved_at=utc_now(),
        enabled=enabled,
        paused=paused,
    )


class TestEventTranslation:
    def _collect(self, event: object) -> list[WatchEvent]:
        received: list[WatchEvent] = []
        handler = _RootEventHandler(received.append)
        handler.on_any_event(event)  # type: ignore[arg-type]
        return received

    def test_a_created_file_becomes_a_created_event(self) -> None:
        received = self._collect(FileCreatedEvent("/tmp/approved/notes.md"))
        assert received == [
            WatchEvent(kind=WatchEventKind.CREATED, path="/tmp/approved/notes.md")
        ]

    def test_a_modified_file_becomes_a_modified_event(self) -> None:
        received = self._collect(FileModifiedEvent("/tmp/approved/notes.md"))
        assert received[0].kind is WatchEventKind.MODIFIED

    def test_a_deleted_file_becomes_a_deleted_event(self) -> None:
        received = self._collect(FileDeletedEvent("/tmp/approved/notes.md"))
        assert received[0].kind is WatchEventKind.DELETED

    def test_a_moved_file_carries_both_paths(self) -> None:
        received = self._collect(
            FileMovedEvent("/tmp/approved/before.md", "/tmp/approved/after.md")
        )
        assert received == [
            WatchEvent(
                kind=WatchEventKind.MOVED,
                path="/tmp/approved/after.md",
                previous_path="/tmp/approved/before.md",
            )
        ]

    @pytest.mark.parametrize(
        "event",
        [
            DirCreatedEvent("/tmp/approved/subdir"),
            DirModifiedEvent("/tmp/approved/subdir"),
        ],
    )
    def test_directory_events_are_ignored(self, event: object) -> None:
        # Only files are indexed, so a directory event carries no work.
        assert self._collect(event) == []

    def test_a_move_without_a_destination_is_ignored(self) -> None:
        event = FileMovedEvent("/tmp/approved/before.md", "")
        assert self._collect(event) == []


class TestWatchBookkeeping:
    def test_health_is_unavailable_before_start(self) -> None:
        assert FsEventsWatcher().health() is HealthState.UNAVAILABLE

    def test_starting_schedules_every_enabled_root(self, tmp_path: Path) -> None:
        first = tmp_path / "one"
        second = tmp_path / "two"
        first.mkdir()
        second.mkdir()
        watcher = FsEventsWatcher()
        watcher.start([make_root(first), make_root(second)], lambda event: None)
        try:
            assert watcher.health() is HealthState.HEALTHY
        finally:
            watcher.stop()
        assert watcher.health() is HealthState.UNAVAILABLE

    def test_a_disabled_or_paused_root_is_not_scheduled(self, tmp_path: Path) -> None:
        enabled = tmp_path / "enabled"
        disabled = tmp_path / "disabled"
        paused = tmp_path / "paused"
        for directory in (enabled, disabled, paused):
            directory.mkdir()

        watcher = FsEventsWatcher()
        watcher.start(
            [
                make_root(enabled),
                make_root(disabled, enabled=False),
                make_root(paused, paused=True),
            ],
            lambda event: None,
        )
        try:
            assert watcher._watches.keys() == {str(enabled)}
        finally:
            watcher.stop()

    def test_refreshing_adds_and_removes_watches(self, tmp_path: Path) -> None:
        first = tmp_path / "one"
        second = tmp_path / "two"
        first.mkdir()
        second.mkdir()

        watcher = FsEventsWatcher()
        watcher.start([make_root(first)], lambda event: None)
        try:
            assert watcher._watches.keys() == {str(first)}
            watcher.refresh([make_root(second)])
            assert watcher._watches.keys() == {str(second)}
        finally:
            watcher.stop()

    def test_a_root_that_vanished_degrades_health_without_raising(
        self, tmp_path: Path
    ) -> None:
        missing = tmp_path / "gone"
        watcher = FsEventsWatcher()
        watcher.start([make_root(missing)], lambda event: None)
        try:
            # A removed folder must be visible in status, not fatal.
            assert watcher.health() is HealthState.DEGRADED
        finally:
            watcher.stop()

    def test_refreshing_before_start_is_a_no_op(self, tmp_path: Path) -> None:
        watcher = FsEventsWatcher()
        watcher.refresh([make_root(tmp_path)])
        assert watcher.health() is HealthState.UNAVAILABLE

    def test_stopping_twice_is_safe(self, tmp_path: Path) -> None:
        watcher = FsEventsWatcher()
        watcher.start([make_root(tmp_path)], lambda event: None)
        watcher.stop()
        watcher.stop()

    def test_starting_twice_refreshes_rather_than_duplicating(
        self, tmp_path: Path
    ) -> None:
        first = tmp_path / "one"
        second = tmp_path / "two"
        first.mkdir()
        second.mkdir()
        watcher = FsEventsWatcher()
        watcher.start([make_root(first)], lambda event: None)
        try:
            watcher.start([make_root(first), make_root(second)], lambda event: None)
            assert watcher._watches.keys() == {str(first), str(second)}
        finally:
            watcher.stop()


@pytest.mark.integration
class TestLiveDelivery:
    """Requires real OS filesystem notifications; timing is not deterministic."""

    def test_a_created_file_is_delivered(self, tmp_path: Path) -> None:
        received: list[WatchEvent] = []
        watcher = FsEventsWatcher()
        watcher.start([make_root(tmp_path)], received.append)
        try:
            (tmp_path / "notes.md").write_text("content", encoding="utf-8")
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and not received:
                time.sleep(0.1)
        finally:
            watcher.stop()

        assert received, "the watcher delivered no event within ten seconds"
        assert any(event.path.endswith("notes.md") for event in received)
