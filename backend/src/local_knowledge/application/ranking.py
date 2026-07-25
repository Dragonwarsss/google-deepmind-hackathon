"""Backend-neutral Reciprocal Rank Fusion and source grouping."""

from __future__ import annotations

from collections import defaultdict

from local_knowledge.domain.models import RankedChunk, SearchResult

RRF_K = 60
SUPPORTING_CHUNK_LIMIT = 3
SNIPPET_LIMIT = 280


def reciprocal_rank_fusion(
    lexical: tuple[RankedChunk, ...],
    semantic: tuple[RankedChunk, ...],
    limit: int,
) -> tuple[SearchResult, ...]:
    scores: dict[str, float] = defaultdict(float)
    best_rank: dict[str, int] = {}
    chunks: dict[str, RankedChunk] = {}

    for branch in (lexical, semantic):
        for rank, chunk in enumerate(branch, start=1):
            scores[chunk.chunk_id] += 1.0 / (RRF_K + rank)
            best_rank[chunk.chunk_id] = min(best_rank.get(chunk.chunk_id, rank), rank)
            chunks[chunk.chunk_id] = chunk

    ordered = sorted(
        chunks.values(),
        key=lambda item: (
            -scores[item.chunk_id],
            best_rank[item.chunk_id],
            -item.modified_at.timestamp(),
            item.source_id,
            item.chunk_id,
        ),
    )

    grouped: dict[str, list[RankedChunk]] = {}
    for chunk in ordered:
        grouped.setdefault(chunk.source_id, []).append(chunk)

    results: list[SearchResult] = []
    for source_chunks in grouped.values():
        best = source_chunks[0]
        supporting = tuple(
            item.chunk_id for item in source_chunks[1 : SUPPORTING_CHUNK_LIMIT + 1]
        )
        results.append(
            SearchResult(
                source_id=best.source_id,
                canonical_uri=best.canonical_uri,
                display_name=best.display_name,
                extension=best.extension,
                created_at=best.created_at,
                modified_at=best.modified_at,
                fused_score=scores[best.chunk_id],
                snippet=make_snippet(best.text),
                matched_chunk_id=best.chunk_id,
                supporting_chunk_ids=supporting,
                page_start=best.page_start,
                page_end=best.page_end,
                slide_number=best.slide_number,
                heading=best.heading,
            )
        )
        if len(results) >= limit:
            break
    return tuple(results)


def make_snippet(text: str, limit: int = SNIPPET_LIMIT) -> str:
    normalized = " ".join(text.split())
    if len(normalized) <= limit:
        return normalized
    truncated = normalized[: limit - 1].rsplit(" ", 1)[0]
    return f"{truncated}…"
