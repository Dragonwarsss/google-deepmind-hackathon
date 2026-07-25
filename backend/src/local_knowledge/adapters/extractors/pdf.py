"""PDF extraction with PyMuPDF.

Text blocks are read in deterministic layout order and regrouped into paragraphs
so chunking sees semantic units rather than PDF layout fragments. Image-only
pages are reported as an unsupported diagnostic rather than silently OCR'd.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Final

import pymupdf

from local_knowledge.domain.errors import (
    ExtractionLimitError,
    ImageOnlyDocumentError,
    UnsupportedSourceError,
)
from local_knowledge.domain.models import ExtractedBlock, ExtractionLimits

_TEXT_BLOCK_TYPE: Final = 0
_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
# The typographic dashes and curly quotes are matched deliberately: real PDFs use
# them for bullets and sentence endings, so the ASCII forms alone would miss them.
_BULLET_START = re.compile(r"^\s*(?:[-–—•*·]|\(?\d{1,3}[.)])\s+")  # noqa: RUF001
_SENTENCE_END = re.compile(r"[.!?:;]['\"”’)\]]?$")  # noqa: RUF001


class PdfExtractor:
    def __init__(self, limits: ExtractionLimits | None = None) -> None:
        self._limits = limits or ExtractionLimits()

    @property
    def extensions(self) -> frozenset[str]:
        return frozenset({".pdf"})

    def extract(self, path: Path) -> tuple[ExtractedBlock, ...]:
        if path.stat().st_size > self._limits.max_file_bytes:
            raise ExtractionLimitError("The file exceeds the configured size limit")
        started = time.monotonic()
        blocks: list[ExtractedBlock] = []
        pages_with_images = 0
        pages_with_text = 0

        # PyMuPDF ships no type information. The untyped surface is confined to
        # the three calls below and never escapes this method.
        try:
            document = pymupdf.open(path)  # type: ignore[no-untyped-call]
        except (pymupdf.FileDataError, RuntimeError, ValueError) as error:
            raise UnsupportedSourceError("The PDF could not be opened") from error

        try:
            if document.needs_pass:
                raise UnsupportedSourceError("Encrypted PDFs are not supported")
            if document.page_count > self._limits.max_pages:
                raise ExtractionLimitError("The PDF exceeds the parser page limit")

            for page_index in range(document.page_count):
                if time.monotonic() - started > self._limits.max_seconds:
                    raise ExtractionLimitError("PDF extraction exceeded its time limit")
                page = document.load_page(page_index)  # type: ignore[no-untyped-call]
                paragraphs = self._page_paragraphs(page)
                if paragraphs:
                    pages_with_text += 1
                elif self._has_images(page):
                    pages_with_images += 1
                for paragraph in paragraphs:
                    if len(blocks) >= self._limits.max_blocks:
                        raise ExtractionLimitError(
                            "The PDF exceeds the parser block limit"
                        )
                    blocks.append(
                        ExtractedBlock(text=paragraph, page_number=page_index + 1)
                    )
        finally:
            document.close()  # type: ignore[no-untyped-call]

        if not blocks and pages_with_images > 0:
            # OCR is explicitly deferred, so this is a typed diagnostic, not a
            # silent empty result.
            raise ImageOnlyDocumentError(
                "This PDF contains only images. Text recognition is not available yet."
            )
        return tuple(blocks)

    def _page_paragraphs(self, page: Any) -> tuple[str, ...]:
        raw_blocks = page.get_text("blocks", sort=False)
        ordered = sorted(
            (
                block
                for block in raw_blocks
                if len(block) > 6 and int(block[6]) == _TEXT_BLOCK_TYPE
            ),
            # Reading order: top to bottom, then left to right. Rounding the
            # vertical coordinate keeps side-by-side fragments on one line.
            key=lambda block: (round(float(block[1]), 1), round(float(block[0]), 1)),
        )
        fragments = [
            _normalize_fragment(str(block[4])) for block in ordered if str(block[4])
        ]
        return _regroup_paragraphs([text for text in fragments if text])

    @staticmethod
    def _has_images(page: Any) -> bool:
        try:
            return bool(page.get_images(full=False))
        except (RuntimeError, ValueError):
            return False


def _normalize_fragment(text: str) -> str:
    without_hyphen_breaks = _HYPHEN_BREAK.sub(r"\1\2", text)
    collapsed = re.sub(r"[ \t]*\n[ \t]*", " ", without_hyphen_breaks)
    return re.sub(r"[ \t]{2,}", " ", collapsed).strip()


def _regroup_paragraphs(fragments: list[str]) -> tuple[str, ...]:
    """Join layout fragments that are continuations of the same paragraph."""
    paragraphs: list[str] = []
    for fragment in fragments:
        if paragraphs and _continues_previous(paragraphs[-1], fragment):
            paragraphs[-1] = f"{paragraphs[-1]} {fragment}"
        else:
            paragraphs.append(fragment)
    return tuple(paragraph for paragraph in paragraphs if paragraph.strip())


def _continues_previous(previous: str, candidate: str) -> bool:
    if _BULLET_START.match(candidate):
        return False
    if _SENTENCE_END.search(previous):
        return False
    first = candidate.lstrip()[:1]
    return bool(first) and not first.isupper()
