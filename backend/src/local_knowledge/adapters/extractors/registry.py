"""Extension-to-extractor resolution."""

from __future__ import annotations

from collections.abc import Sequence

from local_knowledge.adapters.extractors.pdf import PdfExtractor
from local_knowledge.adapters.extractors.pptx import PptxExtractor
from local_knowledge.adapters.extractors.text import TextExtractor
from local_knowledge.domain.errors import UnsupportedSourceError
from local_knowledge.domain.models import ExtractionLimits, normalize_extension
from local_knowledge.domain.ports import Extractor


class DefaultExtractorRegistry:
    def __init__(self, extractors: Sequence[Extractor]) -> None:
        by_extension: dict[str, Extractor] = {}
        for extractor in extractors:
            for extension in extractor.extensions:
                normalized = normalize_extension(extension)
                if normalized in by_extension:
                    raise ValueError(f"Two extractors claim {normalized}")
                by_extension[normalized] = extractor
        self._by_extension = by_extension

    @classmethod
    def with_defaults(cls, limits: ExtractionLimits) -> DefaultExtractorRegistry:
        return cls(
            (
                PdfExtractor(limits),
                TextExtractor(limits),
                PptxExtractor(limits),
            )
        )

    @property
    def supported_extensions(self) -> frozenset[str]:
        return frozenset(self._by_extension)

    def for_extension(self, extension: str) -> Extractor:
        extractor = self._by_extension.get(normalize_extension(extension))
        if extractor is None:
            raise UnsupportedSourceError("This file type is not supported")
        return extractor
