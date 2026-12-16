"""PDF extraction: pypdfium2 for text and metadata, pdfplumber for tables and heading detection,
Tesseract OCR only for pages that have no text layer."""

from __future__ import annotations

import logging
import statistics
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from localmind.errors import CorruptFileError
from localmind.extractors.base import Extracted, markdown_table
from localmind.limits import Limits
from localmind.models import Section, SourceRef
from localmind.ocr import ocr_image, ocr_status

log = logging.getLogger(__name__)

MIN_TEXT_CHARS = 25  # a page with less text than this and an image is treated as scanned
OCR_DPI = 300


class PdfExtractor:
    name = "pdf"
    version = "1"
    file_type = "pdf"
    extensions: tuple[str, ...] = (".pdf",)

    def extract(self, path: Path, limits: Limits) -> Extracted:
        out = Extracted()
        try:
            pdf = pdfium.PdfDocument(str(path))
        except pdfium.PdfiumError as exc:
            msg = str(exc).lower()
            if "password" in msg:
                raise CorruptFileError(f"{path.name} is password-protected; LocalMind cannot open it") from exc
            raise CorruptFileError(f"{path.name} could not be opened as a PDF ({exc})") from exc
        try:
            self._extract(pdf, path, limits, out)
        finally:
            pdf.close()
        return out

    def _extract(self, pdf: pdfium.PdfDocument, path: Path, limits: Limits, out: Extracted) -> None:
        page_count = len(pdf)
        out.metadata["page_count"] = page_count
        version = pdf.get_version()
        out.metadata["pdf_version"] = f"{version / 10:.1f}" if version else None
        for key, value in pdf.get_metadata_dict(skip_empty=True).items():
            out.metadata[f"pdf_{key.lower()}"] = value
        last = min(page_count, limits.max_pdf_pages)
        if page_count > last:
            out.warnings.append(
                f"pages {last + 1}–{page_count} were not extracted: limit max_pdf_pages={limits.max_pdf_pages}"
            )
        layout = _PlumberLayout(path, limits, out)
        ocr_ok, ocr_reason = ocr_status() if limits.ocr else (False, "OCR disabled in limits")
        scanned_skipped: list[int] = []
        image_total = 0
        try:
            for index in range(last):
                pageno = index + 1
                page = pdf[index]
                try:
                    textpage = page.get_textpage()
                    text = textpage.get_text_bounded().replace("\r\n", "\n").replace("\r", "\n").strip()
                    textpage.close()
                    images = sum(1 for _ in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=3))
                    image_total += images
                    headings, tables = layout.page(index)
                    for h in headings:
                        out.sections.append(
                            Section(kind="heading", text=h, ref=SourceRef(kind="page", page=pageno),
                                    method="pdf-layout")
                        )
                    if len(text) >= MIN_TEXT_CHARS or (text and images == 0):
                        out.add_method("pdf-text")
                        out.sections.append(
                            Section(kind="text", text=text, ref=SourceRef(kind="page", page=pageno),
                                    method="pdf-text")
                        )
                    elif images > 0:
                        if text:  # keep the little text there is, then try OCR as well
                            out.sections.append(
                                Section(kind="text", text=text, ref=SourceRef(kind="page", page=pageno),
                                        method="pdf-text")
                            )
                        if ocr_ok:
                            self._ocr_page(page, pageno, limits, out)
                        else:
                            scanned_skipped.append(pageno)
                    for rows in tables:
                        out.add_method("pdf-tables")
                        out.sections.append(
                            Section(kind="table", text=markdown_table(rows), rows=rows,
                                    ref=SourceRef(kind="page", page=pageno), method="pdf-tables")
                        )
                finally:
                    page.close()
        finally:
            layout.close()
        out.metadata["image_count"] = image_total
        if scanned_skipped:
            out.warnings.append(
                f"{len(scanned_skipped)} page(s) look scanned (no text layer) and were not OCRed because "
                f"{ocr_reason}: pages {_compact_ranges(scanned_skipped)}"
            )

    def _ocr_page(self, page: Any, pageno: int, limits: Limits, out: Extracted) -> None:
        bitmap = page.render(scale=OCR_DPI / 72)
        image = bitmap.to_pil()
        try:
            blocks = ocr_image(image, limits.ocr_lang)
        except Exception as exc:  # OCR engine failure must not lose the rest of the document
            out.warnings.append(f"OCR failed on page {pageno}: {type(exc).__name__}")
            return
        finally:
            bitmap.close()
        out.add_method("ocr")
        scale = 72 / OCR_DPI
        if not blocks:
            out.warnings.append(f"page {pageno} looks scanned but OCR found no text")
        for b in blocks:
            x, y, w, h = b.bbox  # convert from render pixels back to PDF points
            bbox = (int(x * scale), int(y * scale), int(w * scale), int(h * scale))
            out.sections.append(
                Section(kind="ocr", text=b.text, confidence=b.confidence, method="ocr",
                        ref=SourceRef(kind="region", page=pageno, bbox=bbox))
            )


class _PlumberLayout:
    """Tables and heading candidates from pdfplumber. Failures here degrade to warnings."""

    def __init__(self, path: Path, limits: Limits, out: Extracted) -> None:
        self.out = out
        self.limits = limits
        self.doc: Any = None
        try:
            import pdfplumber

            self.doc = pdfplumber.open(str(path))
        except Exception as exc:
            out.warnings.append(f"table and heading detection unavailable for this file: {type(exc).__name__}")

    def page(self, index: int) -> tuple[list[str], list[list[list[str]]]]:
        if self.doc is None:
            return [], []
        try:
            page = self.doc.pages[index]
            headings = _headings(page)
            tables: list[list[list[str]]] = []
            if self.limits.pdf_tables:
                for table in page.extract_tables():
                    rows = [[(c or "").strip() for c in row] for row in table if row]
                    if len(rows) >= 2 and any(any(c for c in r) for r in rows):
                        tables.append(rows)
            page.flush_cache()
            return headings, tables
        except Exception as exc:
            self.out.warnings.append(f"table/heading detection failed on page {index + 1}: {type(exc).__name__}")
            return [], []

    def close(self) -> None:
        if self.doc is not None:
            self.doc.close()


def _headings(page: Any) -> list[str]:
    """Lines set noticeably larger than the page's body text are treated as headings."""
    words = page.extract_words(extra_attrs=["size"], keep_blank_chars=False, use_text_flow=True)
    if len(words) < 3:
        return []
    body = statistics.median(w["size"] for w in words)
    lines: dict[int, list[dict[str, Any]]] = {}
    for w in words:
        lines.setdefault(round(w["top"]), []).append(w)
    headings: list[str] = []
    for _, ws in sorted(lines.items()):
        size = max(w["size"] for w in ws)
        text = " ".join(w["text"] for w in ws).strip()
        if size >= body * 1.2 and 2 <= len(text) <= 150:
            headings.append(text)
    return headings


def _compact_ranges(pages: list[int]) -> str:
    ranges: list[str] = []
    start = prev = pages[0]
    for p in [*pages[1:], None]:
        if p is not None and p == prev + 1:
            prev = p
            continue
        ranges.append(str(start) if start == prev else f"{start}–{prev}")
        if p is not None:
            start = prev = p
    return ", ".join(ranges)
