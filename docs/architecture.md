# LocalMind architecture

Status: **Phase 1 design. Proposed, awaiting approval.** Nothing in this document is implemented yet.

## Principles

1. **One engine, many front doors.** The CLI, the MCP server and the Agent Skill all call the same Python service layer (`localmind.api`). No feature has a second implementation.
2. **Local-first and offline.** The core install never opens a network connection. Optional features that would (an external vision API, a first-time model download) are off by default, need explicit configuration, and say so when used.
3. **Extract once, retrieve many times.** The full extraction is stored. Only the relevant excerpts are returned to the model.
4. **Originals are read-only.** Extraction opens source files read-only and never moves, rewrites or deletes them. Deleting a document removes only the vault's copy and records.
5. **Extracted content is untrusted data.** It is never treated as instructions. See "Security model" below.

## Layers

```
 AI clients ──► Agent Skill (SKILL.md: when/how to use LocalMind)
     │
     ├── MCP (stdio) ──► localmind.mcp_server ─┐
     └── shell ────────► localmind.cli ────────┤
                                               ▼
                                   localmind.api  (service layer, Pydantic in/out)
          ┌──────────────┬──────────────┬──────┴───────┬────────────────┐
     extractors/      chunker        vault/          retrieval/       presenter
     pdf, image,      (keeps         SQLite + FTS5   fts, semantic*,  compact | standard |
     office, text,    SourceRef)     Markdown files  hybrid, budget   detailed | full
     video*                          backup/restore
          └──────────────── security/ (path guard, limits, untrusted wrapping) ─────┘
                                                              * optional extra
```

## Repository layout (target)

```
localmind/
  pyproject.toml  README.md  LICENSE  NOTICE  THIRD_PARTY_NOTICES.md  SECURITY.md ...
  src/localmind/
    api.py            service layer: extract, search, ask, summarize, compare, library,
                      index, export, delete, status, config, backup, restore
    models.py         Pydantic models: SourceRef, Section, Chunk, Document, SearchHit, results
    config.py         TOML config + env overrides (LOCALMIND_HOME)
    extractors/       base.py (registry + interface), pdf.py, image.py, office.py, text.py, video.py
    vault/            db.py (schema, migrations), store.py, backup.py
    retrieval/        fts.py, semantic.py, hybrid.py, budget.py
    security/         paths.py, limits.py, untrusted.py
    summarize.py      deterministic extractive summary (no LLM)
    cli.py            Typer app
    mcp_server.py     MCP stdio server
  skill/localmind/    SKILL.md, agents/openai.yaml, references/, scripts/
  integrations/       claude-code/, codex/, mcp-clients/ (config snippets, slash-command aliases)
  tests/  docs/  .github/
```

Folders are created only when they contain working code.

## Vault

The default location is `~/LocalMind`. It can be overridden with `LOCALMIND_HOME` or with `--home` on any command.

```
LocalMind/
  config.toml
  vault.db                          SQLite: documents, versions, chunks, chunks_fts, collections, embeddings
  documents/<doc_id>/
      extracted.md                  full extraction with anchors (## Page 3, [00:12:05-00:12:40], Slide 4, Sheet1!A1:D9)
      extracted.v<N>.md             earlier versions, kept when a document is reprocessed
      summary.md
      meta.json                     portable copy of the document record
      assets/                       extracted images and keyframes
  originals/                        only if keep_originals = true (default false: the source path and hash are recorded instead)
  exports/  backups/  logs/
```

**Portability across Windows, Linux and macOS:**
- Every path stored in the database is relative to the vault root and uses `/` separators.
- Generated file names are restricted to `[a-z0-9._-]`. Windows reserved names (CON, NUL, …) are avoided, and names are at most 100 characters.
- Text is stored as UTF-8 with `\n` line endings.
- SQLite files are cross-platform. Backups are plain `.zip` files.

**Document identity:**
- `doc_id` is the first 16 hex characters of the file's SHA-256.
- Adding identical bytes again is a no-op unless `--reprocess` is given. Reprocessing increments the `version` and records it in the `versions` table.

**Per-document record:** id, original filename, source path, SHA-256, file type, size, collection, extraction method(s), created and processed timestamps (UTC ISO-8601), status (`ok | partial | failed`), warnings, paths to the extraction and summary, and version.

