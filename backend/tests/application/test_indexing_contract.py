"""Ingestion contract: idempotence, change detection, moves, and recovery.

These tests drive the real `IndexingService` against a real SQLite control plane
and an in-memory search index, so they exercise the actual job lifecycle rather
than a simplified stand-in.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from local_knowledge.application.indexing.service import (
    EMBEDDING_FINGERPRINT_KEY,
    canonical_file_uri,
)
from local_knowledge.domain.models import (
    IndexJob,
    IndexJobKind,
    IndexJobState,
    Settings,
    SourceStatus,
    WatchEvent,
    WatchEventKind,
)
from tests.conftest import Harness


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def chunk_texts(harness: Harness, source_id: str) -> list[str]:
    return sorted(
        chunk.text
        for source, chunk in harness.index.documents.values()
        if source.source_id == source_id
    )


class TestInitialScan:
    async def test_an_approved_root_is_indexed_end_to_end(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "# Title\n\nSearchable body text.\n")
        harness.approve(harness.workspace)
        await harness.drain()

        sources = harness.state.list_sources()
        assert len(sources) == 1
        assert sources[0].status is SourceStatus.INDEXED
        assert sources[0].display_name == "notes.md"
        assert harness.index.documents

    async def test_the_canonical_uri_is_a_percent_encoded_file_url(
        self, harness: Harness
    ) -> None:
        path = write(harness.workspace / "quarterly report.md", "Body text here.")
        harness.approve(harness.workspace)
        await harness.drain()

        source = harness.state.get_source_by_path(str(path))
        assert source is not None
        assert source.canonical_uri.startswith("file://")
        assert "%20" in source.canonical_uri
        assert source.canonical_uri == canonical_file_uri(path)

    async def test_every_supported_format_is_ingested(self, harness: Harness) -> None:
        from tests.fixtures.builders import build_pdf, build_pptx

        write(harness.workspace / "a.txt", "Plain text content here.")
        write(harness.workspace / "b.md", "# Heading\n\nMarkdown content here.")
        build_pdf(harness.workspace / "c.pdf", [["Pdf content here."]])
        build_pptx(harness.workspace / "d.pptx", [("Deck", ["Slide content here."])])

        harness.approve(harness.workspace)
        await harness.drain()

        extensions = {source.extension for source in harness.state.list_sources()}
        assert extensions == {".txt", ".md", ".pdf", ".pptx"}
        assert all(
            source.status is SourceStatus.INDEXED
            for source in harness.state.list_sources()
        )

    async def test_a_source_row_exists_before_the_expensive_work_runs(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body text here.")
        root = harness.approve(harness.workspace)
        # Run only the scan job, not the resulting index job.
        await harness.services.indexing.scan_root(
            harness.services.indexing.require_root(root.root_id)
        )

        sources = harness.state.list_sources()
        assert len(sources) == 1
        assert sources[0].status is SourceStatus.PENDING
        # Durable job exists, but nothing has been parsed or embedded yet.
        assert harness.state.active_and_queued_jobs()[1] >= 1
        assert harness.index.documents == {}
        assert harness.embedder.document_calls == 0


class TestIdempotence:
    async def test_rescanning_unchanged_files_does_no_work(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Stable body content.")
        root = harness.approve(harness.workspace)
        await harness.drain()

        embed_calls = harness.embedder.document_calls
        documents = dict(harness.index.documents)

        harness.services.indexing.enqueue_root_scan(root.root_id)
        await harness.drain()

        assert harness.embedder.document_calls == embed_calls
        assert harness.index.documents == documents

    async def test_reindexing_identical_bytes_yields_identical_chunk_ids(
        self, harness: Harness
    ) -> None:
        path = write(harness.workspace / "notes.md", "Deterministic body content.")
        root = harness.approve(harness.workspace)
        await harness.drain()
        first = set(harness.index.documents)

        # Force a rebuild: same bytes must produce the same identifiers.
        await harness.services.indexing.rebuild_root(
            harness.services.indexing.require_root(root.root_id)
        )
        await harness.drain()
        assert set(harness.index.documents) == first
        assert path.exists()

    async def test_processing_the_same_event_twice_is_harmless(
        self, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        await harness.drain()
        path = write(harness.workspace / "new.md", "Fresh content here.")

        event = WatchEvent(kind=WatchEventKind.CREATED, path=str(path))
        await harness.services.indexing.apply_event(event)
        await harness.services.indexing.apply_event(event)
        await harness.drain()

        assert len(harness.state.list_sources()) == 1

    async def test_duplicate_events_collapse_into_one_job(
        self, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        await harness.drain()
        path = write(harness.workspace / "burst.md", "Content written once.")

        for _ in range(5):
            await harness.services.indexing.apply_event(
                WatchEvent(kind=WatchEventKind.MODIFIED, path=str(path))
            )
        _, queued = harness.state.active_and_queued_jobs()
        assert queued == 1


class TestUpdates:
    async def test_changed_content_is_reindexed(self, harness: Harness) -> None:
        path = write(harness.workspace / "notes.md", "Original body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id
        assert any("Original" in text for text in chunk_texts(harness, source_id))

        write(path, "Completely replaced body content.")
        await harness.services.indexing.apply_event(
            WatchEvent(kind=WatchEventKind.MODIFIED, path=str(path))
        )
        await harness.drain()

        texts = chunk_texts(harness, source_id)
        assert any("replaced" in text for text in texts)
        assert not any("Original" in text for text in texts)

    async def test_the_source_id_is_stable_across_an_update(
        self, harness: Harness
    ) -> None:
        path = write(harness.workspace / "notes.md", "First version content.")
        harness.approve(harness.workspace)
        await harness.drain()
        original_id = harness.state.list_sources()[0].source_id

        write(path, "Second version content.")
        await harness.services.indexing.apply_event(
            WatchEvent(kind=WatchEventKind.MODIFIED, path=str(path))
        )
        await harness.drain()

        assert harness.state.list_sources()[0].source_id == original_id

    async def test_stale_chunks_do_not_survive_a_shrinking_document(
        self, harness: Harness
    ) -> None:
        # Long enough to exceed the chunker's target and produce several chunks.
        long_body = "\n\n".join(
            f"Paragraph number {index} " + " ".join(f"word{n}" for n in range(60))
            for index in range(40)
        )
        path = write(harness.workspace / "notes.md", long_body)
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id
        assert len(chunk_texts(harness, source_id)) > 1

        write(path, "Now just one short paragraph.")
        await harness.services.indexing.apply_event(
            WatchEvent(kind=WatchEventKind.MODIFIED, path=str(path))
        )
        await harness.drain()

        texts = chunk_texts(harness, source_id)
        assert len(texts) == 1
        assert "Paragraph number" not in texts[0]


class TestDeletion:
    async def test_a_deleted_file_loses_its_derived_state(
        self, harness: Harness
    ) -> None:
        path = write(harness.workspace / "notes.md", "Body content here.")
        harness.approve(harness.workspace)
        await harness.drain()
        assert harness.index.documents

        path.unlink()
        await harness.services.indexing.apply_event(
            WatchEvent(kind=WatchEventKind.DELETED, path=str(path))
        )
        await harness.drain()

        assert harness.state.list_sources() == ()
        assert harness.index.documents == {}

    async def test_deleting_twice_is_idempotent(self, harness: Harness) -> None:
        path = write(harness.workspace / "notes.md", "Body content here.")
        harness.approve(harness.workspace)
        await harness.drain()
        path.unlink()

        for _ in range(2):
            await harness.services.indexing.apply_event(
                WatchEvent(kind=WatchEventKind.DELETED, path=str(path))
            )
            await harness.drain()
        assert harness.state.list_sources() == ()

    async def test_a_missed_delete_is_caught_by_reconciliation(
        self, harness: Harness
    ) -> None:
        path = write(harness.workspace / "notes.md", "Body content here.")
        root = harness.approve(harness.workspace)
        await harness.drain()

        # Delete without ever emitting an event, as a coalesced burst would.
        path.unlink()
        harness.services.indexing.enqueue_root_scan(root.root_id)
        await harness.drain()

        assert harness.state.list_sources() == ()
        assert harness.index.documents == {}

    async def test_original_files_are_never_touched(self, harness: Harness) -> None:
        path = write(harness.workspace / "notes.md", "Precious user content.")
        before = path.read_bytes()
        root = harness.approve(harness.workspace)
        await harness.drain()

        await harness.services.indexing.rebuild_root(
            harness.services.indexing.require_root(root.root_id)
        )
        await harness.drain()
        await harness.services.sources.remove_root(root.root_id)

        assert path.exists()
        assert path.read_bytes() == before


class TestMoves:
    async def test_a_rename_preserves_the_source_id(self, harness: Harness) -> None:
        path = write(harness.workspace / "before.md", "Unchanged body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        original = harness.state.list_sources()[0]

        moved = harness.workspace / "after.md"
        path.rename(moved)
        await harness.services.indexing.apply_event(
            WatchEvent(
                kind=WatchEventKind.MOVED, path=str(moved), previous_path=str(path)
            )
        )
        await harness.drain()

        sources = harness.state.list_sources()
        assert len(sources) == 1
        assert sources[0].source_id == original.source_id
        assert sources[0].display_name == "after.md"
        assert sources[0].canonical_path == str(moved)

    async def test_a_rename_updates_the_indexed_metadata_without_re_embedding(
        self, harness: Harness
    ) -> None:
        path = write(harness.workspace / "before.md", "Unchanged body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        calls_before = harness.embedder.document_calls

        moved = harness.workspace / "after.md"
        path.rename(moved)
        await harness.services.indexing.apply_event(
            WatchEvent(
                kind=WatchEventKind.MOVED, path=str(moved), previous_path=str(path)
            )
        )
        await harness.drain()

        # Content did not change, so the vectors must be reused.
        assert harness.embedder.document_calls == calls_before
        names = {source.display_name for source, _ in harness.index.documents.values()}
        assert names == {"after.md"}

    async def test_moving_out_of_every_root_removes_derived_state(
        self, harness: Harness, tmp_path: Path
    ) -> None:
        path = write(harness.workspace / "notes.md", "Body content here.")
        harness.approve(harness.workspace)
        await harness.drain()

        outside = tmp_path / "outside"
        outside.mkdir()
        destination = outside / "notes.md"
        path.rename(destination)
        await harness.services.indexing.apply_event(
            WatchEvent(
                kind=WatchEventKind.MOVED,
                path=str(destination),
                previous_path=str(path),
            )
        )
        await harness.drain()

        assert harness.state.list_sources() == ()
        assert harness.index.documents == {}

    async def test_a_changed_extension_forces_reprocessing(
        self, harness: Harness
    ) -> None:
        path = write(harness.workspace / "notes.md", "# H\n\nBody content here.")
        harness.approve(harness.workspace)
        await harness.drain()
        original_id = harness.state.list_sources()[0].source_id

        renamed = harness.workspace / "notes.txt"
        path.rename(renamed)
        await harness.services.indexing.apply_event(
            WatchEvent(
                kind=WatchEventKind.MOVED, path=str(renamed), previous_path=str(path)
            )
        )
        await harness.drain()

        sources = harness.state.list_sources()
        assert len(sources) == 1
        assert sources[0].source_id == original_id
        assert sources[0].extension == ".txt"
        # Re-extracted with the plain-text rules, so the heading is now body text.
        assert harness.index.documents

    async def test_ambiguous_duplicate_content_falls_back_to_delete_plus_add(
        self, harness: Harness
    ) -> None:
        identical = "Exactly the same body content."
        write(harness.workspace / "one.md", identical)
        write(harness.workspace / "two.md", identical)
        root = harness.approve(harness.workspace)
        await harness.drain()
        assert len(harness.state.list_sources()) == 2

        (harness.workspace / "one.md").rename(harness.workspace / "three.md")
        harness.services.indexing.enqueue_root_scan(root.root_id)
        await harness.drain()

        paths = {Path(s.canonical_path).name for s in harness.state.list_sources()}
        assert paths == {"two.md", "three.md"}


class TestRestartRecovery:
    async def test_a_job_left_running_by_a_crash_is_requeued(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content here.")
        harness.approve(harness.workspace)
        # Claim without running, simulating a process that died mid-job.
        claimed = harness.state.claim_due_jobs(harness.clock.now(), 10)
        assert claimed
        assert harness.state.active_and_queued_jobs()[0] == len(claimed)

        assert harness.services.indexing.recover_interrupted_jobs() == len(claimed)
        assert harness.state.active_and_queued_jobs() == (0, len(claimed))

        await harness.drain()
        assert harness.state.list_sources()[0].status is SourceStatus.INDEXED

    async def test_recovery_is_a_no_op_when_nothing_was_interrupted(
        self, harness: Harness
    ) -> None:
        assert harness.services.indexing.recover_interrupted_jobs() == 0


class TestPauseAndResume:
    async def test_pausing_stops_the_queue_from_draining(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content here.")
        harness.approve(harness.workspace)
        harness.services.sources.pause_indexing()

        assert await harness.services.indexing.process_due_jobs() == 0
        assert harness.index.documents == {}

    async def test_resuming_drains_the_work_that_accumulated(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content here.")
        harness.approve(harness.workspace)
        harness.services.sources.pause_indexing()
        await harness.drain()
        assert harness.state.list_sources() == ()

        harness.services.sources.resume_indexing()
        await harness.drain()
        assert harness.state.list_sources()[0].status is SourceStatus.INDEXED

    async def test_pause_state_is_visible_in_settings(self, harness: Harness) -> None:
        assert harness.services.sources.get_settings().indexing_paused is False
        assert harness.services.sources.pause_indexing().indexing_paused is True
        assert harness.services.sources.resume_indexing().indexing_paused is False


class TestFailureHandling:
    async def test_a_parser_failure_is_recorded_without_stopping_the_queue(
        self, harness: Harness
    ) -> None:
        # A .pdf that is not a PDF fails permanently; its neighbor must still index.
        (harness.workspace / "broken.pdf").write_bytes(b"not a pdf at all")
        write(harness.workspace / "good.md", "Perfectly fine body content.")
        harness.approve(harness.workspace)
        await harness.drain()

        by_name = {
            source.display_name: source for source in harness.state.list_sources()
        }
        assert by_name["broken.pdf"].status is SourceStatus.FAILED
        assert by_name["broken.pdf"].error_code == "unsupported_source"
        assert by_name["good.md"].status is SourceStatus.INDEXED

    async def test_a_failed_source_is_not_searchable(self, harness: Harness) -> None:
        (harness.workspace / "broken.pdf").write_bytes(b"not a pdf at all")
        harness.approve(harness.workspace)
        await harness.drain()
        assert harness.index.documents == {}

    async def test_a_failure_message_carries_no_path_or_traceback(
        self, harness: Harness
    ) -> None:
        (harness.workspace / "broken.pdf").write_bytes(b"not a pdf at all")
        harness.approve(harness.workspace)
        await harness.drain()

        source = harness.state.list_sources()[0]
        assert source.error_message is not None
        assert str(harness.workspace) not in source.error_message
        assert "Traceback" not in source.error_message

    async def test_failures_are_grouped_by_safe_error_code(
        self, harness: Harness
    ) -> None:
        (harness.workspace / "a.pdf").write_bytes(b"not a pdf")
        (harness.workspace / "b.pdf").write_bytes(b"also not a pdf")
        harness.approve(harness.workspace)
        await harness.drain()
        assert dict(harness.state.failure_counts()) == {"unsupported_source": 2}

    async def test_an_image_only_pdf_is_recorded_as_a_typed_diagnostic(
        self, harness: Harness
    ) -> None:
        from tests.fixtures.builders import build_image_only_pdf

        build_image_only_pdf(harness.workspace / "scan.pdf")
        harness.approve(harness.workspace)
        await harness.drain()

        source = harness.state.list_sources()[0]
        assert source.status is SourceStatus.FAILED
        assert source.error_code == "image_only_document"

    async def test_a_transient_dependency_failure_is_scheduled_for_retry(
        self, harness: Harness
    ) -> None:
        from local_knowledge.domain.errors import DependencyUnavailableError

        write(harness.workspace / "notes.md", "Body content here.")
        harness.approve(harness.workspace)

        calls = {"n": 0}
        original = harness.embedder.embed_documents

        async def flaky(texts: object) -> object:
            calls["n"] += 1
            if calls["n"] == 1:
                raise DependencyUnavailableError("Ollama is not running")
            return await original(texts)  # type: ignore[arg-type]

        harness.embedder.embed_documents = flaky  # type: ignore[assignment,method-assign]
        await harness.drain()

        # The job is pending again with a future retry time, not failed.
        source = harness.state.list_sources()[0]
        assert source.status is SourceStatus.PENDING
        assert harness.state.active_and_queued_jobs() == (0, 1)

        harness.clock.advance(3600)
        await harness.drain()
        assert harness.state.list_sources()[0].status is SourceStatus.INDEXED


class TestEmbeddingFingerprint:
    async def test_the_first_run_records_the_fingerprint_without_a_rebuild(
        self, harness: Harness
    ) -> None:
        assert await harness.services.indexing.ensure_embedding_fingerprint() is False
        assert (
            harness.state.get_runtime_value(EMBEDDING_FINGERPRINT_KEY)
            == harness.embedder.fingerprint_value
        )

    async def test_an_unchanged_fingerprint_does_not_schedule_a_rebuild(
        self, harness: Harness
    ) -> None:
        await harness.services.indexing.ensure_embedding_fingerprint()
        assert await harness.services.indexing.ensure_embedding_fingerprint() is False

    async def test_a_changed_fingerprint_schedules_a_controlled_rebuild(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content here.")
        harness.approve(harness.workspace)
        await harness.drain()
        await harness.services.indexing.ensure_embedding_fingerprint()

        harness.embedder.fingerprint_value = "fake-embedder:768:v2"
        assert await harness.services.indexing.ensure_embedding_fingerprint() is True

        rebuilds = [
            job
            for job in _all_jobs(harness)
            if job.kind is IndexJobKind.REBUILD and job.state is IndexJobState.PENDING
        ]
        assert len(rebuilds) == 1

    async def test_an_unavailable_embedder_does_not_wipe_the_index(
        self, harness: Harness
    ) -> None:
        from local_knowledge.domain.models import HealthState

        write(harness.workspace / "notes.md", "Body content here.")
        harness.approve(harness.workspace)
        await harness.drain()
        await harness.services.indexing.ensure_embedding_fingerprint()
        documents = dict(harness.index.documents)

        harness.embedder._health = HealthState.UNAVAILABLE
        assert await harness.services.indexing.ensure_embedding_fingerprint() is False
        assert harness.index.documents == documents


class TestSettingsChanges:
    async def test_narrowing_the_allowlist_retires_excluded_sources(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "keep.md", "Markdown body content.")
        write(harness.workspace / "drop.txt", "Plain text body content.")
        root = harness.approve(harness.workspace)
        await harness.drain()
        assert len(harness.state.list_sources()) == 2

        harness.services.sources.update_settings(Settings(extensions=(".md",)))
        harness.services.indexing.enqueue_root_scan(root.root_id)
        await harness.drain()

        names = {source.display_name for source in harness.state.list_sources()}
        assert names == {"keep.md"}
        indexed = {
            source.display_name for source, _ in harness.index.documents.values()
        }
        assert indexed == {"keep.md"}

    async def test_a_root_override_takes_precedence_over_global_settings(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "a.md", "Markdown body content.")
        write(harness.workspace / "b.txt", "Plain text body content.")
        root = harness.services.sources.approve_root(
            harness.workspace, extensions=(".txt",)
        )
        harness.services.indexing.enqueue_root_scan(root.root_id)
        await harness.drain()

        names = {source.display_name for source in harness.state.list_sources()}
        assert names == {"b.txt"}

    async def test_a_root_size_override_is_enforced(self, harness: Harness) -> None:
        write(harness.workspace / "small.md", "tiny")
        write(harness.workspace / "large.md", "x" * 5000)
        root = harness.services.sources.approve_root(
            harness.workspace, max_file_bytes=1000
        )
        harness.services.indexing.enqueue_root_scan(root.root_id)
        await harness.drain()

        names = {source.display_name for source in harness.state.list_sources()}
        assert names == {"small.md"}


def _all_jobs(harness: Harness) -> list[IndexJob]:
    import sqlite3

    connection = sqlite3.connect(harness.config.database_path)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute("SELECT job_id FROM index_jobs").fetchall()
    finally:
        connection.close()
    jobs = [harness.state.get_job(row["job_id"]) for row in rows]
    return [job for job in jobs if job is not None]


@pytest.fixture(autouse=True)
def _no_real_sleeping(harness: Harness) -> None:
    """The fake clock makes stability sampling instant."""
    assert harness.clock.slept == []
