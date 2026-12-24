"""Optional OCR through the Tesseract program (via pytesseract).

OCR returns the text it can see. It does not understand what a diagram or photo means, and
LocalMind never claims otherwise.
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image

from localmind.errors import install_command

_WINDOWS_DEFAULTS = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)
# Homebrew's standard prefixes. Apps started from the macOS GUI (Claude Desktop launching the MCP server, for
# example) get a minimal PATH without them, so PATH lookup alone misses a normal Homebrew install.
_MACOS_DEFAULTS = (
    "/opt/homebrew/bin/tesseract",  # Apple Silicon
    "/usr/local/bin/tesseract",     # Intel
)


def _default_locations(platform: str) -> tuple[str, ...]:
    if platform == "win32":
        return _WINDOWS_DEFAULTS
    if platform == "darwin":
        return _MACOS_DEFAULTS
    return ()


def _is_executable(path: str) -> bool:
    return Path(path).is_file() and (sys.platform == "win32" or os.access(path, os.X_OK))

@dataclass
class OcrBlock:
    text: str
    bbox: tuple[int, int, int, int]
    confidence: float


@lru_cache(maxsize=1)
def find_tesseract() -> str | None:
    """Locate the Tesseract executable, checking only fixed places (never a filesystem search):

    1. $LOCALMIND_TESSERACT_CMD, if it names an existing file;
    2. PATH;
    3. the standard install locations for this platform (Windows installer folders, Homebrew on macOS).
    """
    env = os.environ.get("LOCALMIND_TESSERACT_CMD")
    if env and Path(env).is_file():
        return env
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in _default_locations(sys.platform):
        if _is_executable(candidate):
            return candidate
    return None

def ocr_status() -> tuple[bool, str]:
    """(available, human-readable reason)."""
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False, f"pytesseract is not installed ({install_command('ocr')})"
    if find_tesseract() is None:
        return False, "the Tesseract program was not found (see docs/supported-formats.md, 'OCR setup')"
    return True, "ok"


def _pytesseract() -> Any:
    import pytesseract

    cmd = find_tesseract()
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
    return pytesseract


def ocr_image(image: Image.Image, lang: str = "eng") -> list[OcrBlock]:
    """OCR an image and return text blocks with bounding boxes and mean confidence."""
    pt = _pytesseract()
    img = image.convert("RGB") if image.mode not in ("RGB", "L") else image
    scale = 1
    if img.width < 1000:  # small screenshots OCR much better when upscaled
        scale = 2
        img = img.resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS)
    data = pt.image_to_data(img, lang=lang, output_type=pt.Output.DICT)
    blocks: dict[tuple[int, int, int], dict[str, Any]] = {}
    for i, word in enumerate(data["text"]):
        word = (word or "").strip()
        conf = float(data["conf"][i])
        if not word or conf < 0:
            continue
        key = (data["page_num"][i], data["block_num"][i], data["par_num"][i])
        b = blocks.setdefault(key, {"lines": {}, "boxes": [], "confs": []})
        b["lines"].setdefault(data["line_num"][i], []).append(word)
        b["boxes"].append((data["left"][i], data["top"][i], data["width"][i], data["height"][i]))
        b["confs"].append(conf)
    result: list[OcrBlock] = []
    for b in blocks.values():
        text = "\n".join(" ".join(words) for _, words in sorted(b["lines"].items()))
        xs = [x for x, _, _, _ in b["boxes"]]
        ys = [y for _, y, _, _ in b["boxes"]]
        x2 = [x + w for x, _, w, _ in b["boxes"]]
        y2 = [y + h for _, y, _, h in b["boxes"]]
        bbox = (min(xs) // scale, min(ys) // scale, (max(x2) - min(xs)) // scale, (max(y2) - min(ys)) // scale)
        result.append(OcrBlock(text=text, bbox=bbox, confidence=round(sum(b["confs"]) / len(b["confs"]), 1)))
    return result
