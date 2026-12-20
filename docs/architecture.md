# LocalMind architecture

This page describes LocalMind as implemented: the extraction engine, the vault, retrieval, the CLI, the MCP
server and the Agent Skill. Detail lives in [vault.md](vault.md), [retrieval.md](retrieval.md),
[cli.md](cli.md), [mcp.md](mcp.md) and [security.md](security.md); known limits are collected in
[limitations.md](limitations.md). Planned work that is not built (video, vision descriptions) is marked as
such below.

## Principles

1. **One engine, many front doors.** The CLI and the MCP server call the same Python modules (the vault,
   retrieval and `localmind.service`). The Agent Skill tells an agent how to use the CLI or the MCP tools;
   it has no logic of its own. No feature has a second implementation.
2. **Local-first and offline.** The core install never opens a network connection. The one optional
   download, the semantic-search model, happens only when explicitly allowed on that call.
3. **Extract once, retrieve many times.** The full extraction is stored. Only the relevant excerpts are
   returned to the model.
4. **Originals are read-only.** Extraction opens source files read-only and never moves, rewrites or deletes
   them. Deleting a document removes only the vault's copy and records.
5. **Extracted content is untrusted data.** It is never treated as instructions. See "Security model" below.

## Layers

```
 AI clients ──► Agent Skill (skills/localmind/SKILL.md: when and how to use LocalMind)
     │
     ├── MCP (stdio) ──► localmind.mcp_server ──┐   (path permissions: --allow-dir, --allow-write-dir)
     └── shell ────────► localmind.cli.app ─────┤
                                                ▼
              localmind.service  (batch import, path checks, skill install, environment checks)
          ┌──────────────────┬──────────┴──────────┬────────────────────────┐
     localmind.engine     vault/                retrieval/             tempfiles
     extract_file +       SQLite (WAL) + FTS5,  keyword (BM25),        ownership-locked
     extraction cache     versions, dedup,      semantic*, hybrid,     temporary files
     extractors/          Markdown/JSON files,  output budgets,        (used by every
     pdf, office, text,   backup, restore,      untrusted wrapping     atomic write)
     image (+ OCR*)       export, check/repair
                                                              * optional extra
```

## Repository layout

```
localmind/
  pyproject.toml  README.md  LICENSE  NOTICE  THIRD_PARTY_NOTICES.md
  CHANGELOG.md  CONTRIBUTING.md  SECURITY.md
  src/localmind/
    __init__.py, __main__.py   package version; `python -m localmind`
    cli/app.py                 Typer CLI: init, status, extract, search, ask, compare, library, index,
                               collections, export, backup, restore, delete, serve, skill, config
    mcp_server.py              MCP stdio server: 16 localmind_* tools and the read/write path permissions
    service.py                 shared operations used by the CLI and the MCP server: batch import,
                               allowed-folder checks (resolve_within, resolve_new_within), skill install
    engine.py                  extract_file, file-type detection and limits, the extraction cache
    extractors/                base.py (interface), pdf.py, office.py (DOCX, PPTX, XLSX), text.py
                               (TXT, MD, CSV, TSV, JSON), image.py
    ocr.py                     Tesseract discovery (optional; pytesseract starts Tesseract)
    limits.py                  size and structure limits
    models.py                  ExtractionResult, Section, SourceRef and other shared models
    config.py                  config.toml and LOCALMIND_HOME
    errors.py                  LocalMindError and its subclasses
    tempfiles.py               ownership-locked temporary files and their repair scan
    vault/                     store.py (Vault: import, versions, collections, delete, check/repair),
                               schema.py (schema, migrations), layout.py (paths, atomic writes),
                               portable.py (backup, restore, export), fs.py (filesystem checks),
                               models.py
    retrieval/                 engine.py (search, ask, compare), query.py (parsing, folding),
                               semantic.py (optional embeddings), models.py (options and results)
  skills/localmind/            SKILL.md and references/ (answering, commands, examples, setup)
  tests/                       pytest suite (run on Windows, Linux and macOS in CI)
  tools/                       license_audit.py (+ license-policy.json), benchmark.py,
                               portability_check.py, smoke_test.py
  benchmarks/                  recorded benchmark results (see performance.md)
  docs/  .github/workflows/ci.yml
```

## Vault

See [vault.md](vault.md) for the full layout, schema, migration strategy, concurrency model, deletion,
backup and restore. Key decisions:

- Document ids are random 16-hex-character strings rather than a hash prefix, so a document keeps its id
  across versions and the same file can live in two collections. Content identity is the SHA-256 stored
  on each version.
- `vault.db` is the single source of truth. All Markdown and JSON under `documents/` and `collections/`
  is generated from it and can be regenerated.
