"""SQLite control plane: migrations, round-trips, and job-queue semantics."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from local_knowledge.adapters.state.sqlite import MIGRATIONS, SqliteStateRepository
from local_knowledge.domain.models import (
    HealthState,
    IndexJob,
    IndexJobKind,
    IndexJobState,
    Settings,
    SourceDocument,
    SourceStatus,
    WatchRoot,
)

_NOW = datetime(2026, 4, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
def state(tmp_path: Path) -> Iterator[SqliteStateRepository]:
    repository = SqliteStateRepository(tmp_path / "nested" / "control.sqlite3")
    repository.initialize()
    try:
        yield repository
    finally:
        repository.close()


def make_root(root_id: str = "root-1", path: str = "/tmp/approved") -> WatchRoot:
    return WatchRoot(
        root_id=root_id,
        canonical_path=path,
        display_path="~/approved",
        approved_at=_NOW,
    )


def make_source(
    source_id: str = "source-1",
    root_id: str = "root-1",
    path: str = "/tmp/approved/report.pdf",
    *,
    status: SourceStatus = SourceStatus.INDEXED,
    content_sha256: str = "a" * 64,
    byte_size: int = 1024,
    modified_at: datetime = _NOW,
) -> SourceDocument:
    return SourceDocument(
        source_id=source_id,
        root_id=root_id,
        canonical_uri=f"file://{path}",
        canonical_path=path,
        display_name=Path(path).name,
        mime_type="application/pdf",
        extension=Path(path).suffix,
        byte_size=byte_size,
        content_sha256=content_sha256,
        created_at=_NOW,
        modified_at=modified_at,
        indexed_at=_NOW,
        status=status,
    )


def make_job(
    job_id: str = "job-1",
    *,
    kind: IndexJobKind = IndexJobKind.ADD,
    state: IndexJobState = IndexJobState.PENDING,
    root_id: str = "root-1",
    source_id: str | None = "source-1",
    attempt_count: int = 0,
    created_at: datetime = _NOW,
    retry_at: datetime | None = None,
) -> IndexJob:
    return IndexJob(
        job_id=job_id,
        kind=kind,
        state=state,
        root_id=root_id,
        source_id=source_id,
        attempt_count=attempt_count,
        created_at=created_at,
        updated_at=created_at,
        retry_at=retry_at,
    )


class TestMigrations:
    def test_the_database_and_parent_directory_are_created(
        self, tmp_path: Path
    ) -> None:
        database = tmp_path / "deep" / "nested" / "control.sqlite3"
        repository = SqliteStateRepository(database)
        repository.initialize()
        repository.close()
        assert database.is_file()

    def test_wal_mode_is_enabled(self, state: SqliteStateRepository) -> None:
        assert state.health() is HealthState.HEALTHY
        connection = sqlite3.connect(state._database_path)
        try:
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            connection.close()
        assert mode.lower() == "wal"

    def test_every_migration_is_recorded(self, state: SqliteStateRepository) -> None:
        connection = sqlite3.connect(state._database_path)
        try:
            rows = connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
        finally:
            connection.close()
        assert [row[0] for row in rows] == [version for version, _ in MIGRATIONS]

    def test_initializing_twice_is_idempotent(self, tmp_path: Path) -> None:
        database = tmp_path / "control.sqlite3"
        first = SqliteStateRepository(database)
        first.initialize()
        first.add_root(make_root())
        first.close()

        second = SqliteStateRepository(database)
        second.initialize()
        try:
            assert len(second.list_roots()) == 1
        finally:
            second.close()

    def test_using_an_uninitialized_repository_fails_loudly(
        self, tmp_path: Path
    ) -> None:
        repository = SqliteStateRepository(tmp_path / "control.sqlite3")
        with pytest.raises(sqlite3.ProgrammingError, match="not initialized"):
            repository.list_roots()


class TestSettings:
    def test_defaults_are_seeded(self, state: SqliteStateRepository) -> None:
        settings = state.get_settings()
        assert settings.extensions == (".md", ".pdf", ".pptx", ".txt")
        assert settings.indexing_paused is False

    def test_settings_round_trip(self, state: SqliteStateRepository) -> None:
        updated = state.update_settings(
            Settings(
                extensions=(".md",),
                max_file_bytes=555,
                indexing_paused=True,
                shortcut="option+space",
            )
        )
        assert updated == state.get_settings()
        assert updated.extensions == (".md",)
        assert updated.max_file_bytes == 555
        assert updated.indexing_paused is True
        assert updated.shortcut == "option+space"


class TestRuntimeState:
    def test_an_absent_key_returns_none(self, state: SqliteStateRepository) -> None:
        assert state.get_runtime_value("embedding_fingerprint") is None

    def test_values_are_upserted(self, state: SqliteStateRepository) -> None:
        state.set_runtime_value("embedding_fingerprint", "first")
        state.set_runtime_value("embedding_fingerprint", "second")
        assert state.get_runtime_value("embedding_fingerprint") == "second"


class TestRoots:
    def test_a_root_round_trips_with_utc_timestamps(
        self, state: SqliteStateRepository
    ) -> None:
        stored = state.add_root(make_root())
        loaded = state.get_root(stored.root_id)
        assert loaded == stored
        assert loaded is not None
        assert loaded.approved_at.tzinfo is UTC

    def test_lookup_by_path(self, state: SqliteStateRepository) -> None:
        state.add_root(make_root(path="/tmp/docs"))
        assert state.get_root_by_path("/tmp/docs") is not None
        assert state.get_root_by_path("/tmp/other") is None

    def test_duplicate_paths_are_rejected_by_the_schema(
        self, state: SqliteStateRepository
    ) -> None:
        state.add_root(make_root("root-1", "/tmp/docs"))
        with pytest.raises(sqlite3.IntegrityError):
            state.add_root(make_root("root-2", "/tmp/docs"))

    def test_overrides_round_trip(self, state: SqliteStateRepository) -> None:
        root = WatchRoot(
            root_id="root-1",
            canonical_path="/tmp/docs",
            display_path="~/docs",
            approved_at=_NOW,
            extensions=(".md", ".txt"),
            max_file_bytes=4096,
        )
        state.add_root(root)
        loaded = state.get_root("root-1")
        assert loaded is not None
        assert loaded.extensions == (".md", ".txt")
        assert loaded.max_file_bytes == 4096

    def test_health_updates_are_persisted(self, state: SqliteStateRepository) -> None:
        state.add_root(make_root())
        state.update_root_health("root-1", HealthState.DEGRADED, "watcher_degraded")
        loaded = state.get_root("root-1")
        assert loaded is not None
        assert loaded.watcher_health is HealthState.DEGRADED
        assert loaded.error_code == "watcher_degraded"

    def test_scan_timestamps_are_recorded(self, state: SqliteStateRepository) -> None:
        state.add_root(make_root())
        assert state.last_scan_at() is None
        state.update_root_scan("root-1")
        recorded = state.last_scan_at()
        assert recorded is not None
        assert recorded.tzinfo is UTC

    def test_removing_a_root_cascades_to_its_sources_and_jobs(
        self, state: SqliteStateRepository
    ) -> None:
        state.add_root(make_root())
        state.upsert_source(make_source())
        state.upsert_job(make_job())

        state.remove_root("root-1")
        assert state.get_root("root-1") is None
        assert state.list_sources() == ()
        assert state.active_and_queued_jobs() == (0, 0)


class TestSources:
    @pytest.fixture(autouse=True)
    def _root(self, state: SqliteStateRepository) -> None:
        state.add_root(make_root())

    def test_a_source_round_trips_completely(
        self, state: SqliteStateRepository
    ) -> None:
        source = make_source()
        state.upsert_source(source)
        assert state.get_source("source-1") == source

    def test_upsert_replaces_rather_than_duplicating(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_source(make_source())
        state.upsert_source(make_source(content_sha256="b" * 64, byte_size=2048))
        sources = state.list_sources()
        assert len(sources) == 1
        assert sources[0].content_sha256 == "b" * 64
        assert sources[0].byte_size == 2048

    def test_lookup_by_path(self, state: SqliteStateRepository) -> None:
        state.upsert_source(make_source())
        assert state.get_source_by_path("/tmp/approved/report.pdf") is not None
        assert state.get_source_by_path("/tmp/approved/other.pdf") is None

    def test_only_indexed_sources_are_counted(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_source(make_source("s1", path="/tmp/approved/a.pdf"))
        state.upsert_source(
            make_source("s2", path="/tmp/approved/b.pdf", status=SourceStatus.PENDING)
        )
        state.upsert_source(
            make_source("s3", path="/tmp/approved/c.pdf", status=SourceStatus.FAILED)
        )
        assert state.count_sources() == 1

    def test_failure_counts_group_by_error_code(
        self, state: SqliteStateRepository
    ) -> None:
        codes = ["unsupported_source", "unsupported_source", None]
        for index, code in enumerate(codes):
            source = make_source(
                f"s{index}",
                path=f"/tmp/approved/{index}.pdf",
                status=SourceStatus.FAILED,
            )
            state.upsert_source(replace(source, error_code=code))
        assert dict(state.failure_counts()) == {
            "unsupported_source": 2,
            "unknown": 1,
        }

    def test_deleting_a_source_removes_only_that_source(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_source(make_source("s1", path="/tmp/approved/a.pdf"))
        state.upsert_source(make_source("s2", path="/tmp/approved/b.pdf"))
        state.delete_source("s1")
        assert [source.source_id for source in state.list_sources()] == ["s2"]

    def test_delete_root_sources_reports_what_it_removed(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_source(make_source("s1", path="/tmp/approved/a.pdf"))
        state.upsert_source(make_source("s2", path="/tmp/approved/b.pdf"))
        assert sorted(state.delete_root_sources("root-1")) == ["s1", "s2"]
        assert state.list_sources() == ()


class TestRecentSources:
    @pytest.fixture(autouse=True)
    def _roots(self, state: SqliteStateRepository) -> None:
        state.add_root(make_root("root-1", "/tmp/one"))
        state.add_root(make_root("root-2", "/tmp/two"))

    def test_the_most_recently_modified_source_comes_first(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_source(
            make_source("old", path="/tmp/one/old.pdf", modified_at=_NOW)
        )
        state.upsert_source(
            make_source(
                "new",
                path="/tmp/one/new.pdf",
                modified_at=_NOW + timedelta(days=5),
            )
        )
        recent = state.recent_sources(10, ("root-1",), ())
        assert [source.source_id for source in recent] == ["new", "old"]

    def test_the_limit_is_honored(self, state: SqliteStateRepository) -> None:
        for index in range(5):
            state.upsert_source(
                make_source(
                    f"s{index}",
                    path=f"/tmp/one/{index}.pdf",
                    modified_at=_NOW + timedelta(hours=index),
                )
            )
        assert len(state.recent_sources(2, ("root-1",), ())) == 2

    def test_a_zero_limit_returns_nothing(self, state: SqliteStateRepository) -> None:
        state.upsert_source(make_source("s1", path="/tmp/one/a.pdf"))
        assert state.recent_sources(0, ("root-1",), ()) == ()

    def test_root_filtering_is_applied(self, state: SqliteStateRepository) -> None:
        state.upsert_source(make_source("in", "root-1", "/tmp/one/a.pdf"))
        state.upsert_source(make_source("out", "root-2", "/tmp/two/b.pdf"))
        recent = state.recent_sources(10, ("root-1",), ())
        assert [source.source_id for source in recent] == ["in"]

    def test_extension_filtering_is_applied(self, state: SqliteStateRepository) -> None:
        state.upsert_source(make_source("pdf", path="/tmp/one/a.pdf"))
        state.upsert_source(make_source("md", path="/tmp/one/b.md"))
        recent = state.recent_sources(10, ("root-1",), (".md",))
        assert [source.source_id for source in recent] == ["md"]

    def test_pending_sources_are_excluded(self, state: SqliteStateRepository) -> None:
        state.upsert_source(
            make_source("pending", path="/tmp/one/p.pdf", status=SourceStatus.PENDING)
        )
        assert state.recent_sources(10, ("root-1",), ()) == ()


class TestContentMatching:
    @pytest.fixture(autouse=True)
    def _root(self, state: SqliteStateRepository) -> None:
        state.add_root(make_root())

    def test_a_unique_match_is_returned(self, state: SqliteStateRepository) -> None:
        state.upsert_source(make_source("s1", content_sha256="c" * 64, byte_size=99))
        found = state.find_source_by_content("root-1", "c" * 64, 99)
        assert found is not None
        assert found.source_id == "s1"

    def test_duplicate_content_is_ambiguous_and_returns_nothing(
        self, state: SqliteStateRepository
    ) -> None:
        # Two files with identical bytes cannot identify a rename, so the caller
        # must fall back to delete-plus-add.
        state.upsert_source(
            make_source("s1", path="/tmp/approved/a.pdf", content_sha256="c" * 64)
        )
        state.upsert_source(
            make_source("s2", path="/tmp/approved/b.pdf", content_sha256="c" * 64)
        )
        assert state.find_source_by_content("root-1", "c" * 64, 1024) is None

    def test_a_different_size_is_not_a_match(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_source(make_source("s1", content_sha256="c" * 64, byte_size=99))
        assert state.find_source_by_content("root-1", "c" * 64, 100) is None


class TestJobQueue:
    @pytest.fixture(autouse=True)
    def _root(self, state: SqliteStateRepository) -> None:
        state.add_root(make_root())

    def test_a_job_round_trips(self, state: SqliteStateRepository) -> None:
        job = make_job()
        state.upsert_job(job)
        assert state.get_job("job-1") == job

    def test_claiming_moves_a_job_to_running_and_increments_the_attempt(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_job(make_job())
        claimed = state.claim_due_jobs(_NOW, 10)
        assert len(claimed) == 1
        assert claimed[0].state is IndexJobState.RUNNING
        assert claimed[0].attempt_count == 1

        stored = state.get_job("job-1")
        assert stored is not None
        assert stored.state is IndexJobState.RUNNING
        assert stored.attempt_count == 1

    def test_a_claimed_job_is_not_claimed_twice(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_job(make_job())
        assert len(state.claim_due_jobs(_NOW, 10)) == 1
        assert state.claim_due_jobs(_NOW, 10) == ()

    def test_the_batch_limit_is_honored(self, state: SqliteStateRepository) -> None:
        for index in range(5):
            state.upsert_job(make_job(f"job-{index}", source_id=f"s{index}"))
        assert len(state.claim_due_jobs(_NOW, 2)) == 2

    def test_jobs_are_claimed_in_creation_order(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_job(make_job("later", created_at=_NOW + timedelta(minutes=5)))
        state.upsert_job(make_job("earlier", created_at=_NOW))
        claimed = state.claim_due_jobs(_NOW + timedelta(hours=1), 1)
        assert claimed[0].job_id == "earlier"

    def test_a_future_retry_time_defers_the_job(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_job(make_job(retry_at=_NOW + timedelta(minutes=30)))
        assert state.claim_due_jobs(_NOW, 10) == ()
        assert len(state.claim_due_jobs(_NOW + timedelta(hours=1), 10)) == 1

    def test_interrupted_jobs_are_returned_to_the_queue(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_job(make_job())
        state.claim_due_jobs(_NOW, 10)
        assert state.active_and_queued_jobs() == (1, 0)

        assert state.requeue_interrupted_jobs(_NOW) == 1
        assert state.active_and_queued_jobs() == (0, 1)
        recovered = state.get_job("job-1")
        assert recovered is not None
        assert recovered.retry_at is None

    def test_terminal_jobs_are_not_recovered(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_job(make_job("done", state=IndexJobState.SUCCEEDED))
        state.upsert_job(make_job("failed", state=IndexJobState.FAILED))
        assert state.requeue_interrupted_jobs(_NOW) == 0

    def test_active_and_queued_counts_ignore_terminal_states(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_job(make_job("pending", state=IndexJobState.PENDING))
        state.upsert_job(make_job("running", state=IndexJobState.RUNNING))
        state.upsert_job(make_job("succeeded", state=IndexJobState.SUCCEEDED))
        state.upsert_job(make_job("cancelled", state=IndexJobState.CANCELLED))
        assert state.active_and_queued_jobs() == (1, 1)

    def test_pruning_removes_only_old_terminal_jobs(
        self, state: SqliteStateRepository
    ) -> None:
        state.upsert_job(make_job("old", state=IndexJobState.SUCCEEDED))
        state.upsert_job(
            make_job(
                "recent",
                state=IndexJobState.SUCCEEDED,
                created_at=_NOW + timedelta(days=10),
            )
        )
        state.upsert_job(make_job("pending", state=IndexJobState.PENDING))

        removed = state.prune_jobs([IndexJobState.SUCCEEDED], _NOW + timedelta(days=1))
        assert removed == 1
        assert state.get_job("old") is None
        assert state.get_job("recent") is not None
        assert state.get_job("pending") is not None
