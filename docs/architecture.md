# LocalMind architecture

Status: Phase 1 design, approved. Phases 2 (extraction), 3 (vault), 4 (retrieval, see [retrieval.md](retrieval.md)) 5 (CLI, see [cli.md](cli.md)) 6 (MCP server, see [mcp.md](mcp.md)) and 7 (Agent Skill, see `skills/localmind/`) are implemented. Phase 8.1 adds CI (`.github/workflows/ci.yml`) and the licence audit (`tools/`). Phase 8.2 adds cross-OS vault portability, macOS Tesseract discovery, safe skill replacement and the 3x3 OS/Python MCP smoke matrix, all verified in CI (see [compatibility.md](compatibility.md)). Later sections describe planned work.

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

Implemented in Phase 3. See [vault.md](vault.md) for the full layout, schema, migration strategy,
concurrency model, deletion, backup and restore. Changes from the Phase 1 proposal:

- Document ids are random 16-hex-character strings rather than a hash prefix, so a document keeps its id
  across versions and the same file can live in two collections. Content identity is the SHA-256 stored
  on each version.
- `vault.db` is the single source of truth. All Markdown and JSON under `documents/` and `collections/`
  is generated from it and can be regenerated.
- Every version is kept as `documents/<id>/versions/vN.md`. `extracted.md` is the current version.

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

## Security model (summary; full threat model with tests and known limits in [security.md](security.md))

| Threat | Mitigation |
|---|---|
| Prompt injection inside documents | Extracted text is returned inside `<untrusted_content source="…">` blocks with a fixed notice. The skill tells the agent to treat it as data. No tool's behaviour depends on document text. |
| Path traversal, or MCP reading arbitrary files | Deny by default: MCP extraction and restore must resolve inside an `--allow-dir` folder. With none, every file request is refused (an empty list never means "anywhere"). `..`, UNC/device paths, and symlink or junction escapes are rejected. Writing is a separate permission: agents create files only in the vault's `backups/`/`exports/` or an `--allow-write-dir` folder. The CLI, run by the user, is unrestricted. |
| Malicious or huge files | Limits on file size, PDF pages, image pixels (decompression bombs), spreadsheet cells, JSON depth and video duration. No archives are unpacked. (Parse timeouts are not implemented yet; see security.md.) |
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
