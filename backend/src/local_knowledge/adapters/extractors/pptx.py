"""PowerPoint extraction with python-pptx.

Each slide is one logical unit carrying its one-based slide number and its title
as heading context. The zip container is inspected before parsing so a crafted
package cannot expand without bound.
"""

from __future__ import annotations

import time
import zipfile
from pathlib import Path
from typing import Any, Final

from pptx import Presentation
from pptx.exc import PackageNotFoundError

from local_knowledge.domain.errors import ExtractionLimitError, UnsupportedSourceError
from local_knowledge.domain.models import ExtractedBlock, ExtractionLimits

_PLACEHOLDER_TITLE_TYPES: Final = frozenset({"CENTER_TITLE", "TITLE"})


class PptxExtractor:
    def __init__(self, limits: ExtractionLimits | None = None) -> None:
        self._limits = limits or ExtractionLimits()

    @property
    def extensions(self) -> frozenset[str]:
        return frozenset({".pptx"})

    def extract(self, path: Path) -> tuple[ExtractedBlock, ...]:
        if path.stat().st_size > self._limits.max_file_bytes:
            raise ExtractionLimitError("The file exceeds the configured size limit")
        self._guard_package(path)
        started = time.monotonic()

        try:
            presentation = Presentation(str(path))
        except (
            PackageNotFoundError,
            KeyError,
            ValueError,
            zipfile.BadZipFile,
        ) as error:
            raise UnsupportedSourceError(
                "The presentation could not be opened"
            ) from error

        blocks: list[ExtractedBlock] = []
        for slide_index, slide in enumerate(presentation.slides, start=1):
            if time.monotonic() - started > self._limits.max_seconds:
                raise ExtractionLimitError(
                    "Presentation extraction exceeded its time limit"
                )
            title = _slide_title(slide)
            for text in _slide_texts(slide, title):
                if len(blocks) >= self._limits.max_blocks:
                    raise ExtractionLimitError(
                        "The presentation exceeds the parser block limit"
                    )
                blocks.append(
                    ExtractedBlock(
                        text=text,
                        heading=title,
                        slide_number=slide_index,
                    )
                )
        return tuple(blocks)

    def _guard_package(self, path: Path) -> None:
        """Reject zip bombs before python-pptx expands any part."""
        try:
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
                if len(infos) > self._limits.max_archive_members:
                    raise ExtractionLimitError(
                        "The presentation package has too many parts"
                    )
                expanded = sum(info.file_size for info in infos)
                if expanded > self._limits.max_expanded_bytes:
                    raise ExtractionLimitError(
                        "The presentation package expands beyond the parser limit"
                    )
        except zipfile.BadZipFile as error:
            raise UnsupportedSourceError(
                "The presentation is not a valid package"
            ) from error


def _slide_title(slide: Any) -> str | None:
    for shape in slide.shapes:
        if not shape.is_placeholder:
            continue
        placeholder_type = getattr(shape.placeholder_format.type, "name", "")
        if placeholder_type in _PLACEHOLDER_TITLE_TYPES and shape.has_text_frame:
            title = " ".join(shape.text_frame.text.split())
            if title:
                return title
    return None


def _slide_texts(slide: Any, title: str | None) -> tuple[str, ...]:
    """Visible text in deterministic reading order. Speaker notes are excluded."""
    ordered = sorted(
        (shape for shape in slide.shapes if _has_visible_text(shape)),
        key=lambda shape: (
            round(float(shape.top or 0) / 10000.0, 1),
            round(float(shape.left or 0) / 10000.0, 1),
            shape.shape_id,
        ),
    )
    texts: list[str] = []
    for shape in ordered:
        for paragraph in _shape_paragraphs(shape):
            if paragraph == title and title in texts:
                continue
            texts.append(paragraph)
    return tuple(texts)


def _has_visible_text(shape: Any) -> bool:
    if shape.has_text_frame:
        return bool(shape.text_frame.text.strip())
    return bool(getattr(shape, "has_table", False))


def _shape_paragraphs(shape: Any) -> tuple[str, ...]:
    if getattr(shape, "has_table", False):
        rows = []
        for row in shape.table.rows:
            cells = [" ".join(cell.text.split()) for cell in row.cells]
            joined = " | ".join(cell for cell in cells if cell)
            if joined:
                rows.append(joined)
        return tuple(rows)
    paragraphs = []
    for paragraph in shape.text_frame.paragraphs:
        text = " ".join("".join(run.text for run in paragraph.runs).split())
        if text:
            paragraphs.append(text)
    return tuple(paragraphs)
