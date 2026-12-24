"""`localmind` commands. Every command calls the public library API; nothing here touches SQL.

Output rules:
- ``--format text`` (default) is for people; ``markdown`` is citation-first text for AI agents;
  ``json`` is one JSON document on stdout, nothing else (progress and notes go to stderr).
- Exit codes: 0 success, 1 error, 2 usage error or confirmation required.
- No command prompts unless stdin is a terminal; destructive actions then need an explicit token.
"""

from __future__ import annotations

import contextlib
import difflib
import errno
import json
import os
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from pydantic import BaseModel, ValidationError
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from localmind import __version__
from localmind.config import DEFAULT_CONFIG, Settings, load_settings, resolve_home
from localmind.errors import LocalMindError, install_command
from localmind.extractors import supported_extensions

TAGLINE = "Your files. Your memory. Any AI."
OK, NO, OPT = "[green]✓[/]", "[red]✗[/]", "[yellow]–[/]"


class Fmt(StrEnum):
    text = "text"
    markdown = "markdown"
    json = "json"


class Mode(StrEnum):
    compact = "compact"
    standard = "standard"
    detailed = "detailed"
    full = "full"


class SearchKind(StrEnum):
    auto = "auto"
    keyword = "keyword"
    semantic = "semantic"
    hybrid = "hybrid"


class ExportFmt(StrEnum):
    markdown = "markdown"
    json = "json"


# ---------------------------------------------------------------------------------------------- plumbing


app = typer.Typer(help=f"LocalMind — {TAGLINE}", no_args_is_help=True, add_completion=False,
                  rich_markup_mode="rich", pretty_exceptions_enable=False)
collections_app = typer.Typer(help="List and create collections.", no_args_is_help=False)
config_app = typer.Typer(help="Show or change configuration (config.toml).", no_args_is_help=True)
app.add_typer(collections_app, name="collections")
app.add_typer(config_app, name="config")

_state: dict[str, Any] = {"home": None, "quiet": False}