## Source references (provenance)

Every chunk carries a `SourceRef` with one of these kinds:

| kind | fields | example rendering |
|---|---|---|
| page | page | `p. 12` |
| slide | slide | `slide 4` |
| cell | sheet, cell range | `Budget!A1:F20` |
| timestamp | start_s, end_s | `00:12:05–00:12:40` |
| region | page or frame, bbox | `p. 3 region (x,y,w,h)` |
| line | line range | `lines 40–75` |
| section | heading path | `Introduction › Scope` |

Citations are rendered only from stored `SourceRef`s. The presenter has no way to create a reference that doesn't exist.

## Retrieval and output

- **FTS5 with BM25** is always available. The user's query is tokenized and quoted, so FTS operators in the query can't change the search.
- **Semantic search** is an optional extra (`fastembed`, ONNX, CPU). Embeddings are stored as float32 blobs and compared by brute-force cosine similarity, which is fine up to roughly 100k chunks. The model is downloaded only when the user runs `localmind index --embed`.
- **Hybrid search** combines the two rankings with reciprocal rank fusion.
- **Filters:** collection, doc_id, file type, date.
- **Output budget:** `mode` (compact by default), `limit`, `max_chars`, `max_tokens` (estimated as chars/4). Duplicate excerpts are suppressed. Every response says whether results were cut off and how to get more (`offset`, a larger `limit`, or `get_document`).
- **`ask` does not run an LLM.** It returns a ranked evidence pack with citations, and the calling agent writes the answer. This keeps LocalMind model-independent and offline.

## Security model (summary; full threat model in docs/security.md during Phase 8)

| Threat | Mitigation |
|---|---|
| Prompt injection inside documents | Extracted text is returned inside `<untrusted_content source="…">` blocks with a fixed notice. The skill tells the agent to treat it as data. No tool's behaviour depends on document text. |
| Path traversal, or MCP reading arbitrary files | MCP and skill requests must resolve inside `allowed_dirs` (empty by default; the user adds directories). `..`, UNC/device paths, and symlink or junction escapes are rejected. |
| Malicious or huge files | Limits on file size, PDF pages, image pixels (decompression bombs), spreadsheet cells, JSON depth and video duration. Parse timeouts. No archives are unpacked. |
| Destructive operations | Two-step deletion: a dry run returns a single-use confirmation token. The CLI asks interactively unless `--yes` is given. Restore makes an automatic backup first. |
| Data leaving the machine | No network code in core. External providers need both a config setting and a per-call opt-in, and every result they produce is labelled. |
| Leaks through logs | Logs record ids, sizes and timings, never document text or secrets. |
| Zip-slip on restore | Every archive member is checked before extraction. |

## Phases (each ends with a review gate)

| # | Phase | Deliverable |
|---|---|---|
| 1 | Research, architecture, licensing | this file, compatibility.md, licensing.md |
| 2 | Extraction engine | PDF, Office, text, image (OCR optional) extractors and tests |
| 3 | Vault | schema, store, dedup, versions, backup/restore, export |
| 4 | Retrieval and output | FTS, filters, budgets, modes, ask evidence packs, optional semantic search |
| 5 | CLI | all commands, help, confirmation prompts |
| 6 | MCP server | tools, schemas, path guard, two-step delete |
| 7 | Skill and adapters | SKILL.md, openai.yaml, references, integrations, validator |
| 8 | Security and CI | threat model, security tests, GitHub Actions on 3 OSes |
| 9 | Docs and release | README, docs/, governance files, demo |
| 10 | Video (optional extra) | ffmpeg plus faster-whisper, keyframes |

## Known risks

1. Tesseract is not installed on the development machine, so OCR paths can't be tested here until it is.
2. Grok and ChatGPT may not be able to reach a local stdio MCP server. Their support is documented only as far as official docs confirm. See compatibility.md.
3. OCR gives text, not meaning. Describing diagrams or photos requires an opt-in vision provider.
4. Speaker separation (pyannote) is heavy and uses gated models, so it is deferred.
5. The demo of two clients sharing one vault can only use clients that are actually installed on the test machine.
