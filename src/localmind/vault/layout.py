"""On-disk layout of a vault, safe names and atomic file writes.

Every path stored in the database is relative to the vault home and uses "/" so a vault copied
between Windows, Linux and macOS keeps working.
"""

from __future__ import annotations

import os
import re
import sys
import time
import unicodedata
from pathlib import Path, PurePosixPath

from localmind.tempfiles import owned_temp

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
        # Serialises collection-manifest writes across processes. Kept at the vault root, outside the folders a
        # backup copies; it is an empty file whose lock the operating system drops when its holder exits.
        self.manifest_lock = home / ".manifest.lock"

    def create(self) -> None:
        for name in DIRS:
            (self.home / name).mkdir(parents=True, exist_ok=True)
        self.cache.mkdir(parents=True, exist_ok=True)

    def rel(self, path: Path) -> str:
        return PurePosixPath(path.relative_to(self.home).as_posix()).as_posix()

    def abs(self, rel: str) -> Path:
        """Resolve a stored relative path, refusing anything that escapes the vault."""
        candidate = (self.home / PurePosixPath(rel)).resolve()
        if not _plain(candidate).is_relative_to(_plain(self.home.resolve())):
            raise ValueError(f"stored path escapes the vault: {rel!r}")
        return candidate

    def document_dir(self, doc_id: str) -> Path:
        return self.documents / doc_id


def _plain(path: Path) -> Path:
    r"""A resolved path in its plain Windows spelling, for comparison only; unchanged on other systems.

    ``Path.resolve()`` can return the extended spelling (``\\?\C:\...``, ``\\?\UNC\server\...``) of a file that is being
    replaced at that instant. Only those two forms are rewritten; any other device path stays different from the vault.
    """
    if sys.platform != "win32":
        return path
    text = str(path)
    if text[:8].upper() == "\\\\?\\UNC\\":
        text = "\\\\" + text[8:]
    elif re.match(r"\\\\\?\\[A-Za-z]:\\", text):
        text = text[4:]
    return Path(os.path.normpath(text))  # Windows takes ".." literally in the extended form, so collapse it here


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
    with owned_temp(path.parent, path.suffix) as tmp:  # repair can tell it is in use
        with open(tmp, "x", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        replace_with_retry(tmp, path)


# Windows refuses to replace a file that another process has open at that instant (WinError 5 / 32), e.g. a
# reader or antivirus scanner. That is transient, so the rename is retried: up to 10 attempts with backoff
# 10, 20, 40, 80, 160, 200, 200, 200, 200 ms (about 1.1 s in total) before the error is raised.
REPLACE_ATTEMPTS = 10
_REPLACE_DELAYS = tuple(min(0.01 * 2**i, 0.2) for i in range(REPLACE_ATTEMPTS - 1))


def replace_with_retry(src: Path, dst: Path) -> None:
    """``os.replace``, retrying only a transient ``PermissionError`` on Windows; every other error is raised."""
    if sys.platform != "win32":
        os.replace(src, dst)
        return
    for delay in _REPLACE_DELAYS:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(delay)
    os.replace(src, dst)  # last attempt: its error, if any, propagates
