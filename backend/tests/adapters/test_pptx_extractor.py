"""PowerPoint extraction: slide order, numbering, packages, and limits."""

from __future__ import annotations

from pathlib import Path

import pytest

from local_knowledge.adapters.extractors.pptx import PptxExtractor
from local_knowledge.domain.errors import ExtractionLimitError, UnsupportedSourceError
from local_knowledge.domain.models import ExtractionLimits
from tests.fixtures.builders import (
    build_corrupt_pptx,
    build_pptx,
    build_pptx_with_title_placeholder,
    build_zip_bomb_pptx,
)


@pytest.fixture
def extractor() -> PptxExtractor:
    return PptxExtractor(ExtractionLimits(max_file_bytes=4 * 1024 * 1024))


class TestExtraction:
    def test_slides_are_numbered_from_one(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        path = build_pptx(
            tmp_path / "deck.pptx",
            [
                ("Introduction", ["Why this matters."]),
                ("Approach", ["How we will do it."]),
                ("Results", ["What we measured."]),
            ],
        )
        blocks = extractor.extract(path)
        assert blocks
        assert min(block.slide_number or 0 for block in blocks) == 1
        assert max(block.slide_number or 0 for block in blocks) == 3

    def test_slide_order_is_preserved(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        path = build_pptx(
            tmp_path / "ordered.pptx",
            [(f"Slide {index}", [f"Body {index}"]) for index in range(1, 5)],
        )
        numbers = [
            block.slide_number
            for block in extractor.extract(path)
            if block.slide_number is not None
        ]
        assert numbers == sorted(numbers)

    def test_visible_text_is_captured(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        path = build_pptx(
            tmp_path / "deck.pptx",
            [("Roadmap", ["First milestone", "Second milestone"])],
        )
        joined = " ".join(block.text for block in extractor.extract(path))
        assert "First milestone" in joined
        assert "Second milestone" in joined

    def test_the_title_placeholder_becomes_heading_context(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        path = build_pptx_with_title_placeholder(
            tmp_path / "titled.pptx", "Quarterly Review", "Revenue grew steadily."
        )
        blocks = extractor.extract(path)
        assert blocks
        assert all(block.heading == "Quarterly Review" for block in blocks)

    def test_extraction_is_deterministic(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        path = build_pptx(tmp_path / "stable.pptx", [("Title", ["Body text."])])
        assert extractor.extract(path) == extractor.extract(path)

    def test_unicode_text_survives(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        path = build_pptx(tmp_path / "unicode.pptx", [("概要", ["日本語のスライド"])])
        joined = " ".join(block.text for block in extractor.extract(path))
        assert "日本語のスライド" in joined


class TestEmptyDecks:
    def test_a_deck_with_no_slides_yields_no_blocks(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        assert extractor.extract(build_pptx(tmp_path / "empty.pptx", [])) == ()

    def test_a_slide_with_only_blank_text_yields_no_blocks(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        path = build_pptx(tmp_path / "blank.pptx", [("   ", ["  ", "\t"])])
        assert extractor.extract(path) == ()


class TestMalformedPackages:
    def test_a_corrupt_package_is_rejected(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        path = build_corrupt_pptx(tmp_path / "broken.pptx")
        with pytest.raises(UnsupportedSourceError):
            extractor.extract(path)

    def test_a_non_zip_file_is_rejected(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        path = tmp_path / "text.pptx"
        path.write_bytes(b"just some plain bytes, not a package at all")
        with pytest.raises(UnsupportedSourceError, match="not a valid package"):
            extractor.extract(path)


class TestLimits:
    def test_an_oversized_file_is_rejected_before_parsing(self, tmp_path: Path) -> None:
        path = build_pptx(tmp_path / "deck.pptx", [("Title", ["Body"])])
        extractor = PptxExtractor(ExtractionLimits(max_file_bytes=100))
        with pytest.raises(ExtractionLimitError, match="size limit"):
            extractor.extract(path)

    def test_a_declared_expansion_bomb_is_rejected_before_parsing(
        self, tmp_path: Path
    ) -> None:
        path = build_zip_bomb_pptx(
            tmp_path / "bomb.pptx", expanded_bytes=8 * 1024 * 1024
        )
        extractor = PptxExtractor(
            ExtractionLimits(
                max_file_bytes=4 * 1024 * 1024, max_expanded_bytes=1024 * 1024
            )
        )
        with pytest.raises(ExtractionLimitError, match="expands beyond"):
            extractor.extract(path)

    def test_too_many_package_parts_are_rejected(self, tmp_path: Path) -> None:
        path = build_pptx(
            tmp_path / "deck.pptx",
            [(f"Slide {index}", [f"Body {index}"]) for index in range(6)],
        )
        extractor = PptxExtractor(
            ExtractionLimits(max_file_bytes=4 * 1024 * 1024, max_archive_members=2)
        )
        with pytest.raises(ExtractionLimitError, match="too many parts"):
            extractor.extract(path)

    def test_the_block_limit_is_enforced(self, tmp_path: Path) -> None:
        path = build_pptx(
            tmp_path / "deck.pptx",
            [(f"Slide {i}", [f"Line {j}" for j in range(4)]) for i in range(4)],
        )
        extractor = PptxExtractor(
            ExtractionLimits(max_file_bytes=4 * 1024 * 1024, max_blocks=3)
        )
        with pytest.raises(ExtractionLimitError, match="block limit"):
            extractor.extract(path)


class TestSpeakerNotes:
    def test_speaker_notes_are_not_part_of_the_initial_contract(
        self, extractor: PptxExtractor, tmp_path: Path
    ) -> None:
        from pptx import Presentation

        path = tmp_path / "noted.pptx"
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = "Visible title"
        slide.placeholders[1].text_frame.text = "Visible body"
        slide.notes_slide.notes_text_frame.text = "PRIVATE speaker note"
        presentation.save(str(path))

        joined = " ".join(block.text for block in extractor.extract(path))
        assert "Visible body" in joined
        assert "PRIVATE" not in joined


class TestRegistration:
    def test_it_claims_only_pptx(self, extractor: PptxExtractor) -> None:
        assert extractor.extensions == frozenset({".pptx"})
