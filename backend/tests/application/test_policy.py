"""Ingestion policy: every exclusion rule from the ingestion contract."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from local_knowledge.application.indexing.policy import (
    ExclusionReason,
    IngestionPolicy,
    effective_limits,
)
from local_knowledge.domain.models import FileStat, Settings, WatchRoot

_NOW = datetime(2026, 5, 1, tzinfo=UTC)
ROOT_PATH = Path("/tmp/approved")


@pytest.fixture
def policy() -> IngestionPolicy:
    return IngestionPolicy(frozenset({".pdf", ".txt", ".md", ".pptx"}))


@pytest.fixture
def root() -> WatchRoot:
    return WatchRoot(
        root_id="root-1",
        canonical_path=str(ROOT_PATH),
        display_path="~/approved",
        approved_at=_NOW,
    )


@pytest.fixture
def settings() -> Settings:
    return Settings()


def stat(
    *,
    size: int = 2048,
    regular: bool = True,
    symlink: bool = False,
) -> FileStat:
    return FileStat(
        byte_size=size,
        modified_at=_NOW,
        created_at=_NOW,
        is_regular_file=regular,
        is_symlink=symlink,
    )


class TestAcceptance:
    @pytest.mark.parametrize("name", ["a.pdf", "b.txt", "c.md", "d.pptx"])
    def test_supported_allowlisted_files_are_accepted(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings, name: str
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / name, stat(), root, settings)
        assert decision.accepted
        assert decision.reason is None

    def test_nested_files_are_accepted(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        target = ROOT_PATH / "one" / "two" / "deep.md"
        assert policy.evaluate(target, stat(), root, settings).accepted

    def test_uppercase_extensions_are_accepted(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        assert policy.evaluate(
            ROOT_PATH / "REPORT.PDF", stat(), root, settings
        ).accepted


class TestContainment:
    def test_a_path_outside_the_root_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(Path("/tmp/elsewhere/a.md"), stat(), root, settings)
        assert decision.reason is ExclusionReason.OUTSIDE_ROOT

    def test_a_sibling_directory_with_a_shared_prefix_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(
            Path("/tmp/approved-other/a.md"), stat(), root, settings
        )
        assert decision.reason is ExclusionReason.OUTSIDE_ROOT


class TestHiddenAndMetadata:
    def test_a_hidden_file_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / ".secret.md", stat(), root, settings)
        assert decision.reason is ExclusionReason.HIDDEN

    def test_a_file_in_a_hidden_directory_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(
            ROOT_PATH / ".git" / "notes.md", stat(), root, settings
        )
        assert decision.reason is ExclusionReason.HIDDEN

    def test_an_approved_root_may_itself_be_hidden(
        self, policy: IngestionPolicy, settings: Settings
    ) -> None:
        hidden_root = WatchRoot(
            root_id="root-1",
            canonical_path="/tmp/.private-notes",
            display_path="~/.private-notes",
            approved_at=_NOW,
        )
        target = Path("/tmp/.private-notes/notes.md")
        assert policy.evaluate(target, stat(), hidden_root, settings).accepted

    @pytest.mark.parametrize("name", [".DS_Store", "._resource.md", ".localized"])
    def test_macos_metadata_files_are_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings, name: str
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / name, stat(), root, settings)
        assert decision.reason is ExclusionReason.MACOS_METADATA

    def test_a_macosx_resource_directory_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(
            ROOT_PATH / "__MACOSX" / "notes.md", stat(), root, settings
        )
        assert decision.reason is ExclusionReason.MACOS_METADATA


class TestTransientFiles:
    @pytest.mark.parametrize("name", ["~$report.pptx", ".~lock.notes.md"])
    def test_office_lock_files_are_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings, name: str
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / name, stat(), root, settings)
        assert decision.reason is ExclusionReason.LOCK_FILE

    @pytest.mark.parametrize(
        "name", ["notes.md.swp", "notes.md.bak", "notes.md~", ".#notes.md"]
    )
    def test_editor_artifacts_are_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings, name: str
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / name, stat(), root, settings)
        assert decision.reason is ExclusionReason.EDITOR_ARTIFACT

    @pytest.mark.parametrize(
        "name",
        ["big.pdf.part", "big.pdf.crdownload", "big.pdf.download", "big.pdf.partial"],
    )
    def test_partial_downloads_are_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings, name: str
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / name, stat(), root, settings)
        assert decision.reason is ExclusionReason.PARTIAL_DOWNLOAD


class TestPackages:
    @pytest.mark.parametrize(
        "package", ["Notes.app", "Library.photoslibrary", "Doc.rtfd", "P.xcodeproj"]
    )
    def test_files_inside_macos_packages_are_rejected(
        self,
        policy: IngestionPolicy,
        root: WatchRoot,
        settings: Settings,
        package: str,
    ) -> None:
        decision = policy.evaluate(
            ROOT_PATH / package / "content.txt", stat(), root, settings
        )
        assert decision.reason is ExclusionReason.INSIDE_PACKAGE


class TestFileKind:
    def test_a_symlink_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(
            ROOT_PATH / "alias.md", stat(symlink=True), root, settings
        )
        assert decision.reason is ExclusionReason.SYMLINK

    def test_a_non_regular_file_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(
            ROOT_PATH / "pipe.md", stat(regular=False), root, settings
        )
        assert decision.reason is ExclusionReason.NOT_REGULAR_FILE

    def test_a_vanished_file_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / "gone.md", None, root, settings)
        assert decision.reason is ExclusionReason.MISSING


class TestExtensions:
    def test_a_non_allowlisted_extension_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / "archive.zip", stat(), root, settings)
        assert decision.reason is ExclusionReason.EXTENSION_NOT_ALLOWED

    def test_a_file_without_an_extension_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / "Makefile", stat(), root, settings)
        assert decision.reason is ExclusionReason.EXTENSION_NOT_ALLOWED

    def test_an_allowlisted_extension_without_an_extractor_is_reported_distinctly(
        self, root: WatchRoot
    ) -> None:
        # The user allowlisted a type nothing can parse yet: that is a different
        # situation from a type they did not ask for.
        policy = IngestionPolicy(frozenset({".md"}))
        settings = Settings(extensions=(".md", ".docx"))
        decision = policy.evaluate(ROOT_PATH / "a.docx", stat(), root, settings)
        assert decision.reason is ExclusionReason.UNSUPPORTED_EXTENSION

    def test_a_root_override_replaces_the_global_allowlist(
        self, policy: IngestionPolicy, settings: Settings
    ) -> None:
        root = WatchRoot(
            root_id="root-1",
            canonical_path=str(ROOT_PATH),
            display_path="~/approved",
            approved_at=_NOW,
            extensions=(".md",),
        )
        assert policy.evaluate(ROOT_PATH / "a.md", stat(), root, settings).accepted
        rejected = policy.evaluate(ROOT_PATH / "a.pdf", stat(), root, settings)
        assert rejected.reason is ExclusionReason.EXTENSION_NOT_ALLOWED


class TestSizeBounds:
    def test_a_file_over_the_ceiling_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot
    ) -> None:
        settings = Settings(max_file_bytes=1024)
        decision = policy.evaluate(
            ROOT_PATH / "big.pdf", stat(size=2048), root, settings
        )
        assert decision.reason is ExclusionReason.TOO_LARGE

    def test_a_file_exactly_at_the_ceiling_is_accepted(
        self, policy: IngestionPolicy, root: WatchRoot
    ) -> None:
        settings = Settings(max_file_bytes=2048)
        assert policy.evaluate(
            ROOT_PATH / "edge.pdf", stat(size=2048), root, settings
        ).accepted

    def test_an_empty_file_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        decision = policy.evaluate(ROOT_PATH / "a.md", stat(size=0), root, settings)
        assert decision.reason is ExclusionReason.EMPTY_FILE

    def test_a_root_override_replaces_the_global_ceiling(
        self, policy: IngestionPolicy
    ) -> None:
        root = WatchRoot(
            root_id="root-1",
            canonical_path=str(ROOT_PATH),
            display_path="~/approved",
            approved_at=_NOW,
            max_file_bytes=512,
        )
        settings = Settings(max_file_bytes=10_000_000)
        decision = policy.evaluate(ROOT_PATH / "a.pdf", stat(size=1024), root, settings)
        assert decision.reason is ExclusionReason.TOO_LARGE


class TestEffectiveLimits:
    def test_limits_are_inherited_when_not_overridden(
        self, root: WatchRoot, settings: Settings
    ) -> None:
        limits = effective_limits(root, settings)
        assert limits.extensions == frozenset(settings.extensions)
        assert limits.max_file_bytes == settings.max_file_bytes

    def test_overrides_win(self, settings: Settings) -> None:
        root = WatchRoot(
            root_id="root-1",
            canonical_path=str(ROOT_PATH),
            display_path="~/approved",
            approved_at=_NOW,
            extensions=(".txt",),
            max_file_bytes=99,
        )
        limits = effective_limits(root, settings)
        assert limits.extensions == frozenset({".txt"})
        assert limits.max_file_bytes == 99


class TestDependencyDirectories:
    """Vendored third-party trees must never reach the index.

    This is the regression guard for a real incident: approving `~/Documents`
    pulled in 5029 files from `node_modules` against 72 of the user's own, so every
    search returned other people's framework documentation.
    """

    @pytest.mark.parametrize(
        "directory",
        [
            "node_modules",
            "vendor",
            "venv",
            "site-packages",
            "Pods",
            "bower_components",
            "DerivedData",
            "__pycache__",
        ],
    )
    def test_files_inside_a_dependency_directory_are_rejected(
        self,
        policy: IngestionPolicy,
        root: WatchRoot,
        settings: Settings,
        directory: str,
    ) -> None:
        decision = policy.evaluate(
            ROOT_PATH / "my-project" / directory / "README.md", stat(), root, settings
        )
        assert decision.reason is ExclusionReason.INSIDE_DEPENDENCY_DIRECTORY

    def test_a_deeply_nested_dependency_file_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        deep = (
            ROOT_PATH
            / "project"
            / "node_modules"
            / "next"
            / "dist"
            / "docs"
            / "01-app"
            / "index.md"
        )
        decision = policy.evaluate(deep, stat(), root, settings)
        assert decision.reason is ExclusionReason.INSIDE_DEPENDENCY_DIRECTORY

    def test_a_similarly_named_folder_is_still_indexed(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        # Only an exact directory name is excluded, so a real folder that merely
        # contains the word survives.
        for name in ("my node_modules notes", "vendors", "adventure"):
            decision = policy.evaluate(
                ROOT_PATH / name / "notes.md", stat(), root, settings
            )
            assert decision.accepted, name

    def test_build_output_names_are_deliberately_not_excluded(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        # `build`, `dist`, `out`, and `target` are plausible names for real folders.
        # Hiding a document the user wrote is worse than indexing a generated one.
        for name in ("build", "dist", "out", "target"):
            decision = policy.evaluate(
                ROOT_PATH / name / "notes.md", stat(), root, settings
            )
            assert decision.accepted, name


class TestCloudPlaceholders:
    """A file whose contents live only in the cloud must be left alone.

    Reading one makes macOS download it. During the same incident this turned a
    tree of evicted iCloud placeholders into thousands of materialised files, so
    merely walking a folder caused network traffic and consumed disk.
    """

    def test_a_dataless_file_is_rejected(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        placeholder = FileStat(
            byte_size=4096,
            modified_at=_NOW,
            created_at=_NOW,
            is_regular_file=True,
            is_symlink=False,
            is_dataless=True,
        )
        decision = policy.evaluate(
            ROOT_PATH / "evicted.pdf", placeholder, root, settings
        )
        assert decision.reason is ExclusionReason.NOT_DOWNLOADED

    def test_the_same_file_is_accepted_once_downloaded(
        self, policy: IngestionPolicy, root: WatchRoot, settings: Settings
    ) -> None:
        assert policy.evaluate(
            ROOT_PATH / "evicted.pdf", stat(), root, settings
        ).accepted

    def test_files_default_to_being_present_on_disk(self) -> None:
        assert stat().is_dataless is False
