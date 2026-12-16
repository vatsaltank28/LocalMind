"""Extractor interface, registry and helpers shared by extractors."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from charset_normalizer import from_bytes

from localmind.errors import CorruptFileError, FileTooLargeError
from localmind.limits import Limits
from localmind.models import MetaValue, Section


@dataclass
class Extracted:
    """What an extractor returns; the engine wraps it into an ExtractionResult."""

    sections: list[Section] = field(default_factory=list)
    metadata: dict[str, MetaValue] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    methods: list[str] = field(default_factory=list)

    def add_method(self, method: str) -> None:
        if method not in self.methods:
            self.methods.append(method)


class Extractor(Protocol):
    name: str
    version: str  # bump when output changes, so cached extractions are redone
    file_type: str
    extensions: tuple[str, ...]

    def extract(self, path: Path, limits: Limits) -> Extracted: ...


def markdown_table(rows: list[list[str]]) -> str:
    """Render rows as a Markdown table. The first row is the header."""
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    norm = [[_cell(c) for c in r] + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(norm[0]) + " |", "|" + " --- |" * width]
    lines += ["| " + " | ".join(r) + " |" for r in norm[1:]]
    return "\n".join(lines)


def _cell(value: object) -> str:
    if value is None:
        return ""
    return str(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()


def check_zip_container(path: Path, limits: Limits) -> None:
    """Reject zip bombs and non-zip files before handing DOCX/PPTX/XLSX to a parser."""
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile as exc:
        raise CorruptFileError(f"{path.name} is not a valid Office file (bad zip container)") from exc
    if len(infos) > limits.max_zip_members:
        raise FileTooLargeError(f"{path.name} has {len(infos)} parts (limit {limits.max_zip_members})")
    total = sum(i.file_size for i in infos)
    if total > limits.max_zip_uncompressed_bytes:
        raise FileTooLargeError(
            f"{path.name} expands to {total} bytes (limit {limits.max_zip_uncompressed_bytes})"
        )
    for info in infos:
        if info.compress_size and info.file_size / info.compress_size > limits.max_zip_ratio:
            raise FileTooLargeError(
                f"{path.name}: part {info.filename!r} has a suspicious compression ratio (possible zip bomb)"
            )


_PREFERRED = ("cp1252", "latin_1", "iso8859_15", "utf_16", "cp1250", "cp1251")


def decode_text(data: bytes) -> tuple[str, str]:
    """Decode bytes to text. Returns (text, encoding). Line endings are normalised to \\n."""
    for enc in ("utf-8-sig",):
        try:
            text = data.decode(enc)
            return _normalise_newlines(text), "utf-8"
        except UnicodeDecodeError:
            pass
    matches = list(from_bytes(data))
    if matches:
        # Short samples are often equally plausible in several legacy code pages. Among the
        # least chaotic candidates, prefer the most widely used Western ones.
        least = min(m.chaos for m in matches)
        tied = [m for m in matches if m.chaos <= least + 0.01]
        best = next((m for pref in _PREFERRED for m in tied if m.encoding == pref), tied[0])
        return _normalise_newlines(str(best)), best.encoding
    # Last resort keeps every byte (latin-1 maps all 256 values) rather than dropping data.
    return _normalise_newlines(data.decode("latin-1")), "latin-1"


def _normalise_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def group_lines(lines: list[str], start_line: int, max_chars: int = 2000) -> list[tuple[int, int, str]]:
    """Group lines into blocks of at most ~max_chars, breaking on blank lines where possible.

    Returns (first_line, last_line, text) with 1-based line numbers. Every line is kept.
    """
    blocks: list[tuple[int, int, str]] = []
    buf: list[str] = []
    buf_start = start_line
    size = 0
    for offset, line in enumerate(lines):
        lineno = start_line + offset
        if not buf:
            buf_start = lineno
        buf.append(line)
        size += len(line) + 1
        if (size >= max_chars and not line.strip()) or size >= max_chars * 2:
            _flush(blocks, buf, buf_start)
            buf, size = [], 0
    _flush(blocks, buf, buf_start)
    return blocks


def _flush(blocks: list[tuple[int, int, str]], buf: list[str], start: int) -> None:
    text = "\n".join(buf).strip("\n")
    if text.strip():
        blocks.append((start, start + len(buf) - 1, text))
