"""On-disk layout of a vault, safe names and atomic file writes.

Every path stored in the database is relative to the vault home and uses "/" so a vault copied
between Windows, Linux and macOS keeps working.
"""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath

DB_NAME = "vault.db"
DIRS = ("documents", "collections", "originals", "backups", "exports", "logs", "cache")

_WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
COLLECTION_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


class Layout:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.db = home / DB_NAME
        self.documents = home / "documents"
        self.collections = home / "collections"
        self.originals = home / "originals"
        self.backups = home / "backups"
        self.exports = home / "exports"
        self.logs = home / "logs"
        self.cache = home / "cache" / "extractions"
        self.config = home / "config.toml"

    def create(self) -> None:
        for name in DIRS:
            (self.home / name).mkdir(parents=True, exist_ok=True)
        self.cache.mkdir(parents=True, exist_ok=True)

    def rel(self, path: Path) -> str:
        return PurePosixPath(path.relative_to(self.home).as_posix()).as_posix()

    def abs(self, rel: str) -> Path:
        """Resolve a stored relative path, refusing anything that escapes the vault."""
        candidate = (self.home / PurePosixPath(rel)).resolve()
        if not candidate.is_relative_to(self.home.resolve()):
            raise ValueError(f"stored path escapes the vault: {rel!r}")
        return candidate

    def document_dir(self, doc_id: str) -> Path:
        return self.documents / doc_id


def safe_name(name: str, max_len: int = 80) -> str:
    """A filename that is valid and unambiguous on Windows, macOS and Linux."""
    norm = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    norm = re.sub(r"[^a-z0-9._-]+", "-", norm).strip("-._")
    stem = norm[:max_len].rstrip("-._") or "file"
    if stem.split(".")[0] in _WINDOWS_RESERVED:
        stem = f"_{stem}"
    return stem


def atomic_write_text(path: Path, text: str) -> None:
    """Write via a temp file in the same directory and rename; readers never see half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