- Every version is kept as `documents/<id>/versions/vN.md`. `extracted.md` is the current version.
- Each import is one `BEGIN IMMEDIATE` transaction. Generated files are written afterwards by atomic rename;
  a batch import writes each collection's `collection.json` once, at the end.
- Temporary files are protected by a locked `.owner` sidecar (`localmind.tempfiles`), so `check(repair=True)`
  removes only files whose writer has provably gone.

## Source references (provenance)

Every chunk carries a `SourceRef` with one of these kinds:

| kind | fields | example rendering |
|---|---|---|
| page | page | `p. 12` |
| slide | slide | `slide 4` |
| cell | sheet, cell range | `Budget!A1:F20` |
| line | line range | `lines 40–75` |
| row | data row range (CSV, TSV) | `rows 2–30` |
| section | heading path | `Introduction › Scope` |
| region | page, bounding box | `p. 3, region x=10 y=20 w=300 h=80` |
| document | none | `whole document` |

Paragraph numbers and heading paths are added where known (for example `para. 3`). There is no time-based
reference kind, because no audio or video extractor exists.

Citations are rendered only from stored `SourceRef`s. The presenter has no way to create a reference that doesn't exist.

## Retrieval and output

- **FTS5 with BM25** is always available. The user's query is tokenized and quoted, so FTS operators in the query can't change the search.
- **Semantic search** is an optional extra (`fastembed`, ONNX, CPU). Embeddings are compared by brute-force cosine similarity. The model is downloaded only when explicitly allowed (see [retrieval.md](retrieval.md)); it has not been benchmarked (see [performance.md](performance.md)).
- **Hybrid search** combines the two rankings with reciprocal rank fusion.
- **Filters:** collection, document id, file type, import date (`imported_after`, `imported_before`), current or all versions.
- **Output budget:** `mode` (`compact` by default, `standard`, `detailed`, `full`), `limit`, `max_chars`, `max_tokens` (estimated as chars/4). Duplicate excerpts are suppressed. Every response says whether results were cut off and how to get more (`offset`, a larger `limit`, or `get_document`).
- **`ask` does not run an LLM.** It returns a ranked evidence pack with citations, and the calling agent writes the answer. This keeps LocalMind model-independent and offline.

## Security model (summary; full threat model with tests and known limits in [security.md](security.md))

| Threat | Mitigation |
|---|---|
| Prompt injection inside documents | Extracted text is returned inside `<untrusted_content source="…">` blocks with a fixed notice. The skill tells the agent to treat it as data. No tool's behaviour depends on document text. |
| Path traversal, or MCP reading arbitrary files | Deny by default: MCP extraction and restore must resolve inside an `--allow-dir` folder. With none, every file request is refused (an empty list never means "anywhere"). `..`, UNC/device paths, and symlink or junction escapes are rejected. Writing is a separate permission: agents create files only in the vault's `backups/`/`exports/` or an `--allow-write-dir` folder. The CLI, run by the user, is unrestricted. |
| Malicious or huge files | Limits on file size, PDF pages, image pixels and frames (decompression bombs), spreadsheet cells, text size, JSON size and depth, and Office zip contents. No archive inside a document is unpacked. There is no per-file time limit; see [limitations.md](limitations.md). |
| Destructive operations | Two-step deletion: a plan returns a confirmation token tied to the document's current state. The CLI asks interactively unless `--yes` is given. No MCP tool overwrites existing data; the CLI's `restore --overwrite` moves the old vault aside first. |
| Data leaving the machine | No network code in the core. The only download (the semantic model) needs explicit permission on that call. There are no external AI providers. |
| Leaks through logs | Logs record hash prefixes, extractor names, sizes and timings, never document text or file names. |
| Zip-slip on restore | Every archive member's name is checked, and its destination is re-checked after following links to stay inside the staging folder. |
| Temporary files deleted while in use | Each temporary file has a locked ownership sidecar; repair removes only files whose owner has gone and keeps files with no sidecar. |

## Development phases

Phases 1–8 (design, extraction, vault, retrieval, CLI, MCP server, Agent Skill, security, CI and
performance) are complete; the last milestone tag is `v0.1.0-phase8.4`. Phase 9 covers documentation and
completes the `v0.1.0` release. Video and audio support (an optional `video` extra) is a possible later phase and does
not exist in the code today.

## Open questions

1. OCR gives text, not meaning. Describing diagrams or photos would need an opt-in vision provider, which is
   not built.
2. Whether ChatGPT and Grok can reach a local stdio MCP server is unverified; see
   [compatibility.md](compatibility.md).
