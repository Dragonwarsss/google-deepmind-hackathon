"""The read-only filesystem gateway."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC
from pathlib import Path

import pytest

from local_knowledge.adapters.filesystem.local import (
    SF_DATALESS,
    LocalFileSystemGateway,
)
from local_knowledge.domain.errors import ExtractionLimitError, PathSecurityError


@pytest.fixture
def gateway() -> LocalFileSystemGateway:
    return LocalFileSystemGateway()


class TestWalking:
    def test_files_are_returned_in_deterministic_order(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        for name in ["c.md", "a.md", "b.md"]:
            (tmp_path / name).write_text("x", encoding="utf-8")
        first = [path.name for path in gateway.walk_files(tmp_path)]
        second = [path.name for path in gateway.walk_files(tmp_path)]
        assert first == ["a.md", "b.md", "c.md"]
        assert first == second

    def test_nested_directories_are_traversed(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        nested = tmp_path / "one" / "two"
        nested.mkdir(parents=True)
        (nested / "deep.md").write_text("x", encoding="utf-8")
        assert [p.name for p in gateway.walk_files(tmp_path)] == ["deep.md"]

    def test_hidden_directories_are_pruned(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        hidden = tmp_path / ".git"
        hidden.mkdir()
        (hidden / "config.md").write_text("x", encoding="utf-8")
        (tmp_path / "visible.md").write_text("x", encoding="utf-8")
        assert [p.name for p in gateway.walk_files(tmp_path)] == ["visible.md"]

    def test_symlinked_directories_are_not_followed(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        real = tmp_path / "outside"
        real.mkdir()
        (real / "secret.md").write_text("private", encoding="utf-8")
        root = tmp_path / "root"
        root.mkdir()
        (root / "link").symlink_to(real, target_is_directory=True)
        (root / "own.md").write_text("x", encoding="utf-8")
        assert [p.name for p in gateway.walk_files(root)] == ["own.md"]

    def test_a_symlink_loop_terminates(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        root = tmp_path / "root"
        root.mkdir()
        (root / "loop").symlink_to(root, target_is_directory=True)
        (root / "file.md").write_text("x", encoding="utf-8")
        assert [p.name for p in gateway.walk_files(root)] == ["file.md"]


class TestStat:
    def test_a_regular_file_is_described(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        target = tmp_path / "notes.md"
        target.write_text("hello", encoding="utf-8")
        result = gateway.stat(target)
        assert result is not None
        assert result.byte_size == 5
        assert result.is_regular_file is True
        assert result.is_symlink is False
        assert result.modified_at.tzinfo is UTC
        assert result.created_at.tzinfo is UTC

    def test_a_missing_file_returns_none(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        assert gateway.stat(tmp_path / "absent.md") is None

    def test_a_symlink_is_reported_without_following_it(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        target = tmp_path / "real.md"
        target.write_text("content here", encoding="utf-8")
        link = tmp_path / "link.md"
        link.symlink_to(target)
        result = gateway.stat(link)
        assert result is not None
        assert result.is_symlink is True
        assert result.is_regular_file is False

    def test_a_directory_is_not_a_regular_file(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        result = gateway.stat(tmp_path)
        assert result is not None
        assert result.is_regular_file is False

    @pytest.mark.skipif(
        not hasattr(os, "mkfifo"), reason="named pipes are unavailable here"
    )
    def test_a_named_pipe_is_not_a_regular_file(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        pipe = tmp_path / "pipe"
        os.mkfifo(pipe)
        result = gateway.stat(pipe)
        assert result is not None
        assert result.is_regular_file is False


class TestHashing:
    def test_the_digest_matches_the_file_contents(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        payload = b"some indexable content"
        target = tmp_path / "notes.md"
        target.write_bytes(payload)
        assert gateway.sha256(target, 1024) == hashlib.sha256(payload).hexdigest()

    def test_hashing_is_stable_across_calls(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        target = tmp_path / "notes.md"
        target.write_bytes(b"x" * 5000)
        assert gateway.sha256(target, 10_000) == gateway.sha256(target, 10_000)

    def test_a_large_file_is_hashed_in_streamed_blocks(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        payload = os.urandom(3 * 1024 * 1024)
        target = tmp_path / "large.pdf"
        target.write_bytes(payload)
        assert (
            gateway.sha256(target, 8 * 1024 * 1024)
            == hashlib.sha256(payload).hexdigest()
        )

    def test_exceeding_the_byte_limit_is_rejected(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        target = tmp_path / "big.pdf"
        target.write_bytes(b"y" * 4096)
        with pytest.raises(ExtractionLimitError, match="size limit"):
            gateway.sha256(target, 100)

    def test_an_unreadable_file_raises_a_typed_error(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        with pytest.raises(PathSecurityError, match="could not be read"):
            gateway.sha256(tmp_path / "absent.md", 1024)

    def test_an_empty_file_hashes_to_the_empty_digest(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        target = tmp_path / "empty.txt"
        target.write_bytes(b"")
        assert gateway.sha256(target, 1024) == hashlib.sha256(b"").hexdigest()


class TestMimeTypes:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("a.pdf", "application/pdf"),
            ("a.txt", "text/plain"),
            ("a.md", "text/markdown"),
            (
                "a.pptx",
                "application/vnd.openxmlformats-officedocument"
                ".presentationml.presentation",
            ),
        ],
    )
    def test_supported_types_are_resolved_consistently(
        self, gateway: LocalFileSystemGateway, name: str, expected: str
    ) -> None:
        assert gateway.guess_mime_type(Path(name)) == expected

    def test_case_is_ignored(self, gateway: LocalFileSystemGateway) -> None:
        assert gateway.guess_mime_type(Path("REPORT.PDF")) == "application/pdf"

    def test_an_unknown_extension_falls_back_to_a_generic_type(
        self, gateway: LocalFileSystemGateway
    ) -> None:
        assert gateway.guess_mime_type(Path("a.unknownext")) == (
            "application/octet-stream"
        )


class TestCloudPlaceholderDetection:
    """Decode the macOS SF_DATALESS flag so ingestion can skip evicted files."""

    def test_an_ordinary_file_is_not_dataless(
        self, gateway: LocalFileSystemGateway, tmp_path: Path
    ) -> None:
        target = tmp_path / "notes.md"
        target.write_text("content", encoding="utf-8")
        result = gateway.stat(target)
        assert result is not None
        assert result.is_dataless is False

    def test_the_dataless_flag_is_decoded(
        self,
        gateway: LocalFileSystemGateway,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Evicting a real file would modify the user's cloud storage, so the flag is
        # injected instead. What matters is that the bit is read, not how it got set.
        target = tmp_path / "evicted.pdf"
        target.write_text("placeholder", encoding="utf-8")
        genuine = target.lstat()

        class DatalessStat:
            st_mode = genuine.st_mode
            st_size = genuine.st_size
            st_mtime = genuine.st_mtime
            st_birthtime = genuine.st_mtime
            st_flags = SF_DATALESS

        monkeypatch.setattr(Path, "lstat", lambda self: DatalessStat())
        result = gateway.stat(target)
        assert result is not None
        assert result.is_dataless is True
        assert result.is_regular_file is True

    def test_an_unrelated_flag_does_not_look_dataless(
        self,
        gateway: LocalFileSystemGateway,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        target = tmp_path / "tracked.md"
        target.write_text("content", encoding="utf-8")
        genuine = target.lstat()

        class TrackedStat:
            st_mode = genuine.st_mode
            st_size = genuine.st_size
            st_mtime = genuine.st_mtime
            st_birthtime = genuine.st_mtime
            # UF_TRACKED | UF_HIDDEN, which iCloud sets routinely in this repo.
            st_flags = 0x8040

        monkeypatch.setattr(Path, "lstat", lambda self: TrackedStat())
        result = gateway.stat(target)
        assert result is not None
        assert result.is_dataless is False