def _utf8_streams() -> None:
    """Windows consoles and pipes default to a legacy code page; force UTF-8 so ✓, é and 中 survive."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
        if enc != "utf8" and hasattr(stream, "reconfigure"):
            with contextlib.suppress(ValueError, OSError):  # detached or closed streams
                stream.reconfigure(encoding="utf-8", errors="replace")


def is_terminal(stream: Any) -> bool:
    """True only for a real interactive console. On Windows the NUL device claims isatty(), so ask the console."""
    try:
        if not stream.isatty():
            return False
        if sys.platform != "win32":
            return True
        import ctypes
        import msvcrt

        handle = msvcrt.get_osfhandle(stream.fileno())
        mode = ctypes.c_ulong()
        kernel32 = getattr(ctypes, "windll").kernel32  # noqa: B009 - windll exists only on Windows
        return bool(kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (AttributeError, OSError, ValueError):
        return False


def out() -> Console:
    return Console(file=sys.stdout, highlight=False, soft_wrap=True)  # never break paths or commands


def err() -> Console:
    return Console(file=sys.stderr, highlight=False, soft_wrap=True)


def note(msg: str) -> None:
    if not _state["quiet"]:
        err().print(msg)


def fail(msg: str, fmt: Fmt = Fmt.text, hint: str | None = None, code: int = 1) -> NoReturn:
    if fmt is Fmt.json:
        typer.echo(json.dumps({"error": msg, "hint": hint}, ensure_ascii=False))
    else:
        err().print(f"[bold red]Error:[/] {escape(msg)}")
        if hint:
            err().print(f"[dim]{escape(hint)}[/]", soft_wrap=True)  # a wrapped command cannot be copied
    raise typer.Exit(code)


def emit_json(data: Any) -> None:
    if isinstance(data, BaseModel):
        typer.echo(data.model_dump_json(indent=2))
    else:
        typer.echo(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def home() -> Path:
    return resolve_home(_state["home"])


def open_vault(fmt: Fmt = Fmt.text, *, create: bool = False) -> Any:
    from localmind.vault import Vault

    h = home()
    if not (h / "vault.db").exists() and not create:
        fail(f"No LocalMind vault at {h}.", fmt, "Run 'localmind init' first, or pass --home / set LOCALMIND_HOME.")
    try:
        return Vault(h)
    except LocalMindError as exc:
        fail(str(exc), fmt)


def guard(fmt: Fmt) -> Any:
    """Context manager turning library errors into one clean message instead of a traceback."""

    class _G:
        def __enter__(self) -> None:
            return None

        def __exit__(self, et: Any, ev: Any, tb: Any) -> None:
            if isinstance(ev, LocalMindError):
                fail(str(ev), fmt)
            if isinstance(ev, FileNotFoundError):
                fail(f"File not found: {ev.filename or ev}", fmt)

    return _G()


FmtOpt = Annotated[Fmt, typer.Option("--format", "-f", help="Output: text (people), markdown (AI agents) or json.")]


@app.callback()
def _root(
    home_: Annotated[str | None, typer.Option("--home", help="Vault folder (default: $LOCALMIND_HOME or ~/LocalMind).",
                                              envvar=None)] = None,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Hide progress and notes.")] = False,
    version: Annotated[bool, typer.Option("--version", help="Show the version and exit.", is_eager=True,
                                          callback=lambda v: _print_version(v))] = False,
) -> None:
    _state["home"], _state["quiet"] = home_, quiet


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"localmind {__version__}")
        raise typer.Exit()


# ---------------------------------------------------------------------------------------------- init / status


_ICON = {"ok": OK, "failed": NO, "optional-missing": OPT}


def _checks() -> list[tuple[str, str, str]]:
    """Rows of (icon, name, detail) from the shared environment checks."""
    from localmind.service import run_checks

    return [(_ICON[c.status], c.name, c.detail) for c in run_checks()]


@app.command()
def init(fmt: FmtOpt = Fmt.text) -> None:
    """Create the vault (if needed) and check that everything works."""
    h = home()
    existed = (h / "vault.db").exists()
    rows = _checks()
    required_ok = all(r[0] != NO for r in rows)
    vault_row: tuple[str, str, str]
    if required_ok:
        try:
            v = open_vault(fmt, create=True)
            report = v.check()
            v.close()
            vault_row = (OK if report.ok else NO, "Vault " + ("found" if existed else "initialized"), str(h))
        except Exception as exc:  # report any failure honestly
            vault_row = (NO, "Vault", f"{type(exc).__name__}: {exc}")
    else:
        vault_row = (NO, "Vault", "not created because a required check failed")
    rows.append(vault_row)
    success = all(r[0] != NO for r in rows)
    if fmt is Fmt.json:
        emit_json({"ok": success, "home": str(h), "created": success and not existed,
                   "checks": [{"status": {OK: "ok", NO: "failed", OPT: "optional-missing"}[s], "name": n,
                               "detail": d} for s, n, d in rows]})
        raise typer.Exit(0 if success else 1)
    c = out()
    c.print("[bold]LOCALMIND[/]\n" + TAGLINE + "\n")
    if not existed and success:
        c.print("Welcome to LocalMind!\n")
    for s, n, d in rows:
        c.print(f"[{s}] {n} [dim]— {escape(d)}[/]")
    if not success:
        c.print("\n[red]Setup is incomplete.[/] Fix the item marked ✗ and run 'localmind init' again.")
        raise typer.Exit(1)
    c.print("\nYour local knowledge vault is ready." if not existed else "\nYour vault is ready.")
    c.print('\nTry:\n  localmind extract "notes.pdf"\n  localmind ask "What does my document say?"')


@app.command()
def status(fmt: FmtOpt = Fmt.text,
           check: Annotated[bool, typer.Option(help="Also verify database integrity and derived files.")] = False
           ) -> None:
    """Show vault size, location, optional features and health."""
    from localmind.ocr import ocr_status
    from localmind.retrieval import DEFAULT_MODEL, semantic_available
    from localmind.retrieval.semantic import has_embeddings

    v = open_vault(fmt)
    with guard(fmt):
        st = v.status()
        emb = has_embeddings(v, DEFAULT_MODEL)
        rep = v.check() if check else None
    v.close()
    ocr_ok, ocr_why = ocr_status()
    sem_ok, _ = semantic_available()
    data = {**st.model_dump(), "version": __version__, "ocr": {"available": ocr_ok, "detail": ocr_why},
            "semantic": {"installed": sem_ok, "embedding_index": emb, "model": DEFAULT_MODEL},
            "check": rep.model_dump() if rep else None}
    if fmt is Fmt.json:
        emit_json(data)
        return
    t = Table(show_header=False, box=None)
    t.add_column(no_wrap=True)
    t.add_column(overflow="fold")
    for k, val in (("Vault", st.home), ("LocalMind", __version__), ("Schema", st.schema_version),
                   ("Documents", st.documents), ("Versions", st.versions), ("Sections", st.sections),
                   ("Collections", st.collections), ("Database", f"{st.db_bytes / 1024:.0f} KiB"),
                   ("Keep originals", st.keep_originals),
                   ("OCR", "available" if ocr_ok else f"not available ({ocr_why})"),
                   ("Semantic search", ("index built" if emb else "installed, no index (run 'localmind index')")
                    if sem_ok else "not installed (optional)")):
        t.add_row(f"[bold]{k}[/]", escape(str(val)))
    out().print(t)
    if rep:
        out().print(f"\nCheck: {'[green]OK[/]' if rep.ok else '[red]problems found[/]'} ({rep.integrity})")
        for p in rep.problems:
            out().print(f"  - {escape(p)}")
        for n in rep.notes:
            out().print(f"  [dim]note: {escape(n)}[/]")
    if not rep or rep.ok:
        return
    raise typer.Exit(1)


# ---------------------------------------------------------------------------------------------- extract


@app.command()
def extract(
    paths: Annotated[list[Path], typer.Argument(help="Files or folders to add to the vault.")],
    collection: Annotated[str | None, typer.Option("--collection", "-c", help="Target collection.")] = None,
    recursive: Annotated[bool, typer.Option("--recursive", "-r", help="Include sub-folders.")] = False,
    reprocess: Annotated[bool, typer.Option(help="Extract again even if the file is unchanged.")] = False,
    fmt: FmtOpt = Fmt.text,
) -> None:
    """Extract files and save them in the vault. Originals are never modified."""
    from localmind.service import gather_files, import_paths

    with guard(fmt):
        files, _, missing = gather_files(paths, recursive)
    if missing and not files:
        fail(f"Not found: {', '.join(missing)}", fmt)
    if not files:
        fail("No supported files found.", fmt, f"Supported: {', '.join(supported_extensions())}"
             + ("" if recursive else ". Use --recursive to include sub-folders."))
    created = not (home() / "vault.db").exists()
    v = open_vault(fmt, create=True)
    if created:
        note(f"Created a new vault at {home()}")
    show_progress = fmt is Fmt.text and not _state["quiet"] and is_terminal(sys.stderr) and len(files) > 1
    from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn

    progress = Progress(TextColumn("{task.description}"), BarColumn(), MofNCompleteColumn(), console=err(),
                        transient=True, disable=not show_progress)
    try:
        with progress, guard(fmt):
            task = progress.add_task("Extracting", total=len(files))

            def tick(f: Path) -> None:
                progress.update(task, description=f"Extracting {escape(f.name)}", advance=1)

            report = import_paths(v, paths, collection, recursive=recursive, reprocess=reprocess, on_file=tick)
    finally:
        v.close()
    summary = report.model_dump()
    results = summary["results"]
    counts = {k: summary[k] for k in ("created", "new_version", "unchanged", "failed")}
    skipped = report.skipped
    if fmt is Fmt.json:
        emit_json(summary)
    else:
        t = Table(title=None)
        t.add_column("File", overflow="fold")
        for col in ("Result", "Collection", "Ver", "Sections"):
            t.add_column(col)
        t.add_column("ID", no_wrap=True)
        style = {"created": "green", "new_version": "cyan", "unchanged": "dim", "failed": "red"}
        for r in results:
            t.add_row(escape(Path(r["path"]).name), f"[{style[r['action']]}]{r['action'].replace('_', ' ')}[/]",
                      r["collection"] or "", str(r["version"] or ""), str(r["sections"] if r["sections"] is not None
                                                                         else ""), r["document_id"] or "")
        c = out()
        c.print(t)
        for r in results:
            name = escape(Path(r["path"]).name)
            if r["action"] in ("failed", "unchanged"):
                c.print(f"[dim]{name}: {escape(r['reason'])}[/]")
            for w in r.get("warnings", []):
                c.print(f"[yellow]{name} (partial):[/] {escape(w)}")
        c.print(f"\n{counts['created']} added · {counts['new_version']} updated · {counts['unchanged']} unchanged "
                f"(duplicates) · {counts['failed']} failed · {len(skipped)} unsupported skipped"
                + (f" · {len(missing)} not found" if missing else ""))
        if counts["created"] or counts["new_version"]:
            c.print('[dim]Next: localmind ask "your question"[/]')
    if counts["failed"] or missing:
        raise typer.Exit(1)


# ---------------------------------------------------------------------------------------------- retrieval


def _options(mode: Mode, search_: SearchKind, collection: list[str] | None, file_type: list[str] | None,
             document: list[str] | None, max_tokens: int | None, max_results: int | None, all_versions: bool,
             offset: int, min_relevance: float | None, apply_time_hints: bool, match: Any = "auto") -> Any:
    from localmind.retrieval import RetrievalOptions

    return RetrievalOptions(mode=mode.value, search=search_.value, match=match, collections=collection or None,
                            file_types=[t.lower().lstrip(".") for t in file_type] if file_type else None,
                            document_ids=document or None, max_tokens=max_tokens, max_results=max_results,
                            versions="all" if all_versions else "current", offset=offset,
                            min_relevance=min_relevance or 0.0, apply_time_hints=apply_time_hints)


_CLI_HINTS = (
    (r"mode='(\w+)'", r"--mode \1"), (r"offset=(\d+)", r"--offset \1"), (r"max_tokens / max_chars", "--max-tokens"),
    (r"max_tokens", "--max-tokens"), (r"match='any'", "--match any"), (r"search='(\w+)'", r"--search \1"),
    (r"get_document\(document_id\)", "'localmind library <ID> --text'"), (r"document_ids", "--doc <ID>"),
)


def _cli_hint(text: str) -> str:
    """The library phrases next steps in API terms; show them as command-line flags."""
    import re

    for pattern, repl in _CLI_HINTS:
        text = re.sub(pattern, repl, text)
    return text


def _show(result: Any, fmt: Fmt) -> None:
    from localmind.retrieval import render_markdown

    if fmt is Fmt.json:
        emit_json(result)
        return
    if fmt is Fmt.markdown:
        typer.echo(render_markdown(result), nl=False)
        return
    c = out()
    i, t, b = result.interpreted, result.totals, result.budget
    c.print(f"[dim]{t.returned_documents} of {t.matching_documents} matching documents · search={i.search_used} · "
            f"mode={b.mode} · ~{b.estimated_tokens} tokens (estimate)[/]")
    if i.time_filter:
        c.print(f"[dim]time filter: {escape(i.time_filter)}[/]")
    if result.message:
        c.print(f"\n{escape(result.message)}")
    for n, d in enumerate(result.documents, 1):
        ver = f"v{d.version}" + ("" if d.is_current_version else " [yellow](older version)[/]")
        c.print(f"\n[bold]{n}. {escape(d.filename)}[/]  [dim]{d.collection} · {ver} · {d.document_id} · "
                f"relevance {d.relevance:.2f}[/]")
        for x in d.excerpts:
            c.print(f"   [cyan]{escape(x.ref_label)}[/] [dim]({x.relevance:.2f})[/]")
            if x.context:
                c.print(f"   [dim]{escape(x.context)}[/]")
            for line in x.text.splitlines() or [""]:
                c.print(f"     {escape(line)}")
            if x.also_in:
                c.print(f"   [dim]this passage, or part of it, is also in {', '.join(x.also_in)}[/]")
    if result.limits_applied:
        c.print(f"\n[dim]Limits: {escape('; '.join(result.limits_applied))}[/]")
    for s in result.next_steps:
        c.print(f"[dim]→ {escape(_cli_hint(s))}[/]")


ModeOpt = Annotated[Mode, typer.Option("--mode", "-m", help="How much to return.")]
SearchOpt = Annotated[SearchKind, typer.Option("--search", help="Keyword, semantic, hybrid, or auto.")]
CollOpt = Annotated[list[str] | None, typer.Option("--collection", "-c", help="Only these collections (repeatable).")]
TypeOpt = Annotated[list[str] | None, typer.Option("--type", "-t", help="Only these file types, e.g. pdf.")]
DocOpt = Annotated[list[str] | None, typer.Option("--doc", "-d", help="Only these document ids (repeatable).")]
TokOpt = Annotated[int | None, typer.Option("--max-tokens", help="Estimated token budget.", min=50)]
ResOpt = Annotated[int | None, typer.Option("--max-results", help="Maximum excerpts.", min=1)]
VerOpt = Annotated[bool, typer.Option("--all-versions", help="Also search earlier versions.")]
OffOpt = Annotated[int, typer.Option("--offset", help="Skip this many documents (paging).", min=0)]
class MatchKind(StrEnum):
    auto = "auto"
    all = "all"
    any = "any"


MatchOpt = Annotated[MatchKind, typer.Option("--match", help="Require all words, any word, or auto.")]
RelOpt = Annotated[float | None, typer.Option("--min-relevance", help="Drop excerpts below this (0–1).", min=0, max=1)]


@app.command()
def search(query: str, mode: ModeOpt = Mode.compact, search_: SearchOpt = SearchKind.auto,
           collection: CollOpt = None, file_type: TypeOpt = None, document: DocOpt = None,
           max_tokens: TokOpt = None, max_results: ResOpt = None, all_versions: VerOpt = False,
           offset: OffOpt = 0, min_relevance: RelOpt = None, match: MatchOpt = MatchKind.auto,
           fmt: FmtOpt = Fmt.text) -> None:
    """Search your knowledge. Use "double quotes" inside the query for an exact phrase."""
    from localmind.retrieval import search as do_search

    v = open_vault(fmt)
    with guard(fmt):
        r = do_search(v, query, _options(mode, search_, collection, file_type, document, max_tokens, max_results,
                                         all_versions, offset, min_relevance, False, match.value))
    v.close()
    _show(r, fmt)


@app.command()
def ask(question: str, mode: ModeOpt = Mode.compact, search_: SearchOpt = SearchKind.auto,
        collection: CollOpt = None, file_type: TypeOpt = None, document: DocOpt = None,
        max_tokens: TokOpt = None, max_results: ResOpt = None, all_versions: VerOpt = False,
        offset: OffOpt = 0, min_relevance: RelOpt = None, match: MatchOpt = MatchKind.auto,
        no_time: Annotated[bool, typer.Option("--no-time", help="Ignore phrases like 'last month'.")] = False,
        fmt: FmtOpt = Fmt.text) -> None:
    """Get cited evidence for a natural-language question (LocalMind does not write the answer)."""
    from localmind.retrieval import ask as do_ask

    v = open_vault(fmt)
    with guard(fmt):
        r = do_ask(v, question, _options(mode, search_, collection, file_type, document, max_tokens, max_results,
                                         all_versions, offset, min_relevance, not no_time, match.value))
    v.close()
    _show(r, fmt)


@app.command()
def compare(topic: str, document: DocOpt = None, collection: CollOpt = None, mode: ModeOpt = Mode.standard,
            search_: SearchOpt = SearchKind.auto, max_tokens: TokOpt = None, fmt: FmtOpt = Fmt.text) -> None:
    """Evidence on one topic from several documents, grouped per document, for comparison."""
    from localmind.retrieval import compare as do_compare

    if document is not None and len(document) == 1:
        fail("Give at least two --doc ids to compare, or none to use the best-matching documents.", fmt, code=2)
    v = open_vault(fmt)
    with guard(fmt):
        r = do_compare(v, topic, document_ids=document,
                       options=_options(mode, search_, collection, None, None, max_tokens, None, False, 0, None, True))
    v.close()
    _show(r, fmt)


@app.command()
def index(download: Annotated[bool, typer.Option("--download", help="Allow downloading the embedding model "
                                                 "(~67 MB, first time only). Without it, nothing is downloaded.")]
          = False, fmt: FmtOpt = Fmt.text) -> None:
    """Build or update the optional semantic-search index (local embeddings, no external API)."""
    from localmind.retrieval import index_embeddings, semantic_available

    ok, why = semantic_available()
    if not ok:
        fail(f"Semantic search is not installed ({why}).", fmt, f"Install it with: {install_command('semantic')}")
    v = open_vault(fmt)
    note("Embedding sections locally…" + (" (model download allowed)" if download else ""))
    with guard(fmt):
        rep = index_embeddings(v, allow_download=download)
    v.close()
    if fmt is Fmt.json:
        emit_json(rep)
    else:
        out().print(f"Embedded {rep.embedded} new section(s) with {rep.model} ({rep.dimensions} dims). "
                    "Semantic and hybrid search are ready.")


# ---------------------------------------------------------------------------------------------- library


@app.command()
def library(document_id: Annotated[str | None, typer.Argument(help="Show one document in detail.")] = None,
            collection: Annotated[str | None, typer.Option("--collection", "-c")] = None,
            text: Annotated[bool, typer.Option("--text", help="Print the full extracted text.")] = False,
            version: Annotated[int | None, typer.Option("--version", help="Which version (default: current).")]
            = None, fmt: FmtOpt = Fmt.text) -> None:
    """Browse documents, or show one with its versions and outline."""
    v = open_vault(fmt)
    with guard(fmt):
        if document_id is None:
            docs = v.list_documents(collection)
        else:
            detail = v.get_document(document_id, version)
            md = v.as_extraction(document_id, version).to_markdown() if text else None
    v.close()
    c = out()
    if document_id is None:
        if fmt is Fmt.json:
            emit_json([d.model_dump() for d in docs])
            return
        if fmt is Fmt.markdown:
            typer.echo("| ID | File | Collection | Type | Ver | Sections | Updated |\n|---|---|---|---|---|---|---|")
            for d in docs:
                typer.echo(f"| {d.id} | {d.filename} | {d.collection} | {d.file_type} | {d.current_version} | "
                           f"{d.section_count} | {d.updated_at[:10]} |")
            return
        if not docs:
            c.print('The library is empty. Add files with: localmind extract "file.pdf"')
            return
        t = Table()
        t.add_column("ID", no_wrap=True)
        t.add_column("File", overflow="fold", min_width=12)
        t.add_column("Collection", overflow="fold")
        t.add_column("Type")
        t.add_column("Ver", justify="right")
        t.add_column("Updated", no_wrap=True)
        for d in docs:
            name = escape(d.filename) + ("" if d.status == "ok" else " [yellow](partial)[/]")
            t.add_row(d.id, name, d.collection, d.file_type, str(d.current_version), d.updated_at[:10])
        c.print(t)
        c.print(f"[dim]{len(docs)} document(s). Details: localmind library <ID>[/]")
        return
    if fmt is Fmt.json:
        data = detail.model_dump()
        if md is not None:
            data["markdown"] = md
        emit_json(data)
        return
    if text and md is not None:
        typer.echo(md)
        return
    c.print(f"[bold]{escape(detail.filename)}[/]  [dim]{detail.id}[/]")
    c.print(f"Collection {detail.collection} · {detail.file_type} · current v{detail.current_version} · "
            f"{len(detail.sections)} sections · status {detail.status}\nSource: {escape(detail.source_path)}")
    t = Table(title="Versions")
    for col in ("Ver", "Imported", "SHA-256", "Extractor", "Status"):
        t.add_column(col)
    for ver in detail.versions:
        t.add_row(str(ver.version), ver.imported_at[:19], ver.sha256[:12], f"{ver.extractor} {ver.extractor_version}",
                  ver.status)
    c.print(t)
    for ver in detail.versions:
        for w in ver.warnings:
            c.print(f"[yellow]v{ver.version} warning:[/] {escape(w)}")
    heads = [s for s in detail.sections if s.kind == "heading"][:30]
    if heads:
        c.print("\n[bold]Outline[/]")
        for s in heads:
            c.print(f"  {escape(s.text[:80])} [dim]({escape(s.ref.label())})[/]")
    c.print(f"[dim]Full text: localmind library {detail.id} --text[/]")


@collections_app.callback(invoke_without_command=True)
def collections_list(ctx: typer.Context, fmt: FmtOpt = Fmt.text) -> None:
    """List collections (default action)."""
    if ctx.invoked_subcommand:
        return
    v = open_vault(fmt)
    cols = v.list_collections()
    v.close()
    if fmt is Fmt.json:
        emit_json([x.model_dump() for x in cols])
        return
    t = Table()
    for col in ("Name", "Documents", "Description", "Created"):
        t.add_column(col)
    for x in cols:
        t.add_row(x.name, str(x.document_count), escape(x.description), x.created_at[:10])
    out().print(t)


@collections_app.command("create")
def collections_create(name: str, description: Annotated[str, typer.Option("--description", "-d")] = "",
                       fmt: FmtOpt = Fmt.text) -> None:
    """Create a collection (lowercase letters, digits, - and _)."""
    v = open_vault(fmt)
    with guard(fmt):
        info = v.create_collection(name, description)
    v.close()
    if fmt is Fmt.json:
        emit_json(info)
    else:
        out().print(f"Created collection [bold]{info.name}[/]. Add files: localmind extract <path> -c {info.name}")


# ---------------------------------------------------------------------------------------------- portability


@app.command()
def export(kind: Annotated[ExportFmt, typer.Argument(help="markdown (one file per document) or json.")],
           collection: Annotated[str | None, typer.Option("--collection", "-c")] = None,
           out_dir: Annotated[Path | None, typer.Option("--out", "-o", help="Destination folder.")] = None,
           fmt: FmtOpt = Fmt.text) -> None:
    """Export knowledge as plain files that are readable without LocalMind."""
    from localmind.vault import export as do_export

    v = open_vault(fmt)
    with guard(fmt):
        info = do_export(v, kind.value, collection=collection, dest=out_dir)
    v.close()
    if fmt is Fmt.json:
        emit_json(info)
    else:
        out().print(f"Exported {info.documents} document(s) to {escape(str(info.path))}")


@app.command()
def backup(out_file: Annotated[Path | None, typer.Option("--out", "-o", help="Archive path (.lmvault.zip).")] = None,
           no_originals: Annotated[bool, typer.Option("--no-originals", help="Leave copied originals out.")] = False,
           fmt: FmtOpt = Fmt.text) -> None:
    """Create a self-verifying backup archive of the whole vault."""
    from localmind.vault import backup as do_backup

    v = open_vault(fmt)
    with guard(fmt):
        info = do_backup(v, out_file, include_originals=not no_originals)
    v.close()
    if fmt is Fmt.json:
        emit_json(info)
    else:
        out().print(f"Backup written: {escape(str(info.path))}\n[dim]{info.files} files, {info.bytes:,} bytes, "
                    "checksums included. Restore with: localmind restore <archive>[/]")


@app.command()
def restore(archive: Path,
            target: Annotated[Path | None, typer.Option("--target", help="Vault folder to restore into "
                                                        "(default: the current vault location).")] = None,
            overwrite: Annotated[bool, typer.Option("--overwrite", help="Replace an existing vault (it is moved "
                                                    "aside, not deleted).")] = False,
            verify_only: Annotated[bool, typer.Option("--verify-only", help="Only check the archive.")] = False,
            fmt: FmtOpt = Fmt.text) -> None:
    """Verify a backup and restore it (to any folder, on any OS)."""
    from localmind.vault import restore as do_restore
    from localmind.vault import verify_backup

    with guard(fmt):
        manifest = verify_backup(archive)
        if verify_only:
            emit_json(manifest) if fmt is Fmt.json else out().print("[green]Archive verified[/]: all checksums match.")
            return
        dest = target or home()
        if (dest / "vault.db").exists() and not overwrite:
            fail(f"A vault already exists at {dest}.", fmt,
                 "Use --target <new folder>, or --overwrite (the current vault is moved aside, not deleted).", 2)
        path = do_restore(archive, dest, overwrite=overwrite)
    if fmt is Fmt.json:
        emit_json({"restored_to": str(path), "verified": True})
    else:
        out().print(f"Restored and verified: {escape(str(path))}")


@app.command()
def delete(document_id: str,
           confirm: Annotated[str | None, typer.Option("--confirm", help="Confirmation token from a previous "
                                                       "'localmind delete <id>' run.")] = None,
           fmt: FmtOpt = Fmt.text) -> None:
    """Delete a document from the vault (two steps; the original file is never touched)."""
    v = open_vault(fmt)
    try:
        with guard(fmt):
            plan = v.plan_delete(document_id)
            if confirm is None and fmt is Fmt.text and is_terminal(sys.stdin) and is_terminal(sys.stdout):
                c = out()
                c.print(f"About to delete [bold]{escape(plan.filename)}[/] ({plan.collection}, {plan.versions} "
                        f"version(s)) from the vault.\n{plan.keeps}")
                typed = typer.prompt("Type the document id to confirm", default="", show_default=False)
                if typed.strip() != document_id:
                    fail("Confirmation did not match; nothing was deleted.", fmt, code=2)
                confirm = plan.confirm_token
            if confirm is None:
                if fmt is Fmt.json:
                    emit_json({"deleted": False, "plan": plan.model_dump(),
                               "next": f"localmind delete {document_id} --confirm {plan.confirm_token}"})
                else:
                    c = err()
                    c.print(f"Would delete [bold]{escape(plan.filename)}[/] ({plan.collection}, {plan.versions} "
                            f"version(s)); removes {len(plan.removes)} vault path(s). {plan.keeps}")
                    c.print(f"Nothing deleted. To confirm, run:\n  localmind delete {document_id} "
                            f"--confirm {plan.confirm_token}")
                raise typer.Exit(2)
            try:
                done = v.delete_document(document_id, confirm)
            except LocalMindError as exc:
                if "token" in str(exc):
                    fail("The confirmation token does not match (it changes whenever the document changes). "
                         "Nothing was deleted.", fmt, f"Get a fresh token with: localmind delete {document_id}")
                raise
    finally:
        v.close()
    if fmt is Fmt.json:
        emit_json({"deleted": True, "plan": done.model_dump()})
    else:
        out().print(f"Deleted {escape(done.filename)} from the vault. {done.keeps}")


# ---------------------------------------------------------------------------------------------- agent skill

skill_app = typer.Typer(help="Install the LocalMind Agent Skill for AI agents.", no_args_is_help=True)
app.add_typer(skill_app, name="skill")


class SkillClient(StrEnum):
    claude_code = "claude-code"
    codex = "codex"


@skill_app.command("install")
def skill_install(
    client: Annotated[SkillClient | None, typer.Option("--client", help="Install into this client's skills folder.")]
    = None,
    project: Annotated[bool, typer.Option("--project", help="Use the client's project folder (current directory) "
                                          "instead of your personal one.")] = False,
    dest: Annotated[Path | None, typer.Option("--dest", help="Install into <folder>/localmind instead.")] = None,
    force: Annotated[bool, typer.Option("--force", help="Replace an existing copy (it is moved aside, not "
                                        "deleted).")] = False,
    fmt: FmtOpt = Fmt.text,
) -> None:
    """Copy the skill (SKILL.md + references) into an agent's skills folder."""
    from localmind.service import install_skill, skill_destination

    if (client is None) == (dest is None):
        fail("Give exactly one of --client or --dest.", fmt,
             "Examples: localmind skill install --client claude-code | --client codex --project | --dest <folder>", 2)
    with guard(fmt):
        target = skill_destination(client.value if client else None, project=project, dest=dest)
        path, moved = install_skill(target, force=force)
    if fmt is Fmt.json:
        emit_json({"installed": str(path), "replaced_copy_moved_to": str(moved) if moved else None})
        return
    out().print(f"Installed the LocalMind skill to {escape(str(path))}")
    if moved:
        out().print(f"[dim]Previous copy kept at {escape(str(moved))}[/]")
    out().print("[dim]The agent also needs the 'localmind' command on its PATH (or the MCP server).[/]")


