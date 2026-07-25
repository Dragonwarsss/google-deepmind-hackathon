"""Path containment at the trust boundary.

These are the checks that stand between a caller-supplied identifier and the
filesystem, so each escape technique gets its own case.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from local_knowledge.application.security import (
    canonical_directory,
    canonical_file,
    is_within,
    roots_overlap,
)
from local_knowledge.domain.errors import PathSecurityError
from local_knowledge.domain.models import WatchRoot


def make_root(path: Path) -> WatchRoot:
    return WatchRoot(
        root_id="root-1",
        canonical_path=str(path),
        display_path="~/approved",
        approved_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


class TestIsWithin:
    def test_a_nested_file_is_contained(self) -> None:
        assert is_within(Path("/a/b/c.md"), Path("/a/b"))

    def test_the_root_itself_is_contained(self) -> None:
        assert is_within(Path("/a/b"), Path("/a/b"))

    def test_a_sibling_directory_is_not_contained(self) -> None:
        assert not is_within(Path("/a/bc/d.md"), Path("/a/b"))

    def test_a_parent_is_not_contained(self) -> None:
        assert not is_within(Path("/a"), Path("/a/b"))

    def test_a_prefix_match_is_not_containment(self) -> None:
        # "/approved-elsewhere" starts with "/approved" as a string but is a
        # different directory.
        assert not is_within(Path("/approved-elsewhere/x.md"), Path("/approved"))


class TestRootsOverlap:
    def test_a_child_overlaps_its_parent(self) -> None:
        assert roots_overlap(Path("/a/b"), Path("/a"))

    def test_a_parent_overlaps_its_child(self) -> None:
        assert roots_overlap(Path("/a"), Path("/a/b"))

    def test_siblings_do_not_overlap(self) -> None:
        assert not roots_overlap(Path("/a/b"), Path("/a/c"))


class TestCanonicalDirectory:
    def test_a_real_directory_resolves(self, tmp_path: Path) -> None:
        target = tmp_path / "docs"
        target.mkdir()
        assert canonical_directory(target) == target.resolve()

    def test_a_missing_directory_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(PathSecurityError, match="unavailable"):
            canonical_directory(tmp_path / "absent")

    def test_a_file_is_not_a_directory(self, tmp_path: Path) -> None:
        target = tmp_path / "notes.md"
        target.write_text("hello", encoding="utf-8")
        with pytest.raises(PathSecurityError, match="not a directory"):
            canonical_directory(target)

    def test_a_symlinked_directory_is_rejected(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        real.mkdir()
        link = tmp_path / "link"
        link.symlink_to(real, target_is_directory=True)
        with pytest.raises(PathSecurityError, match="Symbolic-link roots"):
            canonical_directory(link)


class TestCanonicalFile:
    def test_a_contained_regular_file_resolves(self, tmp_path: Path) -> None:
        root_dir = tmp_path / "approved"
        root_dir.mkdir()
        target = root_dir / "notes.md"
        target.write_text("hello", encoding="utf-8")
        assert canonical_file(target, make_root(root_dir)) == target.resolve()

    def test_traversal_out_of_the_root_is_rejected(self, tmp_path: Path) -> None:
        root_dir = tmp_path / "approved"
        root_dir.mkdir()
        outside = tmp_path / "secret.md"
        outside.write_text("private", encoding="utf-8")
        escaping = root_dir / ".." / "secret.md"
        with pytest.raises(PathSecurityError, match="outside its approved root"):
            canonical_file(escaping, make_root(root_dir))

    def test_a_symlink_inside_the_root_is_rejected(self, tmp_path: Path) -> None:
        root_dir = tmp_path / "approved"
        root_dir.mkdir()
        outside = tmp_path / "secret.md"
        outside.write_text("private", encoding="utf-8")
        link = root_dir / "innocent.md"
        link.symlink_to(outside)
        # Rejected as a symlink before its target is even considered.
        with pytest.raises(PathSecurityError, match="Symbolic-link files"):
            canonical_file(link, make_root(root_dir))

    def test_a_symlink_that_stays_inside_the_root_is_still_rejected(
        self, tmp_path: Path
    ) -> None:
        root_dir = tmp_path / "approved"
        root_dir.mkdir()
        real = root_dir / "real.md"
        real.write_text("content", encoding="utf-8")
        link = root_dir / "alias.md"
        link.symlink_to(real)
        with pytest.raises(PathSecurityError, match="Symbolic-link files"):
            canonical_file(link, make_root(root_dir))

    def test_a_missing_file_is_rejected(self, tmp_path: Path) -> None:
        root_dir = tmp_path / "approved"
        root_dir.mkdir()
        with pytest.raises(PathSecurityError, match="unavailable"):
            canonical_file(root_dir / "gone.md", make_root(root_dir))

    def test_a_directory_is_not_a_regular_file(self, tmp_path: Path) -> None:
        root_dir = tmp_path / "approved"
        nested = root_dir / "nested"
        nested.mkdir(parents=True)
        with pytest.raises(PathSecurityError, match="not a regular file"):
            canonical_file(nested, make_root(root_dir))

    @pytest.mark.skipif(
        not hasattr(os, "mkfifo"), reason="named pipes are unavailable here"
    )
    def test_a_named_pipe_is_not_a_regular_file(self, tmp_path: Path) -> None:
        root_dir = tmp_path / "approved"
        root_dir.mkdir()
        pipe = root_dir / "pipe.md"
        os.mkfifo(pipe)
        with pytest.raises(PathSecurityError, match="not a regular file"):
            canonical_file(pipe, make_root(root_dir))
