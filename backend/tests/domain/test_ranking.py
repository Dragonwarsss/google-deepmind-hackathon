"""Reciprocal Rank Fusion, source grouping, and tie-break determinism."""

from __future__ import annotations

from datetime import UTC, datetime

from local_knowledge.application.ranking import (
    RRF_K,
    SUPPORTING_CHUNK_LIMIT,
    make_snippet,
    reciprocal_rank_fusion,
)
from local_knowledge.domain.models import RankedChunk

_EARLIER = datetime(2026, 1, 1, tzinfo=UTC)
_LATER = datetime(2026, 6, 1, tzinfo=UTC)


def chunk(
    chunk_id: str,
    source_id: str,
    *,
    text: str = "text",
    modified_at: datetime = _EARLIER,
) -> RankedChunk:
    return RankedChunk(
        chunk_id=chunk_id,
        source_id=source_id,
        text=text,
        display_name=f"{source_id}.md",
        canonical_uri=f"file:///tmp/{source_id}.md",
        extension=".md",
        created_at=_EARLIER,
        modified_at=modified_at,
    )


class TestFusion:
    def test_a_chunk_in_both_branches_outranks_one_in_a_single_branch(self) -> None:
        both = chunk("both", "source-both")
        lexical_only = chunk("lex", "source-lex")
        results = reciprocal_rank_fusion(
            lexical=(lexical_only, both), semantic=(both,), limit=10
        )
        assert [result.source_id for result in results] == [
            "source-both",
            "source-lex",
        ]

    def test_score_matches_the_reciprocal_rank_formula(self) -> None:
        target = chunk("a", "source-a")
        results = reciprocal_rank_fusion(
            lexical=(target,), semantic=(target,), limit=10
        )
        expected = 2 * (1.0 / (RRF_K + 1))
        assert results[0].fused_score == expected

    def test_empty_branches_produce_no_results(self) -> None:
        assert reciprocal_rank_fusion(lexical=(), semantic=(), limit=10) == ()

    def test_the_limit_caps_the_number_of_sources(self) -> None:
        branch = tuple(chunk(f"c{i}", f"source-{i}") for i in range(20))
        results = reciprocal_rank_fusion(lexical=branch, semantic=(), limit=5)
        assert len(results) == 5


class TestGrouping:
    def test_results_are_one_per_source(self) -> None:
        branch = (
            chunk("a1", "source-a"),
            chunk("a2", "source-a"),
            chunk("a3", "source-a"),
            chunk("b1", "source-b"),
        )
        results = reciprocal_rank_fusion(lexical=branch, semantic=(), limit=10)
        assert [result.source_id for result in results] == ["source-a", "source-b"]

    def test_supporting_chunks_are_capped_so_one_file_cannot_dominate(self) -> None:
        branch = tuple(chunk(f"a{i}", "source-a") for i in range(12))
        results = reciprocal_rank_fusion(lexical=branch, semantic=(), limit=10)
        assert len(results) == 1
        assert len(results[0].supporting_chunk_ids) == SUPPORTING_CHUNK_LIMIT
        assert results[0].matched_chunk_id not in results[0].supporting_chunk_ids

    def test_the_best_chunk_becomes_the_match(self) -> None:
        branch = (
            chunk("best", "source-a", text="best text"),
            chunk("other", "source-a"),
        )
        results = reciprocal_rank_fusion(lexical=branch, semantic=(), limit=10)
        assert results[0].matched_chunk_id == "best"
        assert results[0].snippet == "best text"


class TestDeterministicTieBreaks:
    def test_equal_scores_prefer_the_more_recently_modified_source(self) -> None:
        stale = chunk("stale", "source-stale", modified_at=_EARLIER)
        fresh = chunk("fresh", "source-fresh", modified_at=_LATER)
        # Both sit at rank 1 of one branch each, so scores are identical.
        results = reciprocal_rank_fusion(lexical=(stale,), semantic=(fresh,), limit=10)
        assert [result.source_id for result in results] == [
            "source-fresh",
            "source-stale",
        ]

    def test_fully_tied_results_fall_back_to_stable_identifier_order(self) -> None:
        first = chunk("c-b", "source-b")
        second = chunk("c-a", "source-a")
        forward = reciprocal_rank_fusion(lexical=(first,), semantic=(second,), limit=10)
        reversed_input = reciprocal_rank_fusion(
            lexical=(second,), semantic=(first,), limit=10
        )
        assert [r.source_id for r in forward] == ["source-a", "source-b"]
        assert [r.source_id for r in forward] == [r.source_id for r in reversed_input]

    def test_repeated_fusion_of_the_same_input_is_identical(self) -> None:
        branch = tuple(chunk(f"c{i}", f"source-{i % 3}") for i in range(9))
        first = reciprocal_rank_fusion(lexical=branch, semantic=branch, limit=10)
        second = reciprocal_rank_fusion(lexical=branch, semantic=branch, limit=10)
        assert first == second


class TestSnippets:
    def test_whitespace_is_collapsed(self) -> None:
        assert make_snippet("a\n\n  b\tc") == "a b c"

    def test_long_text_is_truncated_at_a_word_boundary(self) -> None:
        snippet = make_snippet("word " * 200, limit=40)
        assert len(snippet) <= 40
        assert snippet.endswith("…")
        assert "wor…" not in snippet

    def test_short_text_is_returned_unchanged(self) -> None:
        assert make_snippet("short enough") == "short enough"
