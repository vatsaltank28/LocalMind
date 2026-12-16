"""DOCX, PPTX and XLSX extraction with python-docx, python-pptx and openpyxl."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from localmind.errors import CorruptFileError
from localmind.extractors.base import Extracted, check_zip_container, markdown_table
from localmind.limits import Limits
from localmind.models import MetaValue, Section, SourceRef

XLSX_ROWS_PER_SECTION = 50


def _meta(value: Any) -> MetaValue:
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def _core_properties(props: Any, out: Extracted) -> None:
    for key in ("title", "subject", "author", "keywords", "created", "modified", "last_modified_by"):
        value = getattr(props, key, None)
        if value not in (None, ""):
            out.metadata[key] = _meta(value)


# --------------------------------------------------------------------------- DOCX


class DocxExtractor:
    name = "docx"
    version = "1"
    file_type = "docx"
    extensions: tuple[str, ...] = (".docx",)

    def extract(self, path: Path, limits: Limits) -> Extracted:
        check_zip_container(path, limits)
        import docx
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        try:
            document = docx.Document(str(path))
        except Exception as exc:
            raise CorruptFileError(f"{path.name} could not be opened as DOCX ({type(exc).__name__})") from exc
        out = Extracted(methods=["docx"])
        _core_properties(document.core_properties, out)

        heading_path: list[str] = []
        title: list[str] = []
        levels: list[str] = []
        buf: list[str] = []
        buf_start = 0
        para_no = 0
        table_no = 0

        def flush(end: int) -> None:
            nonlocal buf
            text = "\n\n".join(buf).strip()
            if text:
                out.sections.append(Section(
                    kind="text", text=text, method="docx",
                    ref=SourceRef(kind="section", heading_path=list(heading_path),
                                  paragraph_start=buf_start, paragraph_end=end),
                ))
            buf = []

        for child in document.element.body.iterchildren():
            if child.tag == qn("w:p"):
                para_no += 1
                para = Paragraph(child, document)
                text = para.text.strip()
                level = _heading_level(para)
                if level is not None and text:
                    flush(para_no - 1)
                    if level == 0:  # document title sits above every Heading level
                        title[:] = [text]
                        levels.clear()
                    else:
                        levels[:] = levels[: level - 1] + [text]
                    heading_path[:] = title + levels
                    out.sections.append(Section(
                        kind="heading", text=text, method="docx",
                        ref=SourceRef(kind="section", heading_path=list(heading_path),
                                      paragraph_start=para_no, paragraph_end=para_no),
                    ))
                elif text:
                    if not buf:
                        buf_start = para_no
                    buf.append(text)
            elif child.tag == qn("w:tbl"):
                flush(para_no)
                table_no += 1
                rows = [[cell.text.strip() for cell in row.cells] for row in Table(child, document).rows]
                rows = [_dedupe_merged(r) for r in rows]
                if rows:
                    out.sections.append(Section(
                        kind="table", text=markdown_table(rows), rows=rows, method="docx",
                        ref=SourceRef(kind="section", heading_path=list(heading_path) + [f"Table {table_no}"]),
                    ))
        flush(para_no)
        out.metadata["paragraph_count"] = para_no
        out.metadata["table_count"] = table_no

        # Text boxes are not reachable through document.paragraphs; read them explicitly.
        boxes = ["".join(t.text or "" for t in tb.iter(qn("w:t")))
                 for tb in document.element.body.iter(qn("w:txbxContent"))]
        boxes = [b.strip() for b in boxes if b.strip()]
        if boxes:
            out.sections.append(Section(kind="text", text="\n\n".join(boxes), method="docx",
                                        ref=SourceRef(kind="section", heading_path=["Text boxes"])))
        for label, items in (("Header", _hf(document, "header")), ("Footer", _hf(document, "footer"))):
            if items:
                out.sections.append(Section(kind="text", text="\n".join(items), method="docx",
                                            ref=SourceRef(kind="section", heading_path=[label])))
        parts = {str(p.partname) for p in document.part.package.iter_parts()}
        for part, what in (("/word/footnotes.xml", "footnotes"), ("/word/endnotes.xml", "endnotes"),
                           ("/word/comments.xml", "comments")):
            if part in parts:
                out.warnings.append(f"this document contains {what}, which are not extracted in this version")
        return out


def _heading_level(para: Any) -> int | None:
    name = (para.style.name if para.style is not None else "") or ""
    if name == "Title":
        return 0
    if name.startswith("Heading"):
        suffix = name.removeprefix("Heading").strip()
        return int(suffix) if suffix.isdigit() else 1
    return None


def _dedupe_merged(row: list[str]) -> list[str]:
    """python-docx repeats a merged cell's text in every grid column it spans; keep it once."""
    result: list[str] = []
    for cell in row:
        if result and cell and cell == result[-1]:
            result.append("")
        else:
            result.append(cell)
    return result