@skill_app.command("path")
def skill_path() -> None:
    """Print where the bundled skill folder is."""
    from localmind.service import skill_source

    with guard(Fmt.text):
        typer.echo(str(skill_source()))


# ---------------------------------------------------------------------------------------------- MCP


@app.command()
def serve(allow_dir: Annotated[list[Path] | None, typer.Option(
              "--allow-dir", help="A folder AI agents may extract files from (repeatable). "
                                  "Default: none; agents can search the vault but not read files.")] = None,
          allow_write_dir: Annotated[list[Path] | None, typer.Option(
              "--allow-write-dir", help="A folder AI agents may create backups, exports and restores in "
                                        "(repeatable). Default: only the vault's backups/ and exports/.")] = None,
          ) -> None:
    """Run the LocalMind MCP server over local stdio for compatible MCP clients."""
    try:
        from localmind.mcp_server import serve as run_server
    except ImportError:
        fail('The MCP server needs the optional "mcp" extra.', hint=f"Install it with: {install_command('mcp')}")
    run_server(_state["home"], [str(d) for d in allow_dir] if allow_dir else None,
               [str(d) for d in allow_write_dir] if allow_write_dir else None)


# ---------------------------------------------------------------------------------------------- config

_LIMIT_FIELDS = set(Settings().limits.model_dump())


