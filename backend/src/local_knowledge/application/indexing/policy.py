"""What may be indexed, and why something was skipped.

Every exclusion returns a typed code rather than a bare `False`, so the status
surface can explain to the user why a file they expected is not searchable.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from local_knowledge.application.security import is_within
from local_knowledge.domain.models import (
    FileStat,
    Settings,
    WatchRoot,
    normalize_extension,
)

_MACOS_METADATA_NAMES: Final = frozenset(
    {".DS_Store", ".localized", "Icon\r", ".Spotlight-V100", ".Trashes", ".fseventsd"}
)
_MACOS_METADATA_PREFIXES: Final = ("._",)

# Word, Excel, and PowerPoint write `~$name.docx` while a document is open.
_LOCK_PREFIXES: Final = ("~$", ".~lock.")

# Vim, Emacs, and common editors.
_EDITOR_PREFIXES: Final = (".#",)
_EDITOR_SUFFIXES: Final = (".swp", ".swo", ".swn", ".bak", ".orig", ".tmp", "~")

_PARTIAL_DOWNLOAD_SUFFIXES: Final = (
    ".part",
    ".partial",
    ".crdownload",
    ".download",
    ".opdownload",
)

# Directories macOS presents as single documents. Their internals are not files
# the user thinks of as searchable, and none of them is a supported container.
_PACKAGE_SUFFIXES: Final = (
    ".app",
    ".bundle",
    ".framework",
    ".fcpbundle",
    ".imovielibrary",
    ".photoslibrary",
    ".pkg",
    ".rtfd",
    ".sparsebundle",
    ".xcodeproj",
)

# Directories holding third-party or generated content rather than the user's own
# documents. Indexing them is actively harmful: one JavaScript project can bury a
# personal library under thousands of vendored files, and the resulting hits are
# other people's documentation.
#
# This list is deliberately conservative. Names like `build`, `dist`, `out`, and
# `target` are also common build outputs, but they are plausible names for real
# folders too, and silently hiding a document the user wrote is a worse failure
# than indexing a few generated files.
_DEPENDENCY_DIRECTORY_NAMES: Final = frozenset(
    {
        "bower_components",
        "DerivedData",
        "node_modules",
        "Pods",
        "site-packages",
        "vendor",
        "venv",
        "__pycache__",
    }
)


class ExclusionReason(StrEnum):
    HIDDEN = "hidden_path"
    MACOS_METADATA = "macos_metadata"
    LOCK_FILE = "lock_file"
    EDITOR_ARTIFACT = "editor_artifact"
    PARTIAL_DOWNLOAD = "partial_download"
    INSIDE_PACKAGE = "inside_package"
    INSIDE_DEPENDENCY_DIRECTORY = "inside_dependency_directory"
    NOT_DOWNLOADED = "not_downloaded"
    SYMLINK = "symlink"
    NOT_REGULAR_FILE = "not_regular_file"
    OUTSIDE_ROOT = "outside_root"
    MISSING = "missing"
    EXTENSION_NOT_ALLOWED = "extension_not_allowed"
    UNSUPPORTED_EXTENSION = "unsupported_extension"
    TOO_LARGE = "file_too_large"
    EMPTY_FILE = "empty_file"


@dataclass(frozen=True, slots=True)
class IngestionDecision:
    accepted: bool
    reason: ExclusionReason | None = None

    @classmethod
    def accept(cls) -> IngestionDecision:
        return cls(accepted=True)

    @classmethod
    def reject(cls, reason: ExclusionReason) -> IngestionDecision:
        return cls(accepted=False, reason=reason)


@dataclass(frozen=True, slots=True)
class EffectiveLimits:
    """Per-root limits, inherited from global settings unless overridden."""

    extensions: frozenset[str]
    max_file_bytes: int


def effective_limits(root: WatchRoot, settings: Settings) -> EffectiveLimits:
    extensions = root.extensions if root.extensions is not None else settings.extensions
    max_bytes = (
        root.max_file_bytes
        if root.max_file_bytes is not None
        else settings.max_file_bytes
    )
    return EffectiveLimits(
        extensions=frozenset(normalize_extension(x) for x in extensions),
        max_file_bytes=max_bytes,
    )


class IngestionPolicy:
    """Decides whether one path may be indexed for one root."""

    def __init__(self, supported_extensions: frozenset[str]) -> None:
        self._supported = frozenset(
            normalize_extension(x) for x in supported_extensions
        )

    def evaluate(
        self,
        path: Path,
        stat: FileStat | None,
        root: WatchRoot,
        settings: Settings,
    ) -> IngestionDecision:
        root_path = Path(root.canonical_path)
        if not is_within(path, root_path):
            return IngestionDecision.reject(ExclusionReason.OUTSIDE_ROOT)

        name_decision = self._evaluate_name(path, root_path)
        if not name_decision.accepted:
            return name_decision

        limits = effective_limits(root, settings)
        extension = path.suffix.lower()
        if not extension:
            return IngestionDecision.reject(ExclusionReason.EXTENSION_NOT_ALLOWED)
        try:
            normalized = normalize_extension(extension)
        except ValueError:
            return IngestionDecision.reject(ExclusionReason.EXTENSION_NOT_ALLOWED)
        if normalized not in limits.extensions:
            return IngestionDecision.reject(ExclusionReason.EXTENSION_NOT_ALLOWED)
        if normalized not in self._supported:
            return IngestionDecision.reject(ExclusionReason.UNSUPPORTED_EXTENSION)

        if stat is None:
            return IngestionDecision.reject(ExclusionReason.MISSING)
        if stat.is_symlink:
            return IngestionDecision.reject(ExclusionReason.SYMLINK)
        if not stat.is_regular_file:
            return IngestionDecision.reject(ExclusionReason.NOT_REGULAR_FILE)
        if stat.is_dataless:
            # Opening this file would make the operating system fetch it from a
            # remote server. Indexing must never cause that: it would contradict
            # the locality guarantee and silently consume the user's disk and
            # bandwidth. The file becomes eligible once it is downloaded and a
            # later reconciliation pass sees real content.
            return IngestionDecision.reject(ExclusionReason.NOT_DOWNLOADED)
        if stat.byte_size == 0:
            return IngestionDecision.reject(ExclusionReason.EMPTY_FILE)
        if stat.byte_size > limits.max_file_bytes:
            return IngestionDecision.reject(ExclusionReason.TOO_LARGE)
        return IngestionDecision.accept()

    def _evaluate_name(self, path: Path, root_path: Path) -> IngestionDecision:
        name = path.name
        if name in _MACOS_METADATA_NAMES or name.startswith(_MACOS_METADATA_PREFIXES):
            return IngestionDecision.reject(ExclusionReason.MACOS_METADATA)
        if name.startswith(_LOCK_PREFIXES):
            return IngestionDecision.reject(ExclusionReason.LOCK_FILE)
        if name.startswith(_EDITOR_PREFIXES) or name.endswith(_EDITOR_SUFFIXES):
            return IngestionDecision.reject(ExclusionReason.EDITOR_ARTIFACT)
        if name.lower().endswith(_PARTIAL_DOWNLOAD_SUFFIXES):
            return IngestionDecision.reject(ExclusionReason.PARTIAL_DOWNLOAD)
        if name.startswith("."):
            return IngestionDecision.reject(ExclusionReason.HIDDEN)

        # Walk the ancestors between the file and its approved root. The root
        # itself is exempt: the user may legitimately approve a hidden folder.
        try:
            relative_parents = path.parent.relative_to(root_path).parts
        except ValueError:
            return IngestionDecision.reject(ExclusionReason.OUTSIDE_ROOT)
        for part in relative_parents:
            if part.startswith("."):
                return IngestionDecision.reject(ExclusionReason.HIDDEN)
            if part in _MACOS_METADATA_NAMES or part == "__MACOSX":
                return IngestionDecision.reject(ExclusionReason.MACOS_METADATA)
            if part.lower().endswith(_PACKAGE_SUFFIXES):
                return IngestionDecision.reject(ExclusionReason.INSIDE_PACKAGE)
            if part in _DEPENDENCY_DIRECTORY_NAMES:
                return IngestionDecision.reject(
                    ExclusionReason.INSIDE_DEPENDENCY_DIRECTORY
                )
        return IngestionDecision.accept()
