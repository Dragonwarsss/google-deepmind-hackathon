"""Plain-text and Markdown extraction: encodings, structure, and limits."""

from __future__ import annotations

from pathlib import Path

import pytest

from local_knowledge.adapters.extractors.text import TextExtractor, decode_bytes
from local_knowledge.domain.errors import ExtractionLimitError, UnsupportedSourceError
from local_knowledge.domain.models import ExtractionLimits
from tests.fixtures.builders import (
    MARKDOWN_SAMPLE,
    UNICODE_SAMPLE,
    write_markdown,
    write_text_file,
)


@pytest.fixture
def extractor() -> TextExtractor:
    return TextExtractor(ExtractionLimits(max_file_bytes=1024 * 1024))


class TestDecoding:
    def test_plain_utf8_decodes(self) -> None:
        assert decode_bytes("héllo".encode()) == "héllo"

    def test_a_utf8_bom_is_stripped(self) -> None:
        assert decode_bytes(b"\xef\xbb\xbfhello") == "hello"

    def test_utf16_is_detected_by_its_bom(self) -> None:
        assert decode_bytes("héllo".encode("utf-16")) == "héllo"

    def test_utf32_is_detected_by_its_bom(self) -> None:
        assert decode_bytes("héllo".encode("utf-32")) == "héllo"

    @pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be"])
    def test_bom_less_utf16_is_detected_structurally(self, encoding: str) -> None:
        assert decode_bytes("hello world".encode(encoding)) == "hello world"

    def test_binary_content_is_rejected_rather_than_indexed_as_mojibake(self) -> None:
        with pytest.raises(UnsupportedSourceError, match="not readable as text"):
            decode_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x01\x02")

    def test_undecodable_bytes_fall_back_without_raising(self) -> None:
        # Invalid UTF-8 must still produce text: an encoding accident should not
        # make a file permanently unindexable.
        assert decode_bytes(b"caf\xe9 latte") == "café latte"

    def test_decoding_is_deterministic(self) -> None:
        payload = b"\xff\xfe" + "abc".encode("utf-16-le")
        assert decode_bytes(payload) == decode_bytes(payload)


class TestPlainText:
    def test_paragraphs_split_on_blank_lines(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_text_file(
            tmp_path / "notes.txt", "First paragraph.\n\nSecond paragraph.\n"
        )
        blocks = extractor.extract(path)
        assert [block.text for block in blocks] == [
            "First paragraph.",
            "Second paragraph.",
        ]

    def test_character_spans_are_recorded(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_text_file(tmp_path / "notes.txt", "Alpha.\n\nBeta.\n")
        blocks = extractor.extract(path)
        assert blocks[0].char_start == 0
        assert blocks[1].char_start is not None
        assert blocks[1].char_start > blocks[0].char_start

    def test_an_empty_file_yields_no_blocks(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        assert extractor.extract(write_text_file(tmp_path / "empty.txt", "")) == ()

    def test_a_whitespace_only_file_yields_no_blocks(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_text_file(tmp_path / "blank.txt", "   \n\n\t\n")
        assert extractor.extract(path) == ()

    def test_unicode_survives_extraction(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_text_file(tmp_path / "unicode.txt", UNICODE_SAMPLE)
        joined = " ".join(block.text for block in extractor.extract(path))
        assert "café" in joined
        assert "日本語" in joined
        assert "🌍" in joined

    def test_crlf_line_endings_are_normalized(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_text_file(tmp_path / "windows.txt", "One.\r\n\r\nTwo.\r\n")
        assert [block.text for block in extractor.extract(path)] == ["One.", "Two."]


class TestMarkdown:
    def test_the_heading_hierarchy_becomes_section_context(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_markdown(tmp_path / "guide.md", MARKDOWN_SAMPLE)
        blocks = extractor.extract(path)
        headings = {block.heading for block in blocks if block.heading}
        assert "Deployment guide" in headings
        assert "Deployment guide > Prerequisites" in headings
        assert "Deployment guide > Running the migration" in headings

    def test_a_deeper_heading_nests_and_a_sibling_replaces(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        content = "# A\n\ntext a\n\n## B\n\ntext b\n\n## C\n\ntext c\n"
        blocks = extractor.extract(write_markdown(tmp_path / "n.md", content))
        by_text = {block.text: block.heading for block in blocks}
        assert by_text["text a"] == "A"
        assert by_text["text b"] == "A > B"
        assert by_text["text c"] == "A > C"

    def test_a_code_fence_is_one_atomic_block(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_markdown(tmp_path / "guide.md", MARKDOWN_SAMPLE)
        fenced = [block for block in extractor.extract(path) if "```" in block.text]
        assert len(fenced) == 1
        assert "lks migrate --dry-run" in fenced[0].text
        assert 'echo "done"' in fenced[0].text

    def test_a_blank_line_inside_a_fence_does_not_split_it(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        content = "# T\n\n```py\nfirst = 1\n\nsecond = 2\n```\n"
        blocks = extractor.extract(write_markdown(tmp_path / "c.md", content))
        fenced = [block for block in blocks if "```" in block.text]
        assert len(fenced) == 1
        assert "first = 1" in fenced[0].text
        assert "second = 2" in fenced[0].text

    def test_a_list_is_one_block(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_markdown(tmp_path / "guide.md", MARKDOWN_SAMPLE)
        lists = [
            block
            for block in extractor.extract(path)
            if "A provisioned cluster" in block.text
        ]
        assert len(lists) == 1
        assert "Credentials in the keychain" in lists[0].text
        assert "The migration bundle" in lists[0].text

    def test_a_setext_heading_is_recognized(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_markdown(tmp_path / "guide.md", MARKDOWN_SAMPLE)
        blocks = extractor.extract(path)
        matching = [
            block for block in blocks if block.text == "Content under a setext heading."
        ]
        assert matching
        assert matching[0].heading == "Setext heading"

    def test_headings_alone_produce_no_content_blocks(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = write_markdown(tmp_path / "toc.md", "# One\n\n## Two\n\n### Three\n")
        assert extractor.extract(path) == ()

    def test_an_ordered_list_is_grouped(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        content = "1. first step\n2. second step\n3. third step\n"
        blocks = extractor.extract(write_markdown(tmp_path / "ol.md", content))
        assert len(blocks) == 1
        assert "third step" in blocks[0].text


class TestLimits:
    def test_an_oversized_file_is_rejected(self, tmp_path: Path) -> None:
        extractor = TextExtractor(ExtractionLimits(max_file_bytes=64))
        path = write_text_file(tmp_path / "big.txt", "x" * 500)
        with pytest.raises(ExtractionLimitError, match="size limit"):
            extractor.extract(path)

    def test_oversized_decoded_text_is_rejected(self, tmp_path: Path) -> None:
        extractor = TextExtractor(
            ExtractionLimits(max_file_bytes=10_000, max_decoded_characters=32)
        )
        path = write_text_file(tmp_path / "big.txt", "y" * 500)
        with pytest.raises(ExtractionLimitError, match="parser limit"):
            extractor.extract(path)

    def test_the_block_limit_bounds_a_pathological_document(
        self, tmp_path: Path
    ) -> None:
        extractor = TextExtractor(
            ExtractionLimits(max_file_bytes=1_000_000, max_blocks=5)
        )
        path = write_text_file(tmp_path / "many.txt", "para\n\n" * 50)
        with pytest.raises(ExtractionLimitError, match="block limit"):
            extractor.extract(path)


class TestRegistration:
    def test_it_claims_both_text_formats(self, extractor: TextExtractor) -> None:
        assert extractor.extensions == frozenset({".txt", ".md"})
