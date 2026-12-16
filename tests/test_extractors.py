"""Per-format extraction: content, structure, metadata and source references."""

from __future__ import annotations

from pathlib import Path

from conftest import requires_ocr
from localmind import Limits, extract_file


def _texts(result, kind=None):
    return [s.text for s in result.sections if kind is None or s.kind == kind]


# ----------------------------------------------------------------------------- PDF


def test_pdf_text_pages_and_metadata(sample_pdf: Path):
    r = extract_file(sample_pdf)
    assert r.status == "ok"
    assert r.source.file_type == "pdf"
    assert r.metadata["page_count"] == 2
    assert r.metadata["pdf_title"] == "Networking Notes"
    assert r.metadata["pdf_author"] == "Test Author"
    page1 = [s for s in r.sections if s.kind == "text" and s.ref.page == 1]
    page2 = [s for s in r.sections if s.kind == "text" and s.ref.page == 2]
    assert "Slow start doubles the congestion window" in page1[0].text
    assert "OSPF is a link-state routing protocol" in page2[0].text
    assert page1[0].ref.label() == "p. 1"


def test_pdf_headings_and_tables(sample_pdf: Path):
    r = extract_file(sample_pdf)
    headings = {(s.text, s.ref.page) for s in r.sections if s.kind == "heading"}
    assert ("TCP Congestion Control", 1) in headings
    assert ("Routing", 2) in headings
    tables = [s for s in r.sections if s.kind == "table"]
    assert tables and tables[0].ref.page == 1
    assert tables[0].rows[0] == ["Algorithm", "Window growth"]
    assert "| Slow start | Exponential |" in tables[0].text


def test_pdf_page_limit_is_reported_not_silent(sample_pdf: Path):
    r = extract_file(sample_pdf, limits=Limits(max_pdf_pages=1))
    assert r.status == "partial"
    assert not any(s.ref.page == 2 for s in r.sections)
    assert any("pages 2–2 were not extracted" in w for w in r.warnings)


def test_scanned_pdf_without_ocr_warns(scanned_pdf: Path):
    r = extract_file(scanned_pdf, limits=Limits(ocr=False))
    assert r.status == "partial"
    assert any("look scanned" in w and "pages 1" in w for w in r.warnings)


@requires_ocr
def test_scanned_pdf_ocr(scanned_pdf: Path):
    r = extract_file(scanned_pdf)
    assert "ocr" in r.methods
    text = " ".join(_texts(r, "ocr")).lower()
    assert "invoice" in text and "4471" in text
    ocr = next(s for s in r.sections if s.kind == "ocr")
    assert ocr.ref.page == 1 and ocr.ref.bbox is not None and ocr.confidence is not None


# ----------------------------------------------------------------------------- Office


def test_docx_headings_paragraphs_tables(sample_docx: Path):
    r = extract_file(sample_docx)
    assert r.metadata["title"] == "Project Plan"
    assert "Scope" in _texts(r, "heading")
    body = next(s for s in r.sections if s.kind == "text" and "extraction engine" in s.text)
    assert body.ref.heading_path == ["Project Plan", "Scope"]
    assert body.ref.paragraph_start is not None
    risk = next(s for s in r.sections if s.kind == "text" and "OCR quality depends" in s.text)
    assert risk.ref.heading_path == ["Project Plan", "Scope", "Risks"]
    table = next(s for s in r.sections if s.kind == "table")
    assert table.rows == [["Risk", "Owner"], ["OCR quality", "Asha"]]
    assert any("Confidential draft" in t for t in _texts(r))


def test_pptx_slides_tables_notes(sample_pptx: Path):
    r = extract_file(sample_pptx)
    assert r.metadata["slide_count"] == 2
    title = next(s for s in r.sections if s.kind == "heading" and s.text == "Quarterly Review")
    assert title.ref.slide == 1 and title.ref.label() == "slide 1"
    assert any("Revenue grew 12 percent" in s.text and s.ref.slide == 1 for s in r.sections)
    notes = next(s for s in r.sections if s.kind == "notes")
    assert notes.text == "Mention the new region." and notes.ref.slide == 1
    table = next(s for s in r.sections if s.kind == "table")
    assert table.ref.slide == 2 and table.rows[1] == ["North", "1.2M"]


