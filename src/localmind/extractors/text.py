"""Plain text, Markdown, CSV and JSON extraction (standard library + charset-normalizer)."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

from localmind.errors import CorruptFileError, FileTooLargeError
from localmind.extractors.base import Extracted, decode_text, group_lines
from localmind.limits import Limits
from localmind.models import Section, SourceRef

CSV_ROWS_PER_SECTION = 50
JSON_LINES_PER_SECTION = 200
_ATX = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def _read(path: Path, limit: int) -> tuple[str, str]:
    size = path.stat().st_size
    if size > limit:
        raise FileTooLargeError(f"{path.name} is {size} bytes (text limit {limit})")
    return decode_text(path.read_bytes())


def _note_encoding(out: Extracted, encoding: str) -> None:
    if encoding != "utf-8":
        out.warnings.append(f"text encoding was detected as {encoding} (not UTF-8); check accented characters")


class TextExtractor:
    name = "text"
    version = "1"
    file_type = "txt"
    extensions: tuple[str, ...] = (".txt", ".text", ".log")

    def extract(self, path: Path, limits: Limits) -> Extracted:
        text, encoding = _read(path, limits.max_text_bytes)
        out = Extracted(methods=["text"], metadata={"encoding": encoding})
        _note_encoding(out, encoding)
        lines = text.split("\n")
        out.metadata["line_count"] = len(lines)
        for first, last, block in group_lines(lines, 1):
            out.sections.append(Section(kind="text", text=block, method="text",
                                        ref=SourceRef(kind="line", line_start=first, line_end=last)))
        return out


class MarkdownExtractor:
    name = "markdown"
    version = "1"
    file_type = "md"
    extensions: tuple[str, ...] = (".md", ".markdown")

    def extract(self, path: Path, limits: Limits) -> Extracted:
        text, encoding = _read(path, limits.max_text_bytes)
        out = Extracted(methods=["markdown"], metadata={"encoding": encoding})
        _note_encoding(out, encoding)
        lines = text.split("\n")
        out.metadata["line_count"] = len(lines)
        heading_path: list[str] = []
        buf: list[str] = []
        buf_start = 1
        in_fence = False

        def flush() -> None:
            for first, last, block in group_lines(buf, buf_start):
                out.sections.append(Section(
                    kind="text", text=block, method="markdown",
                    ref=SourceRef(kind="line", line_start=first, line_end=last, heading_path=list(heading_path)),
                ))

        for lineno, line in enumerate(lines, start=1):
            if _FENCE.match(line):
                in_fence = not in_fence
            match = None if in_fence else _ATX.match(line)
            if match:
                flush()
                buf = []
                level = len(match.group(1))
                heading_path[:] = heading_path[: level - 1] + [match.group(2)]
                out.sections.append(Section(
                    kind="heading", text=match.group(2), method="markdown",
                    ref=SourceRef(kind="line", line_start=lineno, line_end=lineno, heading_path=list(heading_path)),
                ))
                buf_start = lineno + 1
            else:
                if not buf:
                    buf_start = lineno
                buf.append(line)
        flush()
        return out


class CsvExtractor:
    name = "csv"
    version = "1"
    file_type = "csv"
    extensions: tuple[str, ...] = (".csv", ".tsv")

    def extract(self, path: Path, limits: Limits) -> Extracted:
        text, encoding = _read(path, limits.max_text_bytes)
        out = Extracted(methods=["csv"], metadata={"encoding": encoding})
        _note_encoding(out, encoding)
        sample = text[:65536]
        try:
            dialect: Any = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel_tab if path.suffix.lower() == ".tsv" else csv.excel
        out.metadata["delimiter"] = repr(dialect.delimiter)
        reader = csv.reader(io.StringIO(text), dialect)
        try:
            header = next(reader, None)
            if header is None:
                out.warnings.append("the CSV file is empty")
                return out
            header = [h.strip() for h in header]
            out.sections.append(Section(kind="heading", text="Columns: " + " | ".join(header), method="csv",
                                        ref=SourceRef(kind="row", line_start=1, line_end=1)))
            block: list[str] = []
            first = 2
            rownum = 1
            for row in reader:
                rownum += 1
                if not any(c.strip() for c in row):
                    continue
                if not block:
                    first = rownum
                pairs = [f"{header[i] if i < len(header) and header[i] else f'col{i + 1}'}={v.strip()}"
                         for i, v in enumerate(row) if v.strip()]
                block.append(f"Row {rownum}: " + " | ".join(pairs))
                if len(block) >= CSV_ROWS_PER_SECTION:
                    self._flush(out, block, first, rownum)
                    block = []
            if block:
                self._flush(out, block, first, rownum)
        except csv.Error as exc:
            raise CorruptFileError(f"{path.name} is not valid CSV near row {reader.line_num} ({exc})") from exc
        out.metadata["row_count"] = rownum - 1
        out.metadata["column_count"] = len(header)
        return out

    @staticmethod
    def _flush(out: Extracted, block: list[str], first: int, last: int) -> None:
        out.sections.append(Section(kind="text", text="\n".join(block), method="csv",
                                    ref=SourceRef(kind="row", line_start=first, line_end=last)))


class JsonExtractor:
    name = "json"
    version = "2"
    file_type = "json"
    extensions: tuple[str, ...] = (".json",)

    def extract(self, path: Path, limits: Limits) -> Extracted:
        text, encoding = _read(path, limits.max_json_bytes)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CorruptFileError(f"{path.name} is not valid JSON (line {exc.lineno}, column {exc.colno})") from exc
        except RecursionError as exc:
            raise CorruptFileError(f"{path.name} is nested too deeply to parse") from exc
        depth = _depth(data, limits.max_json_depth)
        out = Extracted(methods=["json"], metadata={"encoding": encoding, "max_depth": depth,
                                                     "top_level_type": type(data).__name__})
        _note_encoding(out, encoding)
        records: list[tuple[str, str]] = []
        _flatten(data, "$", records)
        # One section per JSON container: its scalar members, each line carrying its own full path.
        # The section's heading_path is the container's complete JSON path, e.g. "$.student.address".
        i = 0
        while i < len(records):
            container = records[i][0]
            j = i
            while j < len(records) and records[j][0] == container and j - i < JSON_LINES_PER_SECTION:
                j += 1
            out.sections.append(Section(kind="text", text="\n".join(line for _, line in records[i:j]),
                                        method="json", ref=SourceRef(kind="section", heading_path=[container])))
            i = j
        return out


def _depth(data: Any, limit: int) -> int:
    """Maximum nesting depth, computed iteratively; raises if it exceeds ``limit``."""
    deepest = 0
    stack: list[tuple[Any, int]] = [(data, 1)]
    while stack:
        node, d = stack.pop()
        deepest = max(deepest, d)
        if d > limit:
            raise FileTooLargeError(f"JSON nesting depth exceeds limit max_json_depth={limit}")
        if isinstance(node, dict):
            stack.extend((v, d + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, d + 1) for v in node)
    return deepest


_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _member(path: str, key: str) -> str:
    return f"{path}.{key}" if _IDENT.match(key) else f"{path}[{json.dumps(key, ensure_ascii=False)}]"


def _flatten(value: Any, root: str, records: list[tuple[str, str]]) -> None:
    """Depth-first, document order. Each record is (path of the containing object/array, "path = value")."""
    stack: list[tuple[str, str, Any]] = [(root, root, value)]
    while stack:
        parent, path, node = stack.pop()
        if isinstance(node, dict):
            if not node:
                records.append((parent, f"{path} = {{}}"))
            stack.extend(reversed([(path, _member(path, str(k)), v) for k, v in node.items()]))
        elif isinstance(node, list):
            if not node:
                records.append((parent, f"{path} = []"))
            stack.extend(reversed([(path, f"{path}[{i}]", v) for i, v in enumerate(node)]))
        else:
            records.append((parent, f"{path} = {json.dumps(node, ensure_ascii=False)}"))