def _hf(document: Any, attr: str) -> list[str]:
    seen: list[str] = []
    for section in document.sections:
        part = getattr(section, attr)
        if part is None or part.is_linked_to_previous:
            continue
        text = "\n".join(p.text.strip() for p in part.paragraphs if p.text.strip())
        if text and text not in seen:
            seen.append(text)
    return seen


# --------------------------------------------------------------------------- PPTX


class PptxExtractor:
    name = "pptx"
    version = "1"
    file_type = "pptx"
    extensions: tuple[str, ...] = (".pptx",)

    def extract(self, path: Path, limits: Limits) -> Extracted:
        check_zip_container(path, limits)
        from pptx import Presentation

        try:
            prs = Presentation(str(path))
        except Exception as exc:
            raise CorruptFileError(f"{path.name} could not be opened as PPTX ({type(exc).__name__})") from exc
        out = Extracted(methods=["pptx"])
        _core_properties(prs.core_properties, out)
        pictures = 0
        for number, slide in enumerate(prs.slides, start=1):
            ref = SourceRef(kind="slide", slide=number)
            title_shape = slide.shapes.title
            title = title_shape.text_frame.text.strip() if title_shape is not None else ""
            if title:
                out.sections.append(Section(kind="heading", text=title, ref=ref, method="pptx"))
            texts: list[str] = []
            for shape in _walk(slide.shapes):
                if title_shape is not None and shape.shape_id == title_shape.shape_id:
                    continue
                if shape.shape_type == 13:  # MSO_SHAPE_TYPE.PICTURE
                    pictures += 1
                if getattr(shape, "has_table", False) and shape.has_table:
                    rows = [[c.text.strip() for c in r.cells] for r in shape.table.rows]
                    out.sections.append(Section(kind="table", text=markdown_table(rows), rows=rows,
                                                ref=ref, method="pptx"))
                elif getattr(shape, "has_chart", False) and shape.has_chart:
                    out.sections.append(Section(kind="chart", text=_chart_text(shape.chart), ref=ref,
                                                method="pptx"))
                elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                    text = shape.text_frame.text.strip()
                    if text:
                        texts.append(text)
            if texts:
                out.sections.append(Section(kind="text", text="\n\n".join(texts), ref=ref, method="pptx"))
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                notes = slide.notes_slide.notes_text_frame.text.strip()
                if notes:
                    out.sections.append(Section(kind="notes", text=notes, ref=ref, method="pptx"))
        out.metadata["slide_count"] = len(prs.slides)
        out.metadata["picture_count"] = pictures
        if pictures:
            out.warnings.append(
                f"{pictures} picture(s) on slides were not OCRed (image extraction from slides is not in v0.1)"
            )
        return out


def _walk(shapes: Any) -> Any:
    for shape in shapes:
        if shape.shape_type == 6:  # MSO_SHAPE_TYPE.GROUP
            yield from _walk(shape.shapes)
        else:
            yield shape


def _chart_text(chart: Any) -> str:
    lines: list[str] = []
    try:
        if chart.has_title and chart.chart_title.has_text_frame:
            lines.append(f"Chart: {chart.chart_title.text_frame.text.strip()}")
        else:
            lines.append("Chart")
        plot = chart.plots[0] if len(chart.plots) else None
        categories = [str(c) for c in plot.categories] if plot is not None else []
        for series in chart.series:
            values = list(series.values)
            pairs = ", ".join(
                f"{categories[i] if i < len(categories) else i + 1}={v}" for i, v in enumerate(values)
            )
            lines.append(f"Series {series.name}: {pairs}")
    except Exception as exc:  # chart XML varies a lot; keep what we have
        lines.append(f"(chart data could not be fully read: {type(exc).__name__})")
    return "\n".join(lines)


