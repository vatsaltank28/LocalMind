"""Extractor registry. Each extractor handles one canonical file type."""

from __future__ import annotations

from localmind.extractors.base import Extracted, Extractor
from localmind.extractors.image import ImageExtractor
from localmind.extractors.office import DocxExtractor, PptxExtractor, XlsxExtractor
from localmind.extractors.pdf import PdfExtractor
from localmind.extractors.text import CsvExtractor, JsonExtractor, MarkdownExtractor, TextExtractor

EXTRACTORS: tuple[Extractor, ...] = (
    PdfExtractor(),
    DocxExtractor(),
    PptxExtractor(),
    XlsxExtractor(),
    TextExtractor(),
    MarkdownExtractor(),
    CsvExtractor(),
    JsonExtractor(),
    ImageExtractor(),
)

BY_EXTENSION: dict[str, Extractor] = {ext: e for e in EXTRACTORS for ext in e.extensions}


def supported_extensions() -> list[str]:
    return sorted(BY_EXTENSION)


__all__ = ["BY_EXTENSION", "EXTRACTORS", "Extracted", "Extractor", "supported_extensions"]
