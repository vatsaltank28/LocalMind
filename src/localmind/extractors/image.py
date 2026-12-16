"""Image extraction: metadata with Pillow, text with optional Tesseract OCR.

OCR reads the text it can see. It does not describe photos, diagrams or charts. Visual
descriptions need an opt-in vision provider (a later phase).
"""

from __future__ import annotations

import warnings
from pathlib import Path

from PIL import ExifTags, Image, ImageOps, ImageSequence, UnidentifiedImageError

from localmind.errors import CorruptFileError, FileTooLargeError
from localmind.extractors.base import Extracted
from localmind.limits import Limits
from localmind.models import Section, SourceRef
from localmind.ocr import ocr_image, ocr_status

_EXIF_KEEP = {"DateTime", "DateTimeOriginal", "Make", "Model", "Software", "Orientation", "Artist",
              "ImageDescription"}


class ImageExtractor:
    name = "image"
    version = "1"
    file_type = "image"
    extensions: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp")

    def extract(self, path: Path, limits: Limits) -> Extracted:
        out = Extracted()
        previous_limit = Image.MAX_IMAGE_PIXELS  # Pillow's limit is global; restore it afterwards
        Image.MAX_IMAGE_PIXELS = limits.max_image_pixels
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(path) as probe:
                    probe.verify()  # detects truncated/corrupt data
                with Image.open(path) as img:
                    self._extract(img, limits, out)
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise FileTooLargeError(
                f"{path.name} has too many pixels (limit max_image_pixels={limits.max_image_pixels})"
            ) from exc
        except (UnidentifiedImageError, OSError, SyntaxError) as exc:
            raise CorruptFileError(f"{path.name} could not be read as an image ({type(exc).__name__})") from exc
        finally:
            Image.MAX_IMAGE_PIXELS = previous_limit
        return out

    def _extract(self, img: Image.Image, limits: Limits, out: Extracted) -> None:
        out.add_method("image-metadata")
        out.metadata.update({"format": img.format, "width": img.width, "height": img.height, "mode": img.mode})
        frames = getattr(img, "n_frames", 1)
        out.metadata["frames"] = frames
        exif = img.getexif()
        for tag_id, value in exif.items():
            tag = ExifTags.TAGS.get(tag_id, str(tag_id))
            if tag in _EXIF_KEEP:
                out.metadata[f"exif_{tag}"] = str(value)[:200]
        if ExifTags.IFD.GPSInfo in exif:
            # Location is personal data: record only that it exists, never the coordinates.
            out.metadata["exif_gps_present"] = True

        ok, reason = ocr_status() if limits.ocr else (False, "OCR is disabled in limits")
        if not ok:
            out.warnings.append(f"no text was extracted from this image because {reason}")
            return
        out.add_method("ocr")
        multi = frames > 1
        found = False
        for index, frame in enumerate(ImageSequence.Iterator(img)):
            if index >= limits.max_image_frames:
                out.warnings.append(
                    f"frames {index + 1}–{frames} were not OCRed (limit max_image_frames={limits.max_image_frames})"
                )
                break
            page = index + 1 if multi else None
            upright = ImageOps.exif_transpose(frame.copy())
            try:
                blocks = ocr_image(upright, limits.ocr_lang)
            except Exception as exc:
                out.warnings.append(f"OCR failed{f' on frame {page}' if page else ''}: {type(exc).__name__}")
                continue
            for b in blocks:
                found = True
                out.sections.append(Section(kind="ocr", text=b.text, confidence=b.confidence, method="ocr",
                                            ref=SourceRef(kind="region", page=page, bbox=b.bbox)))
        if not found:
            out.warnings.append("OCR found no readable text in this image")
