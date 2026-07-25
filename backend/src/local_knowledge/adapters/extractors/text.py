"""Plain-text and Markdown extraction into ordered semantic blocks.

Decoding follows a fixed candidate order so the same bytes always produce the
same text, and therefore the same chunk identifiers.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from local_knowledge.domain.errors import (
    ExtractionLimitError,
    PathSecurityError,
    UnsupportedSourceError,
)
from local_knowledge.domain.models import ExtractedBlock, ExtractionLimits

# Ordered, deterministic. Longest byte-order marks are tested first so a UTF-32
# little-endian mark is not mistaken for a UTF-16 one. Each codec is the
# BOM-consuming variant, so the mark never survives as a stray U+FEFF in the text.
_BOM_ENCODINGS: Final = (
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
)
_FALLBACK_ENCODINGS: Final = ("utf-8", "cp1252")
_ENCODING_SNIFF_BYTES: Final = 4096

_HEADING = re.compile(r"^(#{1,6})\s+(?P<title>.+?)\s*#*\s*$")
_SETEXT_UNDERLINE = re.compile(r"^(=+|-{2,})\s*$")
_FENCE = re.compile(r"^\s{0,3}(?P<fence>```+|~~~+)(?P<info>.*)$")
_LIST_ITEM = re.compile(r"^\s{0,3}(?:[-*+]|\d{1,9}[.)])\s+")


def decode_bytes(payload: bytes) -> str:
    """Decode with a deterministic policy. Never guesses statistically.

    Raises `UnsupportedSourceError` when the result would still contain NUL
    characters, which means the bytes are not text this extractor can read.
    Indexing the mojibake instead would put unsearchable noise in the index and
    record a content hash that looks like a successful extraction.
    """
    text = _decode_by_policy(payload)
    if "\x00" in text:
        raise UnsupportedSourceError("This file is not readable as text")
    return text


def _decode_by_policy(payload: bytes) -> str:
    for prefix, encoding in _BOM_ENCODINGS:
        if payload.startswith(prefix):
            return payload.decode(encoding, errors="replace")
    wide = _detect_bom_less_utf16(payload)
    if wide is not None:
        return payload.decode(wide, errors="replace")
    for encoding in _FALLBACK_ENCODINGS:
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    return payload.decode("cp1252", errors="replace")


def _detect_bom_less_utf16(payload: bytes) -> str | None:
    """Recognize UTF-16 without a byte-order mark by its NUL padding pattern.

    This is a structural rule, not a statistical one: in UTF-16-encoded Latin
    text every second byte is NUL, and which half is NUL determines endianness.
    """
    sample = payload[:_ENCODING_SNIFF_BYTES]
    if len(sample) < 4 or len(sample) % 2 != 0 or b"\x00" not in sample:
        return None
    even_nulls = sample[0::2].count(0)
    odd_nulls = sample[1::2].count(0)
    half = len(sample) // 2
    if odd_nulls == half and even_nulls == 0:
        return "utf-16-le"
    if even_nulls == half and odd_nulls == 0:
        return "utf-16-be"
    return None


class TextExtractor:
    """Handles `.txt` and `.md`. Markdown keeps its heading hierarchy."""

    def __init__(self, limits: ExtractionLimits | None = None) -> None:
        self._limits = limits or ExtractionLimits()

    @property
    def extensions(self) -> frozenset[str]:
        return frozenset({".txt", ".md"})

    def extract(self, path: Path) -> tuple[ExtractedBlock, ...]:
        text = self._read(path)
        if path.suffix.lower() == ".md":
            return self._extract_markdown(text)
        return self._extract_plain(text)

    def _read(self, path: Path) -> str:
        try:
            payload = path.read_bytes()
        except OSError as error:
            raise PathSecurityError("The file could not be read") from error
        if len(payload) > self._limits.max_file_bytes:
            raise ExtractionLimitError("The file exceeds the configured size limit")
        text = decode_bytes(payload)
        if len(text) > self._limits.max_decoded_characters:
            raise ExtractionLimitError("The decoded text exceeds the parser limit")
        return text.replace("\r\n", "\n").replace("\r", "\n")

    def _extract_plain(self, text: str) -> tuple[ExtractedBlock, ...]:
        blocks: list[ExtractedBlock] = []
        for start, end, paragraph in _iter_paragraphs(text):
            if not paragraph.strip():
                continue
            self._guard_block_count(blocks)
            blocks.append(
                ExtractedBlock(text=paragraph, char_start=start, char_end=end)
            )
        return tuple(blocks)

    def _extract_markdown(self, text: str) -> tuple[ExtractedBlock, ...]:
        blocks: list[ExtractedBlock] = []
        headings: list[tuple[int, str]] = []
        lines = text.split("\n")
        offsets = _line_offsets(lines)

        pending: list[str] = []
        pending_start = 0

        def flush() -> None:
            nonlocal pending
            if not pending:
                return
            body = "\n".join(pending).strip()
            pending = []
            if not body:
                return
            self._guard_block_count(blocks)
            blocks.append(
                ExtractedBlock(
                    text=body,
                    heading=_heading_context(headings),
                    char_start=pending_start,
                    char_end=pending_start + len(body),
                )
            )

        index = 0
        while index < len(lines):
            line = lines[index]
            fence = _FENCE.match(line)
            if fence is not None:
                flush()
                marker = fence.group("fence")
                fenced = [line]
                index += 1
                while index < len(lines):
                    fenced.append(lines[index])
                    closing = _FENCE.match(lines[index])
                    if closing is not None and closing.group("fence").startswith(
                        marker[0] * len(marker)
                    ):
                        index += 1
                        break
                    index += 1
                # A code fence is one atomic block: splitting it would destroy the
                # only structure that makes it searchable.
                self._guard_block_count(blocks)
                blocks.append(
                    ExtractedBlock(
                        text="\n".join(fenced).strip(),
                        heading=_heading_context(headings),
                        char_start=offsets[min(index, len(offsets) - 1)],
                        char_end=offsets[min(index, len(offsets) - 1)],
                    )
                )
                continue

            heading = _HEADING.match(line)
            if heading is not None:
                flush()
                level = len(heading.group(1))
                title = heading.group("title").strip()
                headings = [entry for entry in headings if entry[0] < level]
                headings.append((level, title))
                index += 1
                continue

            if (
                index + 1 < len(lines)
                and line.strip()
                and _SETEXT_UNDERLINE.match(lines[index + 1])
                and not _LIST_ITEM.match(line)
            ):
                flush()
                level = 1 if lines[index + 1].strip().startswith("=") else 2
                headings = [entry for entry in headings if entry[0] < level]
                headings.append((level, line.strip()))
                index += 2
                continue

            if not line.strip():
                flush()
                index += 1
                continue

            if _LIST_ITEM.match(line):
                # Keep a whole list together: consecutive items and their
                # continuation lines form one semantic unit.
                flush()
                items = [line]
                pending_start = offsets[index]
                index += 1
                while index < len(lines) and (
                    _LIST_ITEM.match(lines[index])
                    or (lines[index].startswith((" ", "\t")) and lines[index].strip())
                ):
                    items.append(lines[index])
                    index += 1
                self._guard_block_count(blocks)
                blocks.append(
                    ExtractedBlock(
                        text="\n".join(items).strip(),
                        heading=_heading_context(headings),
                        char_start=pending_start,
                        char_end=offsets[min(index, len(offsets) - 1)],
                    )
                )
                continue

            if not pending:
                pending_start = offsets[index]
            pending.append(line)
            index += 1

        flush()
        return tuple(blocks)

    def _guard_block_count(self, blocks: list[ExtractedBlock]) -> None:
        if len(blocks) >= self._limits.max_blocks:
            raise ExtractionLimitError("The document exceeds the parser block limit")


def _heading_context(headings: list[tuple[int, str]]) -> str | None:
    if not headings:
        return None
    return " > ".join(title for _, title in headings)


def _line_offsets(lines: list[str]) -> list[int]:
    offsets: list[int] = []
    position = 0
    for line in lines:
        offsets.append(position)
        position += len(line) + 1
    offsets.append(position)
    return offsets


def _iter_paragraphs(text: str) -> list[tuple[int, int, str]]:
    paragraphs: list[tuple[int, int, str]] = []
    position = 0
    for piece in re.split(r"\n[ \t]*\n", text):
        start = position
        position += len(piece) + 2
        stripped = piece.strip()
        if stripped:
            paragraphs.append((start, start + len(piece), stripped))
    return paragraphs
