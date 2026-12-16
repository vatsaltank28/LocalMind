"""Engine guarantees: originals untouched, SHA-256 dedup, limits, corrupt input, paths."""

from __future__ import annotations

import os
import stat
import zipfile
from pathlib import Path

import pytest

from localmind import (
    CorruptFileError,
    FileTooLargeError,
    Limits,
    LocalMindError,
    UnsupportedFileTypeError,
    extract_file,
)
from localmind.engine import ExtractionCache, sha256_file

ALL_SAMPLES = ["sample_pdf", "sample_docx", "sample_pptx", "sample_xlsx", "sample_md", "sample_csv",
               "sample_json", "sample_png", "scanned_pdf"]


@pytest.mark.parametrize("fixture", ALL_SAMPLES)
def test_original_file_is_never_modified(fixture, request, tmp_path):
    path: Path = request.getfixturevalue(fixture)
    before_hash, before_stat = sha256_file(path), path.stat()
    siblings = sorted(p.name for p in path.parent.iterdir())
    extract_file(path, cache=ExtractionCache(tmp_path / "cache"))
    after = path.stat()
    assert sha256_file(path) == before_hash
    assert after.st_mtime_ns == before_stat.st_mtime_ns and after.st_size == before_stat.st_size
    # nothing was written next to the original (the cache dir lives elsewhere)
    assert sorted(p.name for p in path.parent.iterdir() if p.name != "cache") == \
        [n for n in siblings if n != "cache"]


def test_read_only_original_can_be_extracted(sample_docx: Path):
    os.chmod(sample_docx, stat.S_IREAD)
    try:
        assert extract_file(sample_docx).sections
    finally:
        os.chmod(sample_docx, stat.S_IREAD | stat.S_IWRITE)


def test_unchanged_pdf_is_not_extracted_twice(sample_pdf: Path, tmp_path: Path, monkeypatch):
    cache = ExtractionCache(tmp_path / "cache")
    first = extract_file(sample_pdf, cache=cache)
    assert first.from_cache is False

    from localmind.extractors.pdf import PdfExtractor

    def boom(*_a, **_k):
        raise AssertionError("extractor must not run for an unchanged file")

    monkeypatch.setattr(PdfExtractor, "extract", boom)
    second = extract_file(sample_pdf, cache=cache)
    assert second.from_cache is True
    assert second.source.sha256 == first.source.sha256
    assert second.sections == first.sections


def test_same_bytes_under_another_name_hits_cache(sample_pdf: Path, tmp_path: Path):
    cache = ExtractionCache(tmp_path / "cache")
    extract_file(sample_pdf, cache=cache)
    copy = tmp_path / "renamed copy.pdf"
    copy.write_bytes(sample_pdf.read_bytes())
    r = extract_file(copy, cache=cache)
    assert r.from_cache is True and r.source.filename == "renamed copy.pdf"


def test_changed_file_is_extracted_again(sample_md: Path, tmp_path: Path):
    cache = ExtractionCache(tmp_path / "cache")
    extract_file(sample_md, cache=cache)
    sample_md.write_text("# Changed\n\nNew body.\n", encoding="utf-8")
    r = extract_file(sample_md, cache=cache)
    assert r.from_cache is False and "New body." in r.text


def test_reprocess_and_option_changes_bypass_cache(sample_png: Path, tmp_path: Path):
    cache = ExtractionCache(tmp_path / "cache")
    extract_file(sample_png, cache=cache, limits=Limits(ocr=False))
    assert extract_file(sample_png, cache=cache, limits=Limits(ocr=False)).from_cache
    assert not extract_file(sample_png, cache=cache, limits=Limits(ocr=False), reprocess=True).from_cache
    assert not extract_file(sample_png, cache=cache, limits=Limits(ocr=True)).from_cache


def test_corrupt_cache_entry_is_ignored(sample_csv: Path, tmp_path: Path):
    cache = ExtractionCache(tmp_path / "cache")
    extract_file(sample_csv, cache=cache)
    for entry in (tmp_path / "cache").rglob("*.json"):
        entry.write_text("{not json", encoding="utf-8")
    assert extract_file(sample_csv, cache=cache).from_cache is False


