"""Synthetic test documents, generated at test time. No private or downloaded files are used."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from localmind.ocr import ocr_status

OCR_AVAILABLE, OCR_REASON = ocr_status()
requires_ocr = pytest.mark.skipif(not OCR_AVAILABLE, reason=f"OCR unavailable: {OCR_REASON}")


def text_image(lines: list[str], size: tuple[int, int] = (1400, 500)) -> Image.Image:
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=56)
    y = 40
    for line in lines:
        draw.text((40, y), line, fill="black", font=font)
        y += 90
    return img


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    path = tmp_path / "networking notes.pdf"
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(str(path), pagesize=A4, title="Networking Notes", author="Test Author")
    story = [
        Paragraph("TCP Congestion Control", styles["Title"]),
        Paragraph(
            "Slow start doubles the congestion window every round trip until it reaches the "
            "slow start threshold. Congestion avoidance then grows the window linearly.",
            styles["BodyText"],
        ),
        Spacer(1, 12),
        Table(
            [["Algorithm", "Window growth"], ["Slow start", "Exponential"], ["Avoidance", "Linear"]],
            style=TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]),
        ),
        PageBreak(),
        Paragraph("Routing", styles["Heading1"]),
        Paragraph("OSPF is a link-state routing protocol that uses Dijkstra's algorithm.", styles["BodyText"]),
    ]
    doc.build(story)
    return path


@pytest.fixture
def scanned_pdf(tmp_path: Path) -> Path:
    """A PDF whose only page is an image of text (no text layer)."""
    path = tmp_path / "scanned.pdf"
    text_image(["Scanned invoice 4471", "Total due 980 dollars"]).save(path, "PDF", resolution=150)
    return path


@pytest.fixture
def sample_png(tmp_path: Path) -> Path:
    path = tmp_path / "screenshot.png"
    text_image(["Circuit breaker rating", "Maximum load 32 amps"]).save(path)
    return path


@pytest.fixture
def sample_docx(tmp_path: Path) -> Path:
    import docx

    d = docx.Document()
    d.core_properties.title = "Project Plan"
    d.add_heading("Project Plan", level=0)
    d.add_heading("Scope", level=1)
    d.add_paragraph("The project covers the extraction engine.")
    d.add_paragraph("It excludes the user interface.")
    d.add_heading("Risks", level=2)
    d.add_paragraph("OCR quality depends on scan resolution.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Risk", "Owner"
    t.cell(1, 0).text, t.cell(1, 1).text = "OCR quality", "Asha"
    d.sections[0].header.paragraphs[0].text = "Confidential draft"
    path = tmp_path / "plan.docx"
    d.save(str(path))
    return path


@pytest.fixture
def sample_pptx(tmp_path: Path) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Quarterly Review"
    s1.placeholders[1].text = "Revenue grew 12 percent"
    s1.notes_slide.notes_text_frame.text = "Mention the new region."
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "Targets"
    table = s2.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(1)).table
    table.cell(0, 0).text, table.cell(0, 1).text = "Region", "Target"
    table.cell(1, 0).text, table.cell(1, 1).text = "North", "1.2M"
    path = tmp_path / "review.pptx"
    prs.save(str(path))
    return path


@pytest.fixture
def sample_xlsx(tmp_path: Path) -> Path:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["Item", "Cost", "Owner"])
    ws.append(["Laptops", 4200, "IT"])
    ws.append(["Training", 900, "HR"])
    ws2 = wb.create_sheet("Notes")
    ws2["B3"] = "Owner"
    ws2["B4"] = "Approved by finance"
    path = tmp_path / "budget.xlsx"
    wb.save(str(path))
    return path


@pytest.fixture
def sample_md(tmp_path: Path) -> Path:
    path = tmp_path / "guide.md"
    path.write_text(
        "# Guide\n\nIntro text.\n\n## Install\n\nRun the installer.\n\n```bash\n# not a heading\n```\n\n"
        "## Usage\n\nUse it daily.\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def sample_csv(tmp_path: Path) -> Path:
    path = tmp_path / "people.csv"
    path.write_text("name,city,score\nAsha,Pune,9\nRavi,Delhi,7\n,,\nMeera,Surat,8\n", encoding="utf-8")
    return path


@pytest.fixture
def sample_json(tmp_path: Path) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"server": {"host": "localhost", "ports": [80, 443]}, "debug": False}),
                    encoding="utf-8")
    return path