# --------------------------------------------------------------------------- XLSX


class XlsxExtractor:
    name = "xlsx"
    version = "1"
    file_type = "xlsx"
    extensions: tuple[str, ...] = (".xlsx", ".xlsm")

    def extract(self, path: Path, limits: Limits) -> Extracted:
        check_zip_container(path, limits)
        import openpyxl
        from openpyxl.utils import get_column_letter

        try:
            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        except Exception as exc:
            raise CorruptFileError(f"{path.name} could not be opened as XLSX ({type(exc).__name__})") from exc
        out = Extracted(methods=["xlsx"])
        _core_properties(wb.properties, out)
        cells_seen = 0
        stopped = False
        try:
            out.metadata["sheet_names"] = ", ".join(wb.sheetnames)
            for ws in wb.worksheets:
                if stopped:
                    out.warnings.append(f"sheet {ws.title!r} was not extracted: max_sheet_cells reached")
                    continue
                ws.reset_dimensions()  # do not trust stored dimensions in read-only mode
                header: list[str] | None = None
                header_row = 0
                block: list[str] = []
                block_first: int = 0
                block_last: int = 0
                max_col = 0
                for row in ws.iter_rows():
                    values = [(c.value, getattr(c, "column", None)) for c in row]
                    if not any(v not in (None, "") for v, _ in values):
                        continue
                    rownum: int = next(int(c.row) for c in row if getattr(c, "row", None))
                    cells_seen += len(values)
                    if cells_seen > limits.max_sheet_cells:
                        out.warnings.append(
                            f"sheet {ws.title!r}: rows from {rownum} on were not extracted "
                            f"(limit max_sheet_cells={limits.max_sheet_cells})"
                        )
                        stopped = True
                        break
                    cols: list[int] = [col for v, col in values if col is not None and v not in (None, "")]
                    max_col = max([max_col, *cols])
                    if header is None:
                        header = [_xl(v) for v, _ in values]
                        header_row = rownum
                        out.sections.append(Section(
                            kind="heading", text=f"Sheet {ws.title}: " + " | ".join(h for h in header if h),
                            method="xlsx",
                            ref=SourceRef(kind="cell", sheet=ws.title,
                                          cell_range=f"A{rownum}:{get_column_letter(max(len(header), 1))}{rownum}"),
                        ))
                        continue
                    pairs = []
                    for value, col in values:
                        if value in (None, "") or col is None:
                            continue
                        name = header[col - 1] if col - 1 < len(header) and header[col - 1] else get_column_letter(col)
                        pairs.append(f"{name}={_xl(value)}")
                    if not block:
                        block_first = rownum
                    block_last = rownum
                    block.append(f"Row {rownum}: " + " | ".join(pairs))
                    if len(block) >= XLSX_ROWS_PER_SECTION:
                        _xl_flush(out, ws.title, block, block_first, block_last, max_col, get_column_letter)
                        block = []
                if block:
                    _xl_flush(out, ws.title, block, block_first, block_last, max_col, get_column_letter)
                if header is None:
                    out.metadata[f"sheet_{ws.title}_empty"] = True
                else:
                    out.metadata[f"sheet_{ws.title}_header_row"] = header_row
        finally:
            wb.close()
        out.metadata["cells_read"] = cells_seen
        out.warnings.append(
            "formula cells show the value saved by the spreadsheet application; "
            "a formula that was never calculated reads as empty"
        )
        return out


def _xl(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    return str(value).replace("\n", " ").strip()


def _xl_flush(out: Extracted, sheet: str, block: list[str], first: int, last: int, max_col: int,
              letter: Any) -> None:
    out.sections.append(Section(
        kind="text", text="\n".join(block), method="xlsx",
        ref=SourceRef(kind="cell", sheet=sheet, cell_range=f"A{first}:{letter(max(max_col, 1))}{last}"),
    ))
