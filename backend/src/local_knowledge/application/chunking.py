"""Deterministic semantic-block chunking."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Final

from local_knowledge.domain.models import CHUNKING_VERSION, Chunk, ExtractedBlock
from local_knowledge.domain.ports import TokenCounter

TARGET_TOKENS: Final = 512
MAX_TOKENS: Final = 800
OVERLAP_TOKENS: Final = 64


@dataclass(frozen=True, slots=True)
class _Draft:
    text: str
    heading: str | None
    page_start: int | None
    page_end: int | None
    slide_number: int | None
    char_start: int | None
    char_end: int | None


class SemanticChunker:
    def __init__(
        self,
        token_counter: TokenCounter,
        *,
        target_tokens: int = TARGET_TOKENS,
        max_tokens: int = MAX_TOKENS,
        overlap_tokens: int = OVERLAP_TOKENS,
    ) -> None:
        if not 0 <= overlap_tokens < target_tokens <= max_tokens:
            raise ValueError("Expected overlap < target <= maximum")
        self._tokens = token_counter
        self._target = target_tokens
        self._maximum = max_tokens
        self._overlap = overlap_tokens

    def chunk(
        self,
        source_id: str,
        content_sha256: str,
        blocks: tuple[ExtractedBlock, ...],
    ) -> tuple[Chunk, ...]:
        drafts: list[_Draft] = []
        current: list[ExtractedBlock] = []

        for block in blocks:
            if not block.text.strip():
                continue
            for fitted in self._fit_block(block):
                if current and self._boundary_changed(current[-1], fitted):
                    drafts.append(self._draft(current))
                    current = []
                candidate = [*current, fitted]
                if current and self._tokens.count(self._join(candidate)) > self._target:
                    drafts.append(self._draft(current))
                    current = self._overlap_blocks(current)
                    candidate = [*current, fitted]
                    while (
                        current
                        and self._tokens.count(self._join(candidate)) > self._maximum
                    ):
                        current.pop(0)
                        candidate = [*current, fitted]
                current.append(fitted)
        if current:
            drafts.append(self._draft(current))

        chunks: list[Chunk] = []
        seen_text: set[str] = set()
        for draft in drafts:
            normalized = draft.text.strip()
            if not normalized or normalized in seen_text:
                continue
            seen_text.add(normalized)
            ordinal = len(chunks)
            digest = hashlib.sha256(
                f"{source_id}:{content_sha256}:{ordinal}:{CHUNKING_VERSION}".encode()
            ).hexdigest()
            chunks.append(
                Chunk(
                    chunk_id=digest,
                    source_id=source_id,
                    ordinal=ordinal,
                    text=normalized,
                    token_count=self._tokens.count(normalized),
                    heading=draft.heading,
                    page_start=draft.page_start,
                    page_end=draft.page_end,
                    slide_number=draft.slide_number,
                    char_start=draft.char_start,
                    char_end=draft.char_end,
                )
            )
        return tuple(chunks)

    def _fit_block(self, block: ExtractedBlock) -> tuple[ExtractedBlock, ...]:
        if self._tokens.count(block.text) <= self._maximum:
            return (block,)
        pieces = self._tokens.split(block.text, self._maximum)
        return tuple(
            ExtractedBlock(
                text=piece,
                heading=block.heading,
                page_number=block.page_number,
                slide_number=block.slide_number,
                char_start=block.char_start,
                char_end=block.char_end,
            )
            for piece in pieces
            if piece.strip()
        )

    @staticmethod
    def _boundary_changed(left: ExtractedBlock, right: ExtractedBlock) -> bool:
        slide_changed = left.slide_number != right.slide_number and (
            left.slide_number is not None or right.slide_number is not None
        )
        section_changed = left.heading != right.heading and right.heading is not None
        return slide_changed or section_changed

    def _overlap_blocks(self, blocks: list[ExtractedBlock]) -> list[ExtractedBlock]:
        if self._overlap == 0:
            return []
        overlap: list[ExtractedBlock] = []
        total = 0
        for block in reversed(blocks):
            block_tokens = self._tokens.count(block.text)
            # The first block is taken unconditionally: a block larger than the
            # overlap budget still has to carry the overlap, or consecutive chunks
            # would share no context at all.
            if overlap and total + block_tokens > self._overlap:
                break
            overlap.insert(0, block)
            total += block_tokens
            if total >= self._overlap:
                break
        return overlap

    @staticmethod
    def _join(blocks: list[ExtractedBlock]) -> str:
        heading = next(
            (block.heading for block in reversed(blocks) if block.heading), None
        )
        body = "\n\n".join(block.text.strip() for block in blocks if block.text.strip())
        if heading and not body.startswith(heading):
            return f"{heading}\n\n{body}"
        return body

    def _draft(self, blocks: list[ExtractedBlock]) -> _Draft:
        pages = [x.page_number for x in blocks if x.page_number is not None]
        slides = {x.slide_number for x in blocks if x.slide_number is not None}
        starts = [x.char_start for x in blocks if x.char_start is not None]
        ends = [x.char_end for x in blocks if x.char_end is not None]
        return _Draft(
            text=self._join(blocks),
            heading=next(
                (block.heading for block in reversed(blocks) if block.heading), None
            ),
            page_start=min(pages) if pages else None,
            page_end=max(pages) if pages else None,
            slide_number=next(iter(slides)) if len(slides) == 1 else None,
            char_start=min(starts) if starts else None,
            char_end=max(ends) if ends else None,
        )
