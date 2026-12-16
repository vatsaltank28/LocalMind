"""The extraction engine: validate the file, hash it, reuse a cached extraction if the bytes are
unchanged, otherwise dispatch to an extractor.

Guarantees:
* The original file is only ever opened for reading. It is never written, moved or deleted.
* Identical bytes (same SHA-256), extractor version and options are extracted only once while a
  cache is supplied; later calls return the stored result with ``from_cache=True``.
* Failures surface as LocalMindError subclasses, with messages that never contain document text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from localmind.errors import CorruptFileError, FileTooLargeError, LocalMindError, UnsupportedFileTypeError
from localmind.extractors import BY_EXTENSION, Extractor, supported_extensions
from localmind.limits import Limits
from localmind.models import ExtractionResult, FileInfo

log = logging.getLogger(__name__)

_CHUNK = 1024 * 1024
_ZIP_TYPES = {"docx", "pptx", "xlsx"}
_TEXT_TYPES = {"txt", "md", "csv", "json"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_extractor(path: Path) -> Extractor:
    extractor = BY_EXTENSION.get(path.suffix.lower())
    if extractor is None:
        raise UnsupportedFileTypeError(
            f"{path.name}: unsupported file type {path.suffix or '(no extension)'}. "
            f"Supported: {', '.join(supported_extensions())}"
        )
    return extractor


def _check_signature(path: Path, file_type: str) -> None:
    """Catch files whose contents do not match their extension before a parser sees them."""
    with path.open("rb") as fh:
        head = fh.read(8192)
    if not head:
        if file_type in _TEXT_TYPES:
            return
        raise CorruptFileError(f"{path.name} is empty")
    if file_type == "pdf" and b"%PDF-" not in head[:1024]:
        raise CorruptFileError(f"{path.name} does not look like a PDF (missing %PDF- header)")
    if file_type in _ZIP_TYPES and not head.startswith(b"PK\x03\x04"):
        raise CorruptFileError(f"{path.name} does not look like a {file_type.upper()} file (not a zip container)")
    if file_type in _TEXT_TYPES and b"\x00" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise CorruptFileError(f"{path.name} looks like binary data, not {file_type.upper()} text")


class ExtractionCache:
    """Stores finished extractions as JSON keyed by content hash and extractor options.

    Phase 3's vault will index these results; the cache itself is just files, so it is portable.
    """

    def __init__(self, directory: str | os.PathLike[str]) -> None:
        self.directory = Path(directory)

    def _key(self, sha256: str, extractor: Extractor, limits: Limits) -> Path:
        options = limits.model_dump_json(include={"pdf_tables", "ocr", "ocr_lang"})
        opt_hash = hashlib.sha256(options.encode()).hexdigest()[:12]
        return self.directory / sha256[:2] / f"{sha256}.{extractor.name}-v{extractor.version}.{opt_hash}.json"

    def get(self, sha256: str, extractor: Extractor, limits: Limits) -> ExtractionResult | None:
        path = self._key(sha256, extractor, limits)
        if not path.is_file():
            return None
        try:
            return ExtractionResult.model_validate_json(path.read_text(encoding="utf-8"))
        except (ValidationError, OSError, json.JSONDecodeError):
            log.warning("ignoring unreadable cache entry %s", path.name)
            return None

    def put(self, result: ExtractionResult, extractor: Extractor, limits: Limits) -> None:
        path = self._key(result.source.sha256, extractor, limits)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(result.model_dump_json())
            os.replace(tmp, path)  # atomic: a crash never leaves a half-written entry
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def extract_file(
    path: str | os.PathLike[str],
    *,
    limits: Limits | None = None,
    cache: ExtractionCache | None = None,
    reprocess: bool = False,
) -> ExtractionResult:
    """Extract everything LocalMind can from one file.

    Args:
        path: file to read. It is opened read-only.
        limits: resource limits; defaults are used if omitted.
        cache: if given, unchanged files are not extracted again.
        reprocess: ignore any cached result and extract again.
    """
    limits = limits or Limits()
    source = Path(path).expanduser()
    if not source.exists():
        raise LocalMindError(f"file not found: {source}")
    if not source.is_file():
        raise LocalMindError(f"not a regular file: {source}")
    source = source.resolve()
    extractor = resolve_extractor(source)
    size = source.stat().st_size
    if size > limits.max_file_bytes:
        raise FileTooLargeError(f"{source.name} is {size} bytes (limit max_file_bytes={limits.max_file_bytes})")
    _check_signature(source, extractor.file_type)
    sha = sha256_file(source)
    info = FileInfo(path=str(source), filename=source.name, sha256=sha, size_bytes=size,
                    file_type=extractor.file_type, extension=source.suffix.lower())

    if cache is not None and not reprocess:
        cached = cache.get(sha, extractor, limits)
        if cached is not None:
            log.info("cache hit %s (%s)", sha[:12], extractor.name)
            return cached.model_copy(update={"source": info, "from_cache": True})

    log.info("extracting %s with %s v%s (%d bytes)", sha[:12], extractor.name, extractor.version, size)
    try:
        extracted = extractor.extract(source, limits)
    except LocalMindError:
        raise
    except MemoryError as exc:
        raise FileTooLargeError(f"{source.name} needs more memory than is available to extract") from exc
    except Exception as exc:
        # Unknown parser failures are reported by type only; the message may contain file content.
        raise CorruptFileError(f"{source.name} could not be extracted ({type(exc).__name__})") from exc

    result = ExtractionResult(
        source=info,
        extractor=extractor.name,
        extractor_version=extractor.version,
        methods=extracted.methods,
        status="partial" if any(_is_loss(w) for w in extracted.warnings) else "ok",
        sections=extracted.sections,
        metadata=extracted.metadata,
        warnings=extracted.warnings,
        extracted_at=datetime.now(UTC),
    )
    if cache is not None:
        cache.put(result, extractor, limits)
    return result


def _is_loss(warning: str) -> bool:
    """Warnings that mean some content was not extracted mark the result as partial."""
    markers = ("not extracted", "not ocred", "no text was extracted", "ocr failed", "failed on page")
    w = warning.lower()
    return any(m in w for m in markers)