def test_xlsx_sheets_headers_coordinates(sample_xlsx: Path):
    r = extract_file(sample_xlsx)
    assert r.metadata["sheet_names"] == "Budget, Notes"
    header = next(s for s in r.sections if s.kind == "heading" and s.ref.sheet == "Budget")
    assert "Item | Cost | Owner" in header.text and header.ref.cell_range == "A1:C1"
    rows = next(s for s in r.sections if s.kind == "text" and s.ref.sheet == "Budget")
    assert "Row 2: Item=Laptops | Cost=4200 | Owner=IT" in rows.text
    assert rows.ref.cell_range == "A2:C3"
    assert rows.ref.label() == "Budget!A2:C3"
    notes = next(s for s in r.sections if s.kind == "text" and s.ref.sheet == "Notes")
    assert "Row 4:" in notes.text and "Approved by finance" in notes.text


# ----------------------------------------------------------------------------- Text formats


def test_markdown_sections_and_fences(sample_md: Path):
    r = extract_file(sample_md)
    assert _texts(r, "heading") == ["Guide", "Install", "Usage"]
    install = next(s for s in r.sections if s.kind == "text" and "Run the installer" in s.text)
    assert install.ref.heading_path == ["Guide", "Install"]
    assert install.ref.line_start == 6
    assert any("# not a heading" in t for t in _texts(r, "text"))


def test_txt_keeps_every_line(tmp_path: Path):
    path = tmp_path / "long.txt"
    lines = [f"line {i} content" for i in range(1, 1001)]
    path.write_text("\n".join(lines), encoding="utf-8")
    r = extract_file(path)
    joined = "\n".join(_texts(r))
    assert all(f"line {i} content" in joined for i in (1, 500, 1000))
    assert r.sections[0].ref.line_start == 1
    assert r.sections[-1].ref.line_end == 1000


def test_txt_non_utf8_encoding(tmp_path: Path):
    path = tmp_path / "legacy.txt"
    path.write_bytes("Café crème brûlée, très bon. Déjà vu.".encode("cp1252"))
    r = extract_file(path)
    assert "Café crème brûlée" in r.text


def test_csv_rows_with_row_numbers(sample_csv: Path):
    r = extract_file(sample_csv)
    assert r.metadata["column_count"] == 3
    rows = next(s for s in r.sections if s.kind == "text")
    assert "Row 2: name=Asha | city=Pune | score=9" in rows.text
    assert "Row 5: name=Meera" in rows.text  # blank row 4 skipped, numbering preserved
    assert rows.ref.label() == "rows 2–5"


def test_json_flattened_paths(sample_json: Path):
    r = extract_file(sample_json)
    text = r.text
    assert "$.server.host = \"localhost\"" in text
    assert "$.server.ports[1] = 443" in text
    assert "$.debug = false" in text
    paths = {s.ref.heading_path[0] for s in r.sections}
    assert paths == {"$", "$.server", "$.server.ports"}


def test_json_nested_values_keep_full_path(tmp_path: Path):
    path = tmp_path / "student.json"
    path.write_text('{"student": {"name": "Asha", "address": {"city": "Pune", "pin": "411001"}, '
                    '"odd key": {"a b": 1}}}', encoding="utf-8")
    r = extract_file(path)
    city = next(s for s in r.sections if "city" in s.text)
    assert city.ref.heading_path == ["$.student.address"]
    assert '$.student.address.city = "Pune"' in city.text
    assert city.ref.label() == "$.student.address"
    odd = next(s for s in r.sections if "a b" in s.text)
    assert odd.ref.heading_path == ['$.student["odd key"]']
    assert '$.student["odd key"]["a b"] = 1' in odd.text


# ----------------------------------------------------------------------------- Images


def test_image_metadata_without_ocr(sample_png: Path):
    r = extract_file(sample_png, limits=Limits(ocr=False))
    assert r.metadata["format"] == "PNG" and r.metadata["width"] == 1400
    assert r.status == "partial"
    assert any("no text was extracted" in w for w in r.warnings)


@requires_ocr
def test_image_ocr_text_and_regions(sample_png: Path):
    r = extract_file(sample_png)
    assert r.status == "ok"
    text = " ".join(_texts(r, "ocr")).lower()
    assert "circuit breaker" in text and "32" in text
    block = r.sections[0]
    assert block.ref.kind == "region" and block.ref.bbox is not None


def test_markdown_rendering_has_anchors(sample_pptx: Path):
    md = extract_file(sample_pptx).to_markdown()
    assert md.startswith("# review.pptx")
    assert "## [slide 1]" in md and "## [slide 2]" in md
    assert "_Speaker notes:_" in md
