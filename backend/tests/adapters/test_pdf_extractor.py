"""PDF extraction: reading order, page metadata, limits, and the OCR boundary."""

from __future__ import annotations

from pathlib import Path

import pytest

from local_knowledge.adapters.extractors.pdf import PdfExtractor
from local_knowledge.domain.errors import (
    ExtractionLimitError,
    ImageOnlyDocumentError,
    UnsupportedSourceError,
)
from local_knowledge.domain.models import ExtractionLimits
from tests.fixtures.builders import build_image_only_pdf, build_pdf


@pytest.fixture
def extractor() -> PdfExtractor:
    return PdfExtractor(ExtractionLimits(max_file_bytes=4 * 1024 * 1024))


class TestExtraction:
    def test_text_is_extracted_with_page_numbers(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        path = build_pdf(
            tmp_path / "report.pdf",
            [["Quarterly revenue summary."], ["Regional breakdown follows."]],
        )
        blocks = extractor.extract(path)
        assert blocks
        assert {block.page_number for block in blocks} == {1, 2}
        joined = " ".join(block.text for block in blocks)
        assert "Quarterly revenue" in joined
        assert "Regional breakdown" in joined

    def test_pages_are_returned_in_reading_order(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        path = build_pdf(
            tmp_path / "ordered.pdf",
            [["Page one alpha."], ["Page two beta."], ["Page three gamma."]],
        )
        pages = [
            block.page_number
            for block in extractor.extract(path)
            if block.page_number is not None
        ]
        assert pages == sorted(pages)

    def test_blocks_on_one_page_follow_top_to_bottom_order(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        path = build_pdf(
            tmp_path / "layout.pdf",
            [["Alpha heading text.", "Beta body text.", "Gamma closing text."]],
        )
        joined = " ".join(block.text for block in extractor.extract(path))
        assert joined.index("Alpha") < joined.index("Beta") < joined.index("Gamma")

    def test_extraction_is_deterministic(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        path = build_pdf(
            tmp_path / "stable.pdf", [["First paragraph."], ["Second paragraph."]]
        )
        assert extractor.extract(path) == extractor.extract(path)

    def test_unicode_text_survives(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        path = build_pdf(tmp_path / "unicode.pdf", [["Le café était fermé."]])
        joined = " ".join(block.text for block in extractor.extract(path))
        assert "café" in joined


class TestEmptyAndImageOnly:
    def test_a_blank_page_yields_no_blocks(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        assert extractor.extract(build_pdf(tmp_path / "blank.pdf", [[]])) == ()

    def test_an_image_only_pdf_reports_a_typed_diagnostic_instead_of_ocr(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        path = build_image_only_pdf(tmp_path / "scan.pdf")
        with pytest.raises(ImageOnlyDocumentError) as caught:
            extractor.extract(path)
        assert caught.value.code == "image_only_document"
        assert "not available yet" in caught.value.public_message


class TestMalformedInput:
    def test_a_non_pdf_file_is_rejected(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        path = tmp_path / "fake.pdf"
        path.write_bytes(b"this is definitely not a PDF document")
        with pytest.raises(UnsupportedSourceError, match="could not be opened"):
            extractor.extract(path)

    def test_a_truncated_pdf_is_rejected(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        source = build_pdf(tmp_path / "whole.pdf", [["Some content here."]])
        truncated = tmp_path / "truncated.pdf"
        truncated.write_bytes(source.read_bytes()[:80])
        with pytest.raises(UnsupportedSourceError):
            extractor.extract(truncated)

    def test_an_empty_file_is_rejected(
        self, extractor: PdfExtractor, tmp_path: Path
    ) -> None:
        path = tmp_path / "zero.pdf"
        path.write_bytes(b"")
        with pytest.raises(UnsupportedSourceError):
            extractor.extract(path)


class TestLimits:
    def test_an_oversized_file_is_rejected_before_parsing(self, tmp_path: Path) -> None:
        path = build_pdf(tmp_path / "big.pdf", [["Content."] * 5])
        extractor = PdfExtractor(ExtractionLimits(max_file_bytes=100))
        with pytest.raises(ExtractionLimitError, match="size limit"):
            extractor.extract(path)

    def test_the_page_limit_is_enforced(self, tmp_path: Path) -> None:
        path = build_pdf(tmp_path / "many.pdf", [["Page content."] for _ in range(6)])
        extractor = PdfExtractor(
            ExtractionLimits(max_file_bytes=4 * 1024 * 1024, max_pages=3)
        )
        with pytest.raises(ExtractionLimitError, match="page limit"):
            extractor.extract(path)

    def test_the_block_limit_is_enforced(self, tmp_path: Path) -> None:
        path = build_pdf(
            tmp_path / "blocks.pdf",
            [[f"Paragraph {index} of this page." for index in range(5)]] * 4,
        )
        extractor = PdfExtractor(
            ExtractionLimits(max_file_bytes=4 * 1024 * 1024, max_blocks=2)
        )
        with pytest.raises(ExtractionLimitError, match="block limit"):
            extractor.extract(path)

    def test_the_time_limit_is_enforced(self, tmp_path: Path) -> None:
        path = build_pdf(tmp_path / "slow.pdf", [["Content."] for _ in range(4)])
        extractor = PdfExtractor(
            ExtractionLimits(max_file_bytes=4 * 1024 * 1024, max_seconds=0.000_001)
        )
        with pytest.raises(ExtractionLimitError, match="time limit"):
            extractor.extract(path)


class TestRegistration:
    def test_it_claims_only_pdf(self, extractor: PdfExtractor) -> None:
        assert extractor.extensions == frozenset({".pdf"})
