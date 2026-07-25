"""Token counting with the `embeddinggemma` tokenizer.

Chunk sizes must be expressed in the same tokens the embedding model consumes, so
character counts are not an acceptable substitute. The tokenizer is loaded from a
local asset directory with `local_files_only=True`: no code path here may reach
the network, which also keeps the unit suite offline.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Final

from local_knowledge.domain.errors import DependencyUnavailableError

TOKENIZER_VERSION: Final = "embeddinggemma-tokenizer-v1"
_PARAGRAPH_SPLIT = re.compile(r"\n{2,}")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def split_by_token_budget(
    text: str,
    max_tokens: int,
    count_tokens: Any,
) -> tuple[str, ...]:
    """Split `text` into pieces of at most `max_tokens`, preferring boundaries.

    Paragraphs are tried first, then sentences, then words. Splitting is greedy
    and therefore deterministic for the same text and tokenizer, which is what
    makes chunk identifiers reproducible.
    """
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if not text.strip():
        return ()
    if count_tokens(text) <= max_tokens:
        return (text,)

    for separator, units in (
        ("\n\n", [x for x in _PARAGRAPH_SPLIT.split(text) if x.strip()]),
        (" ", [x for x in _SENTENCE_SPLIT.split(text) if x.strip()]),
        (" ", text.split()),
    ):
        if len(units) <= 1:
            continue
        pieces = _pack(units, separator, max_tokens, count_tokens)
        if pieces is not None:
            return pieces

    # A single word longer than the budget: fall back to a hard character cut so
    # the pipeline cannot stall on pathological input.
    return _hard_cut(text, max_tokens, count_tokens)


def _pack(
    units: list[str],
    separator: str,
    max_tokens: int,
    count_tokens: Any,
) -> tuple[str, ...] | None:
    pieces: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current}{separator}{unit}" if current else unit
        if current and count_tokens(candidate) > max_tokens:
            pieces.append(current)
            current = unit
        else:
            current = candidate
        if count_tokens(current) > max_tokens:
            # This unit alone does not fit; a finer separator is required.
            return None
    if current:
        pieces.append(current)
    return tuple(pieces)


def _hard_cut(text: str, max_tokens: int, count_tokens: Any) -> tuple[str, ...]:
    pieces: list[str] = []
    remaining = text
    while remaining:
        size = len(remaining)
        while size > 1 and count_tokens(remaining[:size]) > max_tokens:
            size = size * 3 // 4
        pieces.append(remaining[:size])
        remaining = remaining[size:]
    return tuple(pieces)


class GemmaTokenCounter:
    """Wraps a Hugging Face fast tokenizer compatible with `embeddinggemma`."""

    def __init__(self, tokenizer: Any, version: str = TOKENIZER_VERSION) -> None:
        self._tokenizer = tokenizer
        self._version = version

    @property
    def version(self) -> str:
        return self._version

    @classmethod
    def from_directory(cls, assets_dir: Path) -> GemmaTokenCounter:
        """Load tokenizer assets from disk. Never downloads."""
        try:
            from transformers import AutoTokenizer
        except ImportError as error:  # pragma: no cover - dependency is pinned
            raise DependencyUnavailableError(
                "The tokenizer dependency is not installed"
            ) from error
        if not assets_dir.is_dir():
            raise DependencyUnavailableError(
                "The embeddinggemma tokenizer assets are missing. Download them "
                "once with the Hugging Face CLI and point "
                "LOCAL_KNOWLEDGE_TOKENIZER_DIR at the directory."
            )
        try:
            # transformers is untyped here; the result is used only through the
            # narrow `encode` call in `count`.
            tokenizer = AutoTokenizer.from_pretrained(  # type: ignore[no-untyped-call]
                str(assets_dir), local_files_only=True
            )
        except (OSError, ValueError) as error:
            raise DependencyUnavailableError(
                "The embeddinggemma tokenizer assets could not be loaded"
            ) from error
        return cls(tokenizer)

    def count(self, text: str) -> int:
        if not text:
            return 0
        encoded = self._tokenizer.encode(text, add_special_tokens=False)
        return len(encoded)

    def split(self, text: str, max_tokens: int) -> tuple[str, ...]:
        return split_by_token_budget(text, max_tokens, self.count)


class LazyTokenCounter:
    """Defer tokenizer loading until a chunking operation actually needs it.

    Search and status must stay available when the tokenizer assets are missing;
    only indexing legitimately fails, and it fails with a typed error recorded
    against the individual source.
    """

    def __init__(self, assets_dir: Path | None) -> None:
        self._assets_dir = assets_dir
        self._delegate: GemmaTokenCounter | None = None

    def _resolve(self) -> GemmaTokenCounter:
        if self._delegate is None:
            if self._assets_dir is None:
                raise DependencyUnavailableError(
                    "No embeddinggemma tokenizer directory is configured. Set "
                    "LOCAL_KNOWLEDGE_TOKENIZER_DIR to the local assets."
                )
            self._delegate = GemmaTokenCounter.from_directory(self._assets_dir)
        return self._delegate

    @property
    def is_loaded(self) -> bool:
        return self._delegate is not None

    def count(self, text: str) -> int:
        return self._resolve().count(text)

    def split(self, text: str, max_tokens: int) -> tuple[str, ...]:
        return self._resolve().split(text, max_tokens)
