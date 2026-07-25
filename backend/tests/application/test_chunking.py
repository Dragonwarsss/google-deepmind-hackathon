"""Golden tests for the chunker.

Token counts come from the whitespace test counter, so these assertions pin the
chunker's packing, overlap, heading, page-range, and slide behavior rather than a
tokenizer's vocabulary. Chunk identifiers are asserted for determinism because the
whole reindexing story depends on identical bytes producing identical IDs.
"""

from __future__ import annotations

import pytest

from local_knowledge.application.chunking import SemanticChunker
from local_knowledge.domain.models import ExtractedBlock
from tests.doubles import WhitespaceTokenCounter

SOURCE_ID = "source-1"
CONTENT_HASH = "f" * 64


def words(count: int, prefix: str = "w") -> str:
    return " ".join(f"{prefix}{index}" for index in range(count))


@pytest.fixture
def chunker() -> SemanticChunker:
    return SemanticChunker(
        WhitespaceTokenCounter(), target_tokens=100, max_tokens=160, overlap_tokens=20
    )


class TestDeterminism:
    def test_identical_input_produces_identical_chunk_ids(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = (ExtractedBlock(text=words(30)), ExtractedBlock(text=words(30, "x")))
        first = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        second = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert [chunk.chunk_id for chunk in first] == [c.chunk_id for c in second]

    def test_a_different_content_hash_changes_every_id(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = (ExtractedBlock(text=words(30)),)
        original = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        changed = chunker.chunk(SOURCE_ID, "e" * 64, blocks)
        assert original[0].chunk_id != changed[0].chunk_id

    def test_a_different_source_changes_every_id(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = (ExtractedBlock(text=words(30)),)
        assert (
            chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)[0].chunk_id
            != chunker.chunk("other", CONTENT_HASH, blocks)[0].chunk_id
        )

    def test_ordinals_are_zero_based_and_contiguous(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = tuple(ExtractedBlock(text=words(60, f"p{i}")) for i in range(6))
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))


class TestPacking:
    def test_small_blocks_are_packed_together(self, chunker: SemanticChunker) -> None:
        blocks = tuple(ExtractedBlock(text=words(10, f"p{i}")) for i in range(5))
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert len(chunks) == 1
        assert chunks[0].token_count == 50

    def test_no_chunk_exceeds_the_hard_maximum(self, chunker: SemanticChunker) -> None:
        blocks = tuple(ExtractedBlock(text=words(40, f"p{i}")) for i in range(20))
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert chunks
        assert all(chunk.token_count <= 160 for chunk in chunks)

    def test_an_oversized_single_block_is_split_under_the_maximum(
        self, chunker: SemanticChunker
    ) -> None:
        chunks = chunker.chunk(
            SOURCE_ID, CONTENT_HASH, (ExtractedBlock(text=words(500)),)
        )
        assert len(chunks) > 1
        assert all(chunk.token_count <= 160 for chunk in chunks)

    def test_the_full_text_survives_splitting(self, chunker: SemanticChunker) -> None:
        original = words(500)
        chunks = chunker.chunk(
            SOURCE_ID, CONTENT_HASH, (ExtractedBlock(text=original),)
        )
        recovered = " ".join(chunk.text for chunk in chunks).split()
        # Overlap may repeat words, but no word may be lost.
        assert set(original.split()) <= set(recovered)


class TestOverlap:
    def test_consecutive_chunks_share_a_trailing_block(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = tuple(ExtractedBlock(text=words(20, f"p{i}")) for i in range(12))
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert len(chunks) >= 2
        first_words = set(chunks[0].text.split())
        second_words = set(chunks[1].text.split())
        assert first_words & second_words

    def test_zero_overlap_is_allowed(self) -> None:
        chunker = SemanticChunker(
            WhitespaceTokenCounter(),
            target_tokens=50,
            max_tokens=80,
            overlap_tokens=0,
        )
        blocks = tuple(ExtractedBlock(text=words(20, f"p{i}")) for i in range(6))
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert len(chunks) >= 2
        assert not set(chunks[0].text.split()) & set(chunks[1].text.split())

    def test_invalid_overlap_configuration_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="overlap < target <= maximum"):
            SemanticChunker(
                WhitespaceTokenCounter(),
                target_tokens=100,
                max_tokens=50,
                overlap_tokens=10,
            )


class TestHeadings:
    def test_the_active_heading_is_prefixed_to_the_chunk(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = (ExtractedBlock(text="Body text here.", heading="Chapter One"),)
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert chunks[0].text.startswith("Chapter One")
        assert chunks[0].heading == "Chapter One"

    def test_a_new_heading_starts_a_new_chunk(self, chunker: SemanticChunker) -> None:
        blocks = (
            ExtractedBlock(text=words(5, "a"), heading="First"),
            ExtractedBlock(text=words(5, "b"), heading="Second"),
        )
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert [chunk.heading for chunk in chunks] == ["First", "Second"]

    def test_a_long_section_repeats_its_heading_after_a_split(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = tuple(
            ExtractedBlock(text=words(30, f"p{i}"), heading="Deployment")
            for i in range(10)
        )
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert len(chunks) >= 2
        assert all(chunk.text.startswith("Deployment") for chunk in chunks)
        assert all(chunk.heading == "Deployment" for chunk in chunks)


class TestPageRanges:
    def test_page_start_and_end_span_the_packed_pages(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = (
            ExtractedBlock(text=words(10, "a"), page_number=3),
            ExtractedBlock(text=words(10, "b"), page_number=4),
            ExtractedBlock(text=words(10, "c"), page_number=5),
        )
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert len(chunks) == 1
        assert (chunks[0].page_start, chunks[0].page_end) == (3, 5)

    def test_character_spans_are_preserved_for_traceability(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = (
            ExtractedBlock(text=words(5, "a"), char_start=10, char_end=40),
            ExtractedBlock(text=words(5, "b"), char_start=41, char_end=90),
        )
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert (chunks[0].char_start, chunks[0].char_end) == (10, 90)


class TestSlideBoundaries:
    def test_slides_are_never_merged(self, chunker: SemanticChunker) -> None:
        blocks = (
            ExtractedBlock(text="Slide one body.", slide_number=1),
            ExtractedBlock(text="Slide two body.", slide_number=2),
            ExtractedBlock(text="Slide three body.", slide_number=3),
        )
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert [chunk.slide_number for chunk in chunks] == [1, 2, 3]

    def test_a_slide_keeps_its_number_when_it_must_be_split(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = tuple(
            ExtractedBlock(text=words(40, f"b{i}"), slide_number=7, heading="Roadmap")
            for i in range(8)
        )
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert len(chunks) >= 2
        assert all(chunk.slide_number == 7 for chunk in chunks)
        assert all(chunk.text.startswith("Roadmap") for chunk in chunks)


class TestDiscardedContent:
    def test_empty_and_whitespace_blocks_are_dropped(
        self, chunker: SemanticChunker
    ) -> None:
        blocks = (
            ExtractedBlock(text="   "),
            ExtractedBlock(text="Real content."),
            ExtractedBlock(text="\t\n"),
        )
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks)
        assert len(chunks) == 1
        assert chunks[0].text == "Real content."

    def test_duplicate_chunks_are_dropped(self, chunker: SemanticChunker) -> None:
        repeated = ExtractedBlock(text=words(120, "dup"), heading="Repeated")
        chunks = chunker.chunk(SOURCE_ID, CONTENT_HASH, (repeated, repeated, repeated))
        texts = [chunk.text for chunk in chunks]
        assert len(texts) == len(set(texts))

    def test_no_blocks_produce_no_chunks(self, chunker: SemanticChunker) -> None:
        assert chunker.chunk(SOURCE_ID, CONTENT_HASH, ()) == ()

    def test_only_whitespace_produces_no_chunks(self, chunker: SemanticChunker) -> None:
        blocks = (ExtractedBlock(text="  "), ExtractedBlock(text="\n\n"))
        assert chunker.chunk(SOURCE_ID, CONTENT_HASH, blocks) == ()