def test_sha256_matches_hashlib(sample_pdf: Path):
    import hashlib

    assert sha256_file(sample_pdf) == hashlib.sha256(sample_pdf.read_bytes()).hexdigest()


# ----------------------------------------------------------------------------- bad input


def test_oversized_file_rejected(sample_pdf: Path):
    with pytest.raises(FileTooLargeError, match="max_file_bytes"):
        extract_file(sample_pdf, limits=Limits(max_file_bytes=100))


@pytest.mark.parametrize("name,payload", [
    ("broken.pdf", b"%PDF-1.7\n this is not really a pdf \n%%EOF"),
    ("fake.pdf", b"hello, I am text"),
    ("fake.docx", b"plain text pretending"),
    ("truncated.xlsx", b"PK\x03\x04garbage"),
    ("broken.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 20),
    ("bad.json", b'{"a": [1, 2,'),
    ("binary.txt", b"abc\x00\x01\x02def"),
])
def test_corrupt_files_raise_clean_error(tmp_path: Path, name: str, payload: bytes):
    path = tmp_path / name
    path.write_bytes(payload)
    with pytest.raises(CorruptFileError) as info:
        extract_file(path)
    assert name in str(info.value)


def test_encrypted_pdf_reports_password(tmp_path: Path):
    from reportlab.pdfgen import canvas

    path = tmp_path / "secret.pdf"
    c = canvas.Canvas(str(path), encrypt="hunter2")
    c.drawString(100, 750, "classified")
    c.save()
    with pytest.raises(CorruptFileError, match="password"):
        extract_file(path)


def test_zip_bomb_office_file_rejected(tmp_path: Path):
    path = tmp_path / "bomb.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"0" * (20 * 1024 * 1024))
    with pytest.raises(FileTooLargeError, match="compression ratio"):
        extract_file(path)


def test_decompression_bomb_image_rejected(tmp_path: Path):
    from PIL import Image

    path = tmp_path / "huge.png"
    Image.new("1", (5000, 5000)).save(path)
    with pytest.raises(FileTooLargeError, match="max_image_pixels"):
        extract_file(path, limits=Limits(max_image_pixels=1_000_000))


def test_json_depth_limit(tmp_path: Path):
    path = tmp_path / "deep.json"
    path.write_text("[" * 300 + "]" * 300, encoding="utf-8")
    with pytest.raises((FileTooLargeError, CorruptFileError)):
        extract_file(path, limits=Limits(max_json_depth=100))


def test_unsupported_type(tmp_path: Path):
    path = tmp_path / "archive.rar"
    path.write_bytes(b"Rar!")
    with pytest.raises(UnsupportedFileTypeError, match="Supported"):
        extract_file(path)


def test_missing_file_and_directory(tmp_path: Path):
    with pytest.raises(LocalMindError, match="not found"):
        extract_file(tmp_path / "nope.pdf")
    with pytest.raises(LocalMindError, match="not a regular file"):
        extract_file(tmp_path)


def test_empty_text_file_is_ok(tmp_path: Path):
    path = tmp_path / "empty.txt"
    path.write_bytes(b"")
    r = extract_file(path)
    assert r.sections == [] and r.status == "ok"


def test_unicode_and_space_paths(sample_md: Path, tmp_path: Path):
    target = tmp_path / "नोट्स folder" / "résumé notes (v2).md"
    target.parent.mkdir()
    target.write_bytes(sample_md.read_bytes())
    r = extract_file(str(target))
    assert r.source.filename == "résumé notes (v2).md"


@pytest.mark.skipif(os.name != "nt", reason="Windows path forms")
def test_windows_path_forms(sample_md: Path):
    forward = str(sample_md).replace("\\", "/")
    assert extract_file(forward).source.sha256 == extract_file(str(sample_md)).source.sha256


def test_error_messages_do_not_leak_content(tmp_path: Path):
    path = tmp_path / "leak.json"
    path.write_text('{"password": "SUPERSECRET", ', encoding="utf-8")
    with pytest.raises(CorruptFileError) as info:
        extract_file(path)
    assert "SUPERSECRET" not in str(info.value)
