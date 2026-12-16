"""Validated data structures shared by every layer (engine, vault, CLI, MCP)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

RefKind = Literal["document", "page", "slide", "cell", "line", "row", "section", "region"]
SectionKind = Literal["text", "heading", "table", "notes", "ocr", "chart"]
MetaValue = str | int | float | bool | None


class SourceRef(BaseModel):
    """Where in the original file a piece of content came from.

    Only the fields relevant to ``kind`` are set. ``label()`` renders a human citation.
    """

    kind: RefKind
    page: int | None = None  # 1-based PDF page or TIFF frame
    slide: int | None = None  # 1-based
    sheet: str | None = None
    cell_range: str | None = None  # e.g. "A1:D20"
    line_start: int | None = None  # 1-based; for kind="row" these are data row numbers
    line_end: int | None = None
    heading_path: list[str] = Field(default_factory=list)
    paragraph_start: int | None = None  # 1-based DOCX paragraph numbers
    paragraph_end: int | None = None
    bbox: tuple[int, int, int, int] | None = None  # x, y, width, height in pixels

    def label(self) -> str:
        parts: list[str] = []
        if self.kind == "page" or (self.kind == "region" and self.page is not None):
            parts.append(f"p. {self.page}")
        if self.slide is not None:
            parts.append(f"slide {self.slide}")
        if self.sheet is not None:
            parts.append(f"{self.sheet}!{self.cell_range}" if self.cell_range else self.sheet)
        if self.kind == "line" and self.line_start is not None:
            parts.append(_range("line", "lines", self.line_start, self.line_end))
        if self.kind == "row" and self.line_start is not None:
            parts.append(_range("row", "rows", self.line_start, self.line_end))
        if self.paragraph_start is not None:
            parts.append(_range("para.", "paras.", self.paragraph_start, self.paragraph_end))
        if self.heading_path:
            parts.append(" › ".join(self.heading_path))
        if self.bbox is not None:
            x, y, w, h = self.bbox
            parts.append(f"region x={x} y={y} w={w} h={h}")
        return ", ".join(parts) if parts else "whole document"


def _range(one: str, many: str, start: int, end: int | None) -> str:
    if end is None or end == start:
        return f"{one} {start}"
    return f"{many} {start}–{end}"


class Section(BaseModel):
    """One unit of extracted content with its provenance."""

    kind: SectionKind
    text: str
    ref: SourceRef
    method: str = Field(description="How it was obtained, e.g. 'pdf-text', 'ocr', 'docx'.")
    rows: list[list[str]] | None = Field(default=None, description="Table cells, when kind='table'.")
    confidence: float | None = Field(default=None, description="OCR mean confidence 0-100.")


class FileInfo(BaseModel):
    path: str
    filename: str
    sha256: str
    size_bytes: int
    file_type: str  # canonical type: pdf, docx, pptx, xlsx, txt, md, csv, json, image
    extension: str


class ExtractionResult(BaseModel):
    """Complete output of extracting one file. Nothing here is summarised or truncated
    except where a limit applied, which is then listed in ``warnings``."""

    schema_version: Literal[1] = 1
    source: FileInfo
    extractor: str
    extractor_version: str
    methods: list[str] = Field(default_factory=list)
    status: Literal["ok", "partial"] = "ok"
    sections: list[Section] = Field(default_factory=list)
    metadata: dict[str, MetaValue] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    extracted_at: datetime
    from_cache: bool = False

    @property
    def text(self) -> str:
        """All extracted text, in document order."""
        return "\n\n".join(s.text for s in self.sections if s.text)

    def to_markdown(self) -> str:
        """Readable, anchored Markdown of the full extraction (the vault stores this in Phase 3)."""
        out = [f"# {self.source.filename}", ""]
        out.append(f"- SHA-256: `{self.source.sha256}`")
        out.append(f"- Type: {self.source.file_type} · Extractor: {self.extractor} {self.extractor_version}")
        out.append(f"- Methods: {', '.join(self.methods) or 'none'} · Status: {self.status}")
        for key, value in self.metadata.items():
            if value not in (None, ""):
                out.append(f"- {key}: {value}")
        if self.warnings:
            out += ["", "## Warnings", ""] + [f"- {w}" for w in self.warnings]
        out.append("")
        last_label: str | None = None
        for s in self.sections:
            label = s.ref.label()
            if label != last_label:
                out += [f"## [{label}]", ""]
                last_label = label
            if s.kind == "heading":
                out += [f"**{s.text}**", ""]
            elif s.kind == "notes":
                out += ["_Speaker notes:_", "", s.text, ""]
            else:
                out += [s.text, ""]
        return "\n".join(out).rstrip() + "\n"
