"""Backup, restore and export: moving knowledge between machines and out of LocalMind.

Backup format (``*.lmvault.zip``), version 1:
  manifest.json   format, versions, vault id, and the SHA-256 of every other member
  vault.db        consistent snapshot taken with SQLite's online backup API
  config.toml, documents/**, collections/**, originals/** (optional)
Caches, logs, exports and older backups are not included.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel

from localmind import __version__
from localmind.errors import LocalMindError
from localmind.tempfiles import owned_temp
from localmind.vault.fs import require_local_storage
from localmind.vault.layout import safe_name
from localmind.vault.schema import current_version
from localmind.vault.store import Vault

BACKUP_FORMAT = "localmind-backup"
BACKUP_FORMAT_VERSION = 1
EXPORT_FORMAT_VERSION = 1
_INCLUDE = ("config.toml", "documents", "collections")


class BackupInfo(BaseModel):
    path: str
    files: int
    bytes: int
    schema_version: int
    vault_id: str
    created_at: str


class ExportInfo(BaseModel):
    path: str
    format: Literal["markdown", "json"]
    documents: int


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------------------- backup


def backup(vault: Vault, dest: str | os.PathLike[str] | None = None, *, include_originals: bool = True) -> BackupInfo:
    """Write a complete, self-verifying backup archive. Safe while other clients use the vault."""
    created = datetime.now(UTC).isoformat(timespec="seconds")
    target = Path(dest) if dest else vault.layout.backups / f"localmind-backup-{_stamp()}.lmvault.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="localmind-backup-") as tmp:
        snapshot = Path(tmp) / "vault.db"
        out = sqlite3.connect(snapshot)
        try:
            with vault._db() as conn:
                conn.backup(out)
            schema = current_version(out)
            out.execute("PRAGMA journal_mode=DELETE")  # self-contained file, no -wal sidecar
        finally:
            out.close()
        members: list[tuple[str, Path]] = [("vault.db", snapshot)]
        roots = list(_INCLUDE) + (["originals"] if include_originals else [])
        for root in roots:
            p = vault.home / root
            if p.is_file():
                members.append((root, p))
            elif p.is_dir():
                for f in sorted(p.rglob("*")):
                    if f.is_file() and not f.is_symlink() and not f.name.startswith(".tmp-"):
                        members.append((f.relative_to(vault.home).as_posix(), f))
        manifest = {"format": BACKUP_FORMAT, "format_version": BACKUP_FORMAT_VERSION, "created_at": created,
                    "localmind_version": __version__, "schema_version": schema,
                    "vault_id": vault.status().vault_id, "files": {name: _sha256(p) for name, p in members}}
        with owned_temp(target.parent, ".zip") as partial:  # repair can tell it is in use
            with zipfile.ZipFile(partial, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                zf.writestr("manifest.json", json.dumps(manifest, indent=2))
                for name, p in members:
                    zf.write(p, name)
            os.replace(partial, target)
    return BackupInfo(path=str(target), files=len(members), bytes=target.stat().st_size, schema_version=schema,
                      vault_id=str(manifest["vault_id"]), created_at=created)


# ---------------------------------------------------------------------------- restore


def _safe_member(name: str) -> bool:
    if not name or name.startswith(("/", "\\")) or "\\" in name or ":" in name:
        return False
    parts = PurePosixPath(name).parts
    return ".." not in parts and "" not in parts


def verify_backup(archive: str | os.PathLike[str]) -> dict[str, object]:
    """Check an archive's manifest, member names and checksums without extracting it."""
    path = Path(archive)
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise LocalMindError(f"{path.name} is not a readable LocalMind backup ({type(exc).__name__})") from exc
    with zf:
        try:
            manifest = json.loads(zf.read("manifest.json"))
        except (KeyError, json.JSONDecodeError) as exc:
            raise LocalMindError(f"{path.name} has no valid manifest.json; it is not a LocalMind backup") from exc
        if manifest.get("format") != BACKUP_FORMAT:
            raise LocalMindError(f"{path.name} is not a LocalMind backup")
        if int(manifest.get("format_version", 0)) > BACKUP_FORMAT_VERSION:
            raise LocalMindError(f"{path.name} was made by a newer LocalMind; upgrade to restore it")
        files: dict[str, str] = manifest["files"]
        names = {i.filename for i in zf.infolist() if not i.is_dir()}
        if names != set(files) | {"manifest.json"}:
            raise LocalMindError(f"{path.name}: archive contents do not match its manifest")
        for info in zf.infolist():
            if not _safe_member(info.filename):
                raise LocalMindError(f"{path.name}: unsafe path in archive: {info.filename!r}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise LocalMindError(f"{path.name}: archive contains a symbolic link: {info.filename!r}")
        for name, expected in files.items():
            h = hashlib.sha256()
            with zf.open(name) as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    h.update(block)
            if h.hexdigest() != expected:
                raise LocalMindError(f"{path.name}: checksum mismatch for {name}; the backup is damaged")
    return manifest


def _in_use(target: Path, exc: OSError) -> str:
    reason = exc.strerror or type(exc).__name__
    return (
        f"could not replace the vault at {target}: {reason}. Another program is probably using it: close the "
        "LocalMind MCP server (quit the AI app that started it), any other `localmind` command, and any file "
        "explorer or editor window open inside that folder, then run the restore again. Nothing was changed: "
        "the existing vault is intact where it was."
    )


def restore(archive: str | os.PathLike[str], target_home: str | os.PathLike[str], *,
            overwrite: bool = False) -> Path:
    """Restore a backup into ``target_home`` (any directory, on any OS).

    The archive is verified first and unpacked into a staging folder next to the target. The target
    is replaced only after the staged vault opens and passes its integrity check. With
    ``overwrite=True`` an existing vault is moved aside to ``<name>.pre-restore-<time>``, never deleted.
    """
    verify_backup(archive)
    target = Path(target_home).expanduser().resolve()
    if target.exists() and any(target.iterdir()) and not overwrite:
        raise LocalMindError(f"{target} is not empty; choose an empty folder or pass overwrite=True")
    require_local_storage(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / f".localmind-restore-{secrets.token_hex(4)}"
    try:
        with zipfile.ZipFile(archive) as zf:
            staging.mkdir()
            staging_real = staging.resolve()  # once: it does not change during extraction
            made: set[Path] = {staging}
            for info in zf.infolist():
                if info.is_dir() or info.filename == "manifest.json":
                    continue
                dest = staging / PurePosixPath(info.filename)
                if not dest.resolve().is_relative_to(staging_real):  # every member, after following links
                    raise LocalMindError(f"unsafe path in archive: {info.filename!r}")
                if dest.parent not in made:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    made.add(dest.parent)
                with zf.open(info) as src, dest.open("wb") as out:
                    shutil.copyfileobj(src, out)
        staged = Vault(staging, create=False)  # runs migrations if the backup is older
        try:
            report = staged.check(repair=True)
        finally:
            staged.close()
        if not report.ok:
            raise LocalMindError(f"restored vault failed its integrity check: {report.problems}")
        aside: Path | None = None
        if target.exists():
            try:
                if any(target.iterdir()):
                    aside = target.with_name(f"{target.name}.pre-restore-{_stamp()}")
                    os.replace(target, aside)
                else:
                    target.rmdir()
            except OSError as exc:
                raise LocalMindError(_in_use(target, exc)) from exc
        try:
            os.replace(staging, target)
        except OSError as exc:
            if aside is not None:
                try:
                    os.replace(aside, target)  # put the existing vault back exactly where it was
                except OSError as back_exc:
                    raise LocalMindError(
                        f"the restore failed ({exc.strerror or type(exc).__name__}) and the existing vault could "
                        f"not be moved back ({back_exc.strerror or type(back_exc).__name__}). Your existing vault "
                        f"is intact and unchanged at {aside}. To recover it, close every program using these "
                        f"folders, then rename {aside} back to {target} (or open it where it is with --home)."
                    ) from exc
            raise LocalMindError(_in_use(target, exc)) from exc
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return target


# ---------------------------------------------------------------------------- export


def export(vault: Vault, fmt: Literal["markdown", "json"], *, collection: str | None = None,
           dest: str | os.PathLike[str] | None = None) -> ExportInfo:
    """Export documents as plain Markdown files or one JSON file, readable without LocalMind."""
    docs = vault.list_documents(collection)
    out_dir = Path(dest) if dest else vault.layout.exports / f"{_stamp()}-{fmt}"
    out_dir.mkdir(parents=True, exist_ok=True)
    if fmt == "markdown":
        index = ["# LocalMind export", "", f"Exported {datetime.now(UTC).isoformat(timespec='seconds')}", "",
                 "| Document | Collection | Type | Version | ID |", "| --- | --- | --- | --- | --- |"]
        for d in docs:
            name = f"{safe_name(Path(d.filename).stem, 60)}--{d.id}.md"
            rel = f"{d.collection}/{name}"
            (out_dir / d.collection).mkdir(exist_ok=True)
            (out_dir / rel).write_text(vault.as_extraction(d.id).to_markdown(), encoding="utf-8", newline="\n")
            index.append(f"| [{d.filename}]({rel}) | {d.collection} | {d.file_type} | {d.current_version} | `{d.id}` |")
        (out_dir / "index.md").write_text("\n".join(index) + "\n", encoding="utf-8", newline="\n")
        return ExportInfo(path=str(out_dir), format="markdown", documents=len(docs))
    if fmt == "json":
        payload = {
            "format": "localmind-export", "format_version": EXPORT_FORMAT_VERSION,
            "exported_at": datetime.now(UTC).isoformat(timespec="seconds"), "localmind_version": __version__,
            "collections": [c.model_dump() for c in vault.list_collections()
                            if collection is None or c.name == collection],
            "documents": [
                {**d.model_dump(),
                 "versions": [{**v.model_dump(), "sections": [s.model_dump() for s in vault.sections(d.id, v.version)]}
                              for v in vault.get_document(d.id).versions]}
                for d in docs
            ],
        }
        path = out_dir / "localmind-export.json"
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        return ExportInfo(path=str(path), format="json", documents=len(docs))
    raise LocalMindError(f"unknown export format {fmt!r}; use 'markdown' or 'json'")
