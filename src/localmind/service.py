"""Operations shared by every front end (CLI, MCP server, Agent Skill): environment checks and batch import.

Front ends only translate arguments and format results; the behaviour lives here and in the library.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from localmind.errors import LocalMindError, install_command
from localmind.extractors import supported_extensions
from localmind.vault import Vault

CheckStatus = Literal["ok", "failed", "optional-missing"]


class Check(BaseModel):
    status: CheckStatus
    name: str
    detail: str


def run_checks() -> list[Check]:
    """Environment checks. Every check is actually performed; nothing is reported as ok on assumption.

    Optional features are only detected, never loaded (no model download, no OCR run).
    """
    checks: list[Check] = []
    v = sys.version_info
    checks.append(Check(status="ok" if v >= (3, 11) else "failed", name="Python environment",
                        detail=f"Python {v.major}.{v.minor}.{v.micro}"))
    try:
        import docx  # noqa: F401
        import openpyxl  # noqa: F401
        import pdfplumber  # noqa: F401
        import PIL  # noqa: F401
        import pptx  # noqa: F401
        import pypdfium2  # noqa: F401

        detail = f"{len(supported_extensions())} file extensions"
        checks.append(Check(status="ok", name="Extraction engine", detail=detail))
    except ImportError as exc:
        checks.append(Check(status="failed", name="Extraction engine", detail=f"missing {exc.name}"))
    try:
        c = sqlite3.connect(":memory:")
        c.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        c.close()
        checks.append(Check(status="ok", name="SQLite FTS5", detail=f"SQLite {sqlite3.sqlite_version}"))
    except sqlite3.Error as exc:
        checks.append(Check(status="failed", name="SQLite FTS5", detail=str(exc)))
    from localmind.ocr import ocr_status
    from localmind.retrieval import semantic_available

    ok, why = ocr_status()
    checks.append(Check(status="ok" if ok else "optional-missing", name="OCR (optional)",
                        detail=why if ok else f"not available: {why}"))
    ok, why = semantic_available()
    checks.append(Check(status="ok" if ok else "optional-missing", name="Semantic search (optional)",
                        detail="fastembed installed" if ok else f"not installed: {install_command('semantic')}"))
    return checks


# ---------------------------------------------------------------------------------------------- batch import


class BatchItem(BaseModel):
    path: str
    action: Literal["created", "new_version", "unchanged", "failed"]
    reason: str
    document_id: str | None = None
    collection: str | None = None
    version: int | None = None
    sections: int | None = None
    status: Literal["ok", "partial"] | None = None
    warnings: list[str] = Field(default_factory=list, description="Why an extraction is partial, if it is.")


class BatchReport(BaseModel):
    created: int = 0
    new_version: int = 0
    unchanged: int = 0
    failed: int = 0
    skipped_unsupported: int = 0
    not_found: list[str] = Field(default_factory=list)
    results: list[BatchItem] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list, description="Files skipped because their type is unsupported.")


NO_ALLOWED_DIRS = (
    "this MCP server has no folders it may read, so it cannot extract or restore files. Start it with "
    "--allow-dir for each folder agents may read, e.g. `localmind serve --allow-dir \"D:\\Notes\"`, in the "
    "args of your AI client's MCP configuration. Searching and reading the existing vault still work."
)


NO_WRITE_DIRS = (
    "this MCP server may write only inside the vault's own backups/ and exports/ folders, and restoring needs a "
    "folder it may write to. Start it with --allow-write-dir for each folder agents may write into, e.g. "
    "`localmind serve --allow-write-dir \"D:\\Restores\"`. --allow-dir grants reading only, never writing."
)


def resolve_within(path: str | os.PathLike[str], roots: Sequence[Path] | None) -> Path:
    """Resolve ``path`` (following symlinks) and, when ``roots`` is given, refuse anything outside them.

    ``roots=None`` means no restriction (the CLI, run by the user directly). An empty list allows nothing: the MCP
    server passes one when started without ``--allow-dir``. It is never read as "anywhere".
    """
    p = Path(path).expanduser().resolve()
    if roots is not None and not roots:
        raise LocalMindError(NO_ALLOWED_DIRS)
    if roots is not None and not any(p == r or p.is_relative_to(r) for r in roots):
        # Name the path as given, never its resolved form: that would reveal where a symlink points.
        allowed = ", ".join(str(r) for r in roots)
        raise LocalMindError(f"{os.fspath(path)} is outside the folders this server may read ({allowed})")
    return p


def resolve_new_within(path: str | os.PathLike[str], roots: Sequence[Path], *, forbidden: Sequence[Path] = (),
                       allowed_inside_forbidden: Sequence[Path] = ()) -> Path:
    """Resolve a destination an agent wants to create and refuse it unless its parent folder is inside ``roots``.

    Write permission is separate from read permission: ``roots`` are write roots only. The destination's parent
    folder must be a root or lie inside one, because each writer puts its temporary file or staging folder next
    to the destination, and those must stay inside the boundary too. A root itself can therefore never be the
    destination: name a new item inside it. Symlinks are followed before checking, so a link pointing
    outside is refused. Destinations inside ``forbidden`` (the live vault) are refused unless they are inside
    one of ``allowed_inside_forbidden``. Never-overwrite is checked separately by the caller.
    """
    if not roots:
        raise LocalMindError(NO_WRITE_DIRS)
    p = Path(path).expanduser().resolve()
    given = os.fspath(path)

    def inside(x: Path, rs: Sequence[Path]) -> bool:
        return any(x == r or x.is_relative_to(r) for r in rs)

    if not inside(p.parent, roots):
        allowed = ", ".join(str(r) for r in roots)
        raise LocalMindError(f"{given} is outside the folders this server may write to ({allowed}). {NO_WRITE_DIRS}")
    if inside(p, forbidden) and not inside(p.parent, allowed_inside_forbidden):
        raise LocalMindError(f"{given} is inside the live vault; choose a destination outside it")
    return p


def gather_files(paths: Sequence[str | os.PathLike[str]], recursive: bool,
                 roots: Sequence[Path] | None = None) -> tuple[list[Path], list[Path], list[str]]:
    """Expand files and folders into (files to import, unsupported files skipped, paths not found).

    Files named explicitly are always attempted (the engine reports unsupported types); inside folders only
    supported extensions are taken. Shallower files come first, so an original is seen before copies in
    sub-folders.
    """
    exts = {f".{e.lstrip('.')}" for e in supported_extensions()}
    files: list[Path] = []
    skipped: list[Path] = []
    missing: list[str] = []
    for raw in paths:
        p = resolve_within(raw, roots)
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            it = p.rglob("*") if recursive else p.glob("*")
            for f in sorted(it, key=lambda x: (len(x.relative_to(p).parts), str(x).lower())):
                if not f.is_file():
                    continue
                if roots is not None:
                    try:
                        resolve_within(f, roots)  # a symlink inside an allowed folder may point elsewhere
                    except LocalMindError:
                        skipped.append(f)
                        continue
                (files if f.suffix.lower() in exts else skipped).append(f)
        else:
            missing.append(str(raw))
    return files, skipped, missing


def import_paths(vault: Vault, paths: Sequence[str | os.PathLike[str]], collection: str | None = None, *,
                 recursive: bool = False, reprocess: bool = False, roots: Sequence[Path] | None = None,
                 on_file: Callable[[Path], None] | None = None) -> BatchReport:
    """Import files and folders. One bad file never stops the batch; every outcome is reported."""
    if collection:
        vault._require_collection(collection)
    files, skipped, missing = gather_files(paths, recursive, roots)
    report = BatchReport(not_found=missing, skipped=[str(s) for s in skipped], skipped_unsupported=len(skipped))
    with vault.batch():  # collection manifests are written once at the end, not after every file
        _import_each(vault, files, collection, reprocess, on_file, report)
    return report


def _import_each(vault: Vault, files: list[Path], collection: str | None, reprocess: bool,
                 on_file: Callable[[Path], None] | None, report: BatchReport) -> None:
    for f in files:
        if on_file:
            on_file(f)
        try:
            r = vault.import_file(f, collection, reprocess=reprocess)
            item = BatchItem(path=str(f), action=r.action, reason=r.reason, document_id=r.document.id,
                             collection=r.document.collection, version=r.document.current_version,
                             sections=r.document.section_count, status=r.document.status)
            if r.document.status == "partial":
                item.warnings = vault.get_document(r.document.id).versions[-1].warnings
        except LocalMindError as exc:
            item = BatchItem(path=str(f), action="failed", reason=f"{type(exc).__name__}: {exc}")
        report.results.append(item)
        setattr(report, item.action, getattr(report, item.action) + 1)


# ---------------------------------------------------------------------------------------------- agent skill

SKILL_NAME = "localmind"
SKILL_CLIENT_DIRS = {
    # (personal, project) skill roots, as documented by each client (see docs/compatibility.md).
    "claude-code": (Path("~/.claude/skills"), Path(".claude/skills")),
    "codex": (Path("~/.agents/skills"), Path(".agents/skills")),
}


def skill_source() -> Path:
    """The bundled skill folder: inside the installed package, or skills/ in a source checkout."""
    here = Path(__file__).resolve().parent
    for candidate in (here / "_skill" / SKILL_NAME, here.parents[1] / "skills" / SKILL_NAME):
        if (candidate / "SKILL.md").is_file():
            return candidate
    raise LocalMindError("the bundled LocalMind skill was not found in this installation")


def skill_destination(client: str | None = None, *, project: bool = False, dest: str | os.PathLike[str] | None = None,
                      cwd: Path | None = None) -> Path:
    if dest is not None:
        return Path(dest).expanduser().resolve() / SKILL_NAME
    if client not in SKILL_CLIENT_DIRS:
        choices = ", ".join(SKILL_CLIENT_DIRS)
        raise LocalMindError(f"unknown client {client!r}; choose one of {choices} or give a folder")
    personal, proj = SKILL_CLIENT_DIRS[client]
    root = (cwd or Path.cwd()) / proj if project else personal.expanduser()
    return root.resolve() / SKILL_NAME


def install_skill(target: Path, *, force: bool = False) -> tuple[Path, Path | None]:
    """Copy the skill to ``target``. An existing copy is kept unless ``force``; then it is moved aside, not deleted.

    The new copy is assembled in a staging folder next to ``target`` and moved into place only when complete, so
    ``target`` never holds a half-copied skill. If the swap fails (on Windows, typically because an editor, file
    explorer or AI client has a file in the old copy open), the old copy is put back and the error says what to do.

    Returns (installed path, moved-aside path or None).
    """
    import secrets
    import shutil
    from datetime import UTC, datetime

    src = skill_source()
    if target.exists() and not force:
        raise LocalMindError(f"{target} already exists; use --force to replace it (the old copy is kept aside)")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(f".{target.name}.installing-{secrets.token_hex(4)}")
    moved: Path | None = None
    try:
        shutil.copytree(src, staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        if target.exists():
            moved = target.with_name(f"{target.name}.replaced-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}")
            try:
                os.replace(target, moved)
            except OSError as exc:
                moved = None
                raise LocalMindError(_skill_in_use(target, exc)) from exc
        try:
            os.replace(staging, target)
        except OSError as exc:
            if moved is not None:
                try:
                    os.replace(moved, target)
                except OSError:
                    raise LocalMindError(
                        f"could not install the skill at {target} ({exc.strerror or type(exc).__name__}), and the "
                        f"previous copy could not be moved back. It is intact at {moved}; rename it back to "
                        f"{target.name} once nothing is using it."
                    ) from exc
                moved = None
            raise LocalMindError(_skill_in_use(target, exc)) from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return target, moved


def _skill_in_use(target: Path, exc: OSError) -> str:
    return (
        f"could not replace the skill at {target}: {exc.strerror or type(exc).__name__}. A program probably has a "
        "file in it open: close editors, file explorer windows and AI apps using that folder, then run "
        "`localmind skill install --force` again. The existing copy was not changed."
    )
