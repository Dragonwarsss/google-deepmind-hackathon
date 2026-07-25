"""Domain invariants: identifiers, timestamps, normalization, and bounds."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from local_knowledge.domain.models import (
    EMBEDDING_DIMENSIONS,
    Chunk,
    ExtractedBlock,
    FileStat,
    SearchQuery,
    Settings,
    SourceDocument,
    SourceStatus,
    WatchEvent,
    WatchEventKind,
    WatchRoot,
    normalize_extension,
    require_utc,
)

_NOW = datetime(2026, 3, 4, 12, 30, tzinfo=UTC)


def make_source(**overrides: object) -> SourceDocument:
    defaults: dict[str, object] = {
        "source_id": "source-1",
        "root_id": "root-1",
        "canonical_uri": "file:///tmp/report.pdf",
        "canonical_path": "/tmp/report.pdf",
        "display_name": "report.pdf",
        "mime_type": "application/pdf",
        "extension": ".pdf",
        "byte_size": 2048,
        "content_sha256": "a" * 64,
        "created_at": _NOW,
        "modified_at": _NOW,
        "indexed_at": _NOW,
        "status": SourceStatus.INDEXED,
    }
    defaults.update(overrides)
    return SourceDocument(**defaults)  # type: ignore[arg-type]


class TestExtensionNormalization:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("PDF", ".pdf"), (".MD", ".md"), ("  .TxT  ", ".txt"), ("pptx", ".pptx")],
    )
    def test_normalizes_case_and_leading_dot(self, raw: str, expected: str) -> None:
        assert normalize_extension(raw) == expected

    @pytest.mark.parametrize("raw", ["", "   ", "a/b", "a\\b", ".x" * 20])
    def test_rejects_unsafe_or_oversized_values(self, raw: str) -> None:
        with pytest.raises(ValueError):
            normalize_extension(raw)


class TestTimestamps:
    def test_naive_datetimes_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            require_utc(datetime(2026, 1, 1), "created_at")

    def test_other_zones_convert_to_utc(self) -> None:
        moment = datetime(2026, 1, 1, 9, tzinfo=timezone(timedelta(hours=2)))
        converted = require_utc(moment, "created_at")
        assert converted.tzinfo is UTC
        assert converted.hour == 7

    def test_source_document_normalizes_every_timestamp(self) -> None:
        local = datetime(2026, 1, 1, 9, tzinfo=timezone(timedelta(hours=-5)))
        source = make_source(created_at=local, modified_at=local, indexed_at=local)
        assert source.created_at.tzinfo is UTC
        assert source.modified_at.tzinfo is UTC
        assert source.indexed_at.tzinfo is UTC


class TestSourceDocument:
    def test_extension_is_normalized(self) -> None:
        assert make_source(extension="PDF").extension == ".pdf"

    def test_content_hash_must_be_a_sha256_digest(self) -> None:
        with pytest.raises(ValueError, match="SHA-256"):
            make_source(content_sha256="deadbeef")

    def test_negative_size_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="byte_size"):
            make_source(byte_size=-1)


class TestSettings:
    def test_extensions_are_deduplicated_and_sorted(self) -> None:
        settings = Settings(extensions=("PDF", ".pdf", "md", ".MD", "txt"))
        assert settings.extensions == (".md", ".pdf", ".txt")

    def test_at_least_one_extension_is_required(self) -> None:
        with pytest.raises(ValueError, match="At least one extension"):
            Settings(extensions=())

    def test_max_file_bytes_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="max_file_bytes"):
            Settings(max_file_bytes=0)


class TestWatchRoot:
    def test_root_extension_override_is_normalized(self) -> None:
        root = WatchRoot(
            root_id="r",
            canonical_path="/tmp/docs",
            display_path="~/docs",
            approved_at=_NOW,
            extensions=("PDF", "pdf", ".md"),
        )
        assert root.extensions == (".md", ".pdf")

    def test_inherits_limits_when_not_overridden(self) -> None:
        root = WatchRoot(
            root_id="r",
            canonical_path="/tmp/docs",
            display_path="~/docs",
            approved_at=_NOW,
        )
        assert root.extensions is None
        assert root.max_file_bytes is None


class TestSearchQuery:
    def test_text_is_trimmed(self) -> None:
        assert SearchQuery(text="  invoices  ").text == "invoices"

    @pytest.mark.parametrize("text", ["", "   ", "\n\t"])
    def test_empty_text_is_rejected(self, text: str) -> None:
        with pytest.raises(ValueError, match="cannot be empty"):
            SearchQuery(text=text)

    def test_limit_defaults_to_ten(self) -> None:
        assert SearchQuery(text="x").limit == 10

    @pytest.mark.parametrize("limit", [0, -1, 51, 1000])
    def test_limit_is_capped_at_fifty(self, limit: int) -> None:
        with pytest.raises(ValueError, match="between 1 and 50"):
            SearchQuery(text="x", limit=limit)

    def test_date_filters_must_be_timezone_aware(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            SearchQuery(text="x", modified_after=datetime(2026, 1, 1))


class TestChunk:
    def _chunk(self, **overrides: object) -> Chunk:
        defaults: dict[str, object] = {
            "chunk_id": "c" * 64,
            "source_id": "source-1",
            "ordinal": 0,
            "text": "Some indexable text.",
            "token_count": 4,
        }
        defaults.update(overrides)
        return Chunk(**defaults)  # type: ignore[arg-type]

    def test_blank_text_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="cannot be empty"):
            self._chunk(text="   ")

    def test_ordinal_must_be_zero_based(self) -> None:
        with pytest.raises(ValueError, match="ordinal"):
            self._chunk(ordinal=-1)

    def test_embedding_width_is_enforced(self) -> None:
        with pytest.raises(ValueError, match="768 embedding dimensions"):
            self._chunk(embedding=(0.1, 0.2))

    def test_with_embedding_preserves_every_other_field(self) -> None:
        original = self._chunk(
            heading="Intro", page_start=2, page_end=3, char_start=10, char_end=90
        )
        vector = tuple(0.001 for _ in range(EMBEDDING_DIMENSIONS))
        updated = original.with_embedding(vector)
        assert updated.embedding == vector
        assert updated.heading == "Intro"
        assert (updated.page_start, updated.page_end) == (2, 3)
        assert (updated.char_start, updated.char_end) == (10, 90)
        assert original.embedding == ()


class TestExtractedBlock:
    def test_page_and_slide_numbers_are_one_based(self) -> None:
        with pytest.raises(ValueError, match="one-based"):
            ExtractedBlock(text="x", page_number=0)
        with pytest.raises(ValueError, match="one-based"):
            ExtractedBlock(text="x", slide_number=0)

    def test_single_line_whitespace_is_collapsed(self) -> None:
        assert ExtractedBlock(text="  a   b  ").text == "a b"

    def test_multiline_structure_is_preserved(self) -> None:
        assert ExtractedBlock(text="- one\n- two\n").text == "- one\n- two"


class TestFileStat:
    def _stat(self, size: int, minute: int) -> FileStat:
        moment = datetime(2026, 1, 1, 12, minute, tzinfo=UTC)
        return FileStat(
            byte_size=size,
            modified_at=moment,
            created_at=moment,
            is_regular_file=True,
            is_symlink=False,
        )

    def test_identical_samples_match(self) -> None:
        assert self._stat(10, 0).matches(self._stat(10, 0))

    def test_a_growing_file_does_not_match(self) -> None:
        assert not self._stat(10, 0).matches(self._stat(20, 0))

    def test_a_rewritten_file_does_not_match(self) -> None:
        assert not self._stat(10, 0).matches(self._stat(10, 5))


class TestWatchEvent:
    def test_move_requires_a_previous_path(self) -> None:
        with pytest.raises(ValueError, match="previous path"):
            WatchEvent(kind=WatchEventKind.MOVED, path="/tmp/new.md")

    def test_path_is_required(self) -> None:
        with pytest.raises(ValueError, match="require a path"):
            WatchEvent(kind=WatchEventKind.CREATED, path="")