def _config_path() -> Path:
    return home() / "config.toml"


def _toml(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _write_settings(s: Settings) -> None:
    from localmind.vault.layout import atomic_write_text

    default = Settings()
    lines = ["# LocalMind configuration, written by 'localmind config set'. See docs/cli.md (localmind config).", ""]
    lines += [f"keep_originals = {_toml(s.keep_originals)}", f"default_collection = {_toml(s.default_collection)}",
              "", "[limits]"]
    for k, val in s.limits.model_dump().items():
        if val != getattr(default.limits, k):
            lines.append(f"{k} = {_toml(val)}")
    atomic_write_text(_config_path(), "\n".join(lines) + "\n")


def _parse(raw: str) -> Any:
    low = raw.strip().lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    try:
        return int(raw)
    except ValueError:
        try:
            return float(raw)
        except ValueError:
            return raw


@config_app.command("show")
def config_show(fmt: FmtOpt = Fmt.text) -> None:
    """Show effective settings (defaults plus config.toml)."""
    with guard(fmt):
        s = load_settings(home())
    if fmt is Fmt.json:
        emit_json({"path": str(_config_path()), "exists": _config_path().exists(), "settings": s.model_dump()})
        return
    c = out()
    c.print(f"[dim]{escape(str(_config_path()))}{'' if _config_path().exists() else ' (not created yet)'}[/]")
    c.print(f"keep_originals = {_toml(s.keep_originals)}\ndefault_collection = {_toml(s.default_collection)}")
    for k, val in s.limits.model_dump().items():
        c.print(f"limits.{k} = {escape(_toml(val))}")


@config_app.command("path")
def config_path() -> None:
    """Print the config file location."""
    typer.echo(str(_config_path()))


@config_app.command("get")
def config_get(key: str) -> None:
    """Print one setting, e.g. keep_originals or limits.ocr."""
    s = load_settings(home())
    data = s.model_dump()
    if key.startswith("limits."):
        sub = key.split(".", 1)[1]
        if sub not in _LIMIT_FIELDS:
            fail(f"Unknown setting '{key}'.", hint="See: localmind config show")
        typer.echo(_toml(data["limits"][sub]))
    elif key in ("keep_originals", "default_collection"):
        typer.echo(_toml(data[key]))
    else:
        fail(f"Unknown setting '{key}'.", hint="See: localmind config show")


@config_app.command("set")
def config_set(key: str, value: str) -> None:
    """Change a setting, e.g. `localmind config set limits.ocr false`. Values are validated first."""
    if not (home() / "vault.db").exists() and not _config_path().exists():
        fail(f"No LocalMind vault at {home()}.", hint="Run 'localmind init' first.")
    with guard(Fmt.text):
        data = load_settings(home()).model_dump()
    parsed = _parse(value)
    if key.startswith("limits."):
        sub = key.split(".", 1)[1]
        if sub not in _LIMIT_FIELDS:
            close = difflib.get_close_matches(sub, sorted(_LIMIT_FIELDS), n=1)
            fail(f"Unknown setting '{key}'.", hint=f"Did you mean 'limits.{close[0]}'?" if close else None)
        data["limits"][sub] = parsed if not isinstance(data["limits"][sub], str) else value
    elif key in ("keep_originals", "default_collection"):
        data[key] = parsed if key == "keep_originals" else value
    else:
        fail(f"Unknown setting '{key}'.", hint="See: localmind config show")
    try:
        new = Settings.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        fail(f"Invalid value for {key}: {first['msg']} (got {value!r}).")
    _write_settings(new)
    dumped = new.model_dump()
    shown = dumped["limits"][key[7:]] if key.startswith("limits.") else dumped[key]
    out().print(f"Set {key} = {escape(_toml(shown))}")


# ---------------------------------------------------------------------------------------------- entry point


def normalize_args(argv: list[str]) -> list[str]:
    """Accept the global -q/--quiet anywhere on the line, not only before the command."""
    if "--" in argv:
        head, tail = argv[:argv.index("--")], argv[argv.index("--"):]
    else:
        head, tail = argv, []
    if any(a in ("-q", "--quiet") for a in head):
        return ["--quiet", *[a for a in head if a not in ("-q", "--quiet")], *tail]
    return argv


def main() -> None:
    _utf8_streams()
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")  # keep download progress, hide token nags
    try:
        app(args=normalize_args(sys.argv[1:]), prog_name="localmind")
    except SystemExit:
        raise
    except OSError as exc:
        # The reader went away (`localmind ... | head`): Windows reports EINVAL, POSIX EPIPE. Exit quietly.
        if isinstance(exc, BrokenPipeError) or exc.errno in (errno.EPIPE, errno.EINVAL):
            with contextlib.suppress(OSError):
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            raise SystemExit(1) from None
        if os.environ.get("LOCALMIND_DEBUG"):
            raise
        err().print(f"[bold red]Error:[/] {escape(str(exc))}")
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        err().print("Interrupted; the vault is unchanged by the unfinished step.")
        raise SystemExit(130) from None
    except Exception as exc:  # last resort: no tracebacks for users unless asked
        if os.environ.get("LOCALMIND_DEBUG"):
            raise
        err().print(f"[bold red]Unexpected error:[/] {escape(type(exc).__name__)}: {escape(str(exc))}")
        err().print("[dim]Set LOCALMIND_DEBUG=1 to see the full traceback, and please report it.[/]")
        raise SystemExit(1) from None


_ = DEFAULT_CONFIG  # re-exported for docs/tests
