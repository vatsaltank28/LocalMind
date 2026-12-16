"""Resource limits that protect against oversized and malicious files.

When a limit stops extraction part-way, the extractor records a warning naming exactly what was
not extracted. Nothing is dropped silently.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class Limits(BaseModel):
    max_file_bytes: int = Field(default=512 * 1024 * 1024, gt=0, description="Largest file accepted at all.")
    max_pdf_pages: int = Field(default=2000, gt=0)
    max_image_pixels: int = Field(default=100_000_000, gt=0, description="Decompression-bomb guard.")
    max_image_frames: int = Field(default=200, gt=0, description="Pages in a multi-page TIFF.")
    max_sheet_cells: int = Field(default=2_000_000, gt=0, description="Per workbook.")
    max_text_bytes: int = Field(default=200 * 1024 * 1024, gt=0, description="TXT, MD, CSV.")
    max_json_bytes: int = Field(default=64 * 1024 * 1024, gt=0)
    max_json_depth: int = Field(default=200, gt=0)
    max_zip_uncompressed_bytes: int = Field(
        default=2 * 1024 * 1024 * 1024, gt=0, description="DOCX/PPTX/XLSX are zip files: zip-bomb guard."
    )
    max_zip_members: int = Field(default=20_000, gt=0)
    max_zip_ratio: int = Field(default=200, gt=0, description="Largest allowed uncompressed/compressed ratio.")
    pdf_tables: bool = Field(default=True, description="Detect PDF tables with pdfplumber (slower).")
    ocr: bool = Field(default=True, description="Use OCR when Tesseract is available.")
    ocr_lang: str = Field(default="eng", pattern=r"^[A-Za-z0-9_+]{1,64}$")
