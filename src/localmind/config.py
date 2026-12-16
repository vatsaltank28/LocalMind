"""Vault location and settings.

The vault home is chosen in this order: an explicit path, $LOCALMIND_HOME, then ~/LocalMind.
Settings live in <home>/config.toml (read with the standard library's tomllib).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from localmind.errors import LocalMindError
from localmind.limits import Limits

DEFAULT_CONFIG = """# LocalMind configuration. See docs/cli.md (localmind config).

# Copy original files into the vault (originals/). Off by default: the vault stores the
# original's path and SHA-256 instead of duplicating large files.
keep_originals = false

# Collection used when none is given.
default_collection = "default"

[limits]
# max_file_bytes = 536870912
# max_pdf_pages = 2000
# ocr = true
# ocr_lang = "eng"
"""


class Settings(BaseModel):
    keep_originals: bool = False
    default_collection: str = Field(default="default", pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    limits: Limits = Field(default_factory=Limits)


def resolve_home(home: str | os.PathLike[str] | None = None) -> Path:
    if home is not None:
        return Path(home).expanduser().resolve()
    env = os.environ.get("LOCALMIND_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / "LocalMind").resolve()


def load_settings(home: Path) -> Settings:
    path = home / "config.toml"
    if not path.is_file():
        return Settings()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return Settings.model_validate(data)
    except (tomllib.TOMLDecodeError, ValidationError) as exc:
        raise LocalMindError(f"invalid configuration in {path}: {exc}") from exc
