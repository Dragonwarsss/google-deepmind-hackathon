"""Consent, root registration, and settings.

The consent tests are the important ones: suggesting a folder must not touch it,
and removing a root must delete derived state without touching originals.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from local_knowledge.application.sources.service import display_path_for
from local_knowledge.domain.errors import (
    PathSecurityError,
    RootNotFoundError,
    RootOverlapError,
)
from local_knowledge.domain.models import HealthState, Settings
from tests.conftest import Harness


class TestConsent:
    def test_suggestions_are_offered_without_touching_the_filesystem(
        self, harness: Harness
    ) -> None:
        suggestions = harness.services.sources.suggested_roots()
        assert [s.display_path for s in suggestions] == ["~/Documents", "~/Downloads"]
        # Nothing was enumerated, stat'ed, hashed, read, or watched.
        assert harness.filesystem.visited == []
        assert harness.watcher.watched == ()

    def test_suggestions_report_whether_a_folder_is_already_approved(
        self, harness: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_home = tmp_path / "home"
        documents = fake_home / "Documents"
        documents.mkdir(parents=True)
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

        before = {
            s.display_path: s.already_approved
            for s in harness.services.sources.suggested_roots()
        }
        assert before["~/Documents"] is False

        harness.services.sources.approve_root(documents)
        after = {
            s.display_path: s.already_approved
            for s in harness.services.sources.suggested_roots()
        }
        assert after["~/Documents"] is True
        assert after["~/Downloads"] is False

    def test_nothing_is_indexed_before_a_folder_is_approved(
        self, harness: Harness
    ) -> None:
        (harness.workspace / "private.md").write_text("secret", encoding="utf-8")
        assert harness.services.sources.list_roots() == ()
        assert harness.state.list_sources() == ()
        assert harness.index.documents == {}
        assert harness.filesystem.visited == []


class TestApproval:
    def test_approving_registers_the_root_and_starts_watching_it(
        self, harness: Harness
    ) -> None:
        root = harness.services.sources.approve_root(harness.workspace)
        assert root.enabled is True
        assert root.paused is False
        assert root.canonical_path == str(harness.workspace.resolve())
        assert harness.watcher.watched == (str(harness.workspace.resolve()),)

    def test_the_display_path_abbreviates_the_home_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_home = tmp_path / "home"
        (fake_home / "Documents").mkdir(parents=True)
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
        assert display_path_for(fake_home / "Documents") == "~/Documents"

    def test_a_path_outside_home_keeps_its_absolute_form(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_home = tmp_path / "home"
        fake_home.mkdir()
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
        assert display_path_for(Path("/Volumes/Work")) == "/Volumes/Work"

    def test_approving_the_same_folder_twice_is_idempotent(
        self, harness: Harness
    ) -> None:
        first = harness.services.sources.approve_root(harness.workspace)
        second = harness.services.sources.approve_root(harness.workspace)
        assert first.root_id == second.root_id
        assert len(harness.services.sources.list_roots()) == 1

    def test_a_nested_folder_is_rejected(self, harness: Harness) -> None:
        harness.services.sources.approve_root(harness.workspace)
        nested = harness.workspace / "inner"
        nested.mkdir()
        with pytest.raises(RootOverlapError, match="overlaps"):
            harness.services.sources.approve_root(nested)

    def test_a_parent_of_an_approved_folder_is_rejected(self, harness: Harness) -> None:
        nested = harness.workspace / "inner"
        nested.mkdir()
        harness.services.sources.approve_root(nested)
        with pytest.raises(RootOverlapError, match="overlaps"):
            harness.services.sources.approve_root(harness.workspace)

    def test_sibling_folders_are_both_allowed(self, harness: Harness) -> None:
        first = harness.workspace / "one"
        second = harness.workspace / "two"
        first.mkdir()
        second.mkdir()
        harness.services.sources.approve_root(first)
        harness.services.sources.approve_root(second)
        assert len(harness.services.sources.list_roots()) == 2

    def test_a_missing_folder_is_rejected(self, harness: Harness) -> None:
        with pytest.raises(PathSecurityError, match="unavailable"):
            harness.services.sources.approve_root(harness.workspace / "absent")

    def test_a_file_is_not_a_folder(self, harness: Harness) -> None:
        target = harness.workspace / "notes.md"
        target.write_text("x", encoding="utf-8")
        with pytest.raises(PathSecurityError, match="not a directory"):
            harness.services.sources.approve_root(target)

    def test_a_symlinked_folder_is_rejected(
        self, harness: Harness, tmp_path: Path
    ) -> None:
        real = tmp_path / "real"
        real.mkdir()
        link = tmp_path / "link"
        link.symlink_to(real, target_is_directory=True)
        with pytest.raises(PathSecurityError, match="Symbolic-link roots"):
            harness.services.sources.approve_root(link)

    def test_overrides_are_stored(self, harness: Harness) -> None:
        root = harness.services.sources.approve_root(
            harness.workspace, extensions=("MD", ".txt"), max_file_bytes=4096
        )
        assert root.extensions == (".md", ".txt")
        assert root.max_file_bytes == 4096


class TestRemoval:
    async def test_removing_a_root_deletes_all_of_its_derived_state(
        self, harness: Harness
    ) -> None:
        (harness.workspace / "notes.md").write_text("Body content.", encoding="utf-8")
        root = harness.approve(harness.workspace)
        await harness.drain()
        assert harness.state.list_sources()
        assert harness.index.documents

        await harness.services.sources.remove_root(root.root_id)

        assert harness.services.sources.list_roots() == ()
        assert harness.state.list_sources() == ()
        assert harness.index.documents == {}

    async def test_removing_a_root_stops_watching_it(self, harness: Harness) -> None:
        root = harness.approve(harness.workspace)
        assert harness.watcher.watched
        await harness.services.sources.remove_root(root.root_id)
        assert harness.watcher.watched == ()

    async def test_original_files_survive_removal(self, harness: Harness) -> None:
        target = harness.workspace / "notes.md"
        target.write_text("Precious content.", encoding="utf-8")
        root = harness.approve(harness.workspace)
        await harness.drain()

        await harness.services.sources.remove_root(root.root_id)
        assert target.exists()
        assert target.read_text(encoding="utf-8") == "Precious content."

    async def test_only_the_removed_root_is_affected(self, harness: Harness) -> None:
        first = harness.workspace / "one"
        second = harness.workspace / "two"
        first.mkdir()
        second.mkdir()
        (first / "a.md").write_text("Content one.", encoding="utf-8")
        (second / "b.md").write_text("Content two.", encoding="utf-8")
        root_one = harness.approve(first)
        harness.approve(second)
        await harness.drain()

        await harness.services.sources.remove_root(root_one.root_id)

        remaining = harness.state.list_sources()
        assert [source.display_name for source in remaining] == ["b.md"]
        indexed = {s.display_name for s, _ in harness.index.documents.values()}
        assert indexed == {"b.md"}

    async def test_removing_an_unknown_root_is_reported(self, harness: Harness) -> None:
        with pytest.raises(RootNotFoundError, match="not registered"):
            await harness.services.sources.remove_root("nope")


class TestPausingARoot:
    def test_pausing_a_root_stops_watching_it(self, harness: Harness) -> None:
        root = harness.services.sources.approve_root(harness.workspace)
        assert harness.watcher.watched

        harness.services.sources.set_root_paused(root.root_id, True)
        assert not harness.watcher.watched

        harness.services.sources.set_root_paused(root.root_id, False)
        assert harness.watcher.watched == (str(harness.workspace.resolve()),)

    def test_pausing_an_unknown_root_is_reported(self, harness: Harness) -> None:
        with pytest.raises(RootNotFoundError):
            harness.services.sources.set_root_paused("nope", True)


class TestSettings:
    def test_defaults_match_the_documented_allowlist(self, harness: Harness) -> None:
        settings = harness.services.sources.get_settings()
        assert settings.extensions == (".md", ".pdf", ".pptx", ".txt")
        assert settings.max_file_bytes == 100 * 1024 * 1024
        assert settings.shortcut == "control+option+k"

    def test_settings_persist(self, harness: Harness) -> None:
        harness.services.sources.update_settings(
            Settings(extensions=(".md",), max_file_bytes=1234, shortcut="control+k")
        )
        reloaded = harness.services.sources.get_settings()
        assert reloaded.extensions == (".md",)
        assert reloaded.max_file_bytes == 1234
        assert reloaded.shortcut == "control+k"

    def test_updating_settings_preserves_the_pause_flag(self, harness: Harness) -> None:
        harness.services.sources.pause_indexing()
        current = harness.services.sources.get_settings()
        harness.services.sources.update_settings(
            Settings(
                extensions=(".md",),
                max_file_bytes=current.max_file_bytes,
                indexing_paused=current.indexing_paused,
                shortcut=current.shortcut,
            )
        )
        assert harness.services.sources.get_settings().indexing_paused is True

    def test_an_empty_allowlist_is_rejected(self, harness: Harness) -> None:
        with pytest.raises(ValueError, match="At least one extension"):
            harness.services.sources.update_settings(Settings(extensions=()))


class TestWatcherHealth:
    def test_root_health_is_recorded(self, harness: Harness) -> None:
        root = harness.services.sources.approve_root(harness.workspace)
        harness.state.update_root_health(
            root.root_id, HealthState.DEGRADED, "watcher_degraded"
        )
        reloaded = harness.state.get_root(root.root_id)
        assert reloaded is not None
        assert reloaded.watcher_health is HealthState.DEGRADED
        assert reloaded.error_code == "watcher_degraded"
