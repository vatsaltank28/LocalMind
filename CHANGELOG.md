# Changelog

All notable changes to LocalMind are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

The milestone tags (`v0.1.0-phase8.1`, `v0.1.0-phase8.4`) mark verified development checkpoints, not releases.
Dates on the development phases are Git commit dates.

## [Unreleased]

Nothing yet.

## [0.1.1] - release date to be set

- **The Python package is now called `localmind-vault`** (was `localmind`), because an unrelated project has that name
  on PyPI. The `localmind` command and `import localmind` are unchanged. When upgrading from 0.1.0, run
  `pip uninstall localmind` before installing. LocalMind is not on PyPI; install commands and error messages now
  name this repository.
- Security: the minimum Pillow version is now 13.0.0 (was 10.3). CI temporarily ignores one Pillow advisory that
  has no patched release yet, CVE-2026-137940; LocalMind does not use the affected `ImageMath` module. See
  [docs/security.md](docs/security.md#accepted-dependency-vulnerabilities-temporary).
- `ask` ranks the newest edition first when a question asks for the current or latest value, using the document ID
  or title and the version or date that the files state. The result says when this happened.
- Fixed duplicate detection hiding passages that only look alike. It used to accept 90% shared words, so passages
  differing in one word, number or sign could be merged, within a document too. A passage is now suppressed only
  when its words, numbers and symbols are repeated in the same order, ignoring formatting. The exceptions are headings
  and PDF tables that the same document's evidence already shows. Reworded copies are now all shown. See
  [docs/retrieval.md](docs/retrieval.md#how-ranking-works) for what counts as formatting and the known limits.
- A shared title alone no longer produces an "also in" note.
- Markdown evidence is shorter: attributes that can be inferred are left out. JSON output keeps every field.
- Retrieval evidence now exposes per-excerpt query coverage, matched and missing query terms, and optional OCR confidence.
- Reuse the candidate token set when computing evidence metadata, avoiding duplicate tokenization. Older vault sections without confidence remain supported.
- The Agent Skill now tells agents to inspect partial query matches and treat Tesseract confidence as a heuristic, never as proof that OCR text is correct.
- Added regression coverage for OCR confidence and query-term transparency in retrieved evidence.

- Fixed a Windows vault-path check that could reject valid paths when `Path.resolve()` returned an extended-length path during concurrent file replacement. Drive and UNC path spellings are normalised for comparison while symlink resolution and outside-vault rejection remain intact.
- Fixed concurrent imports into one vault from separate processes: an older collection manifest (`collection.json`)
  could overwrite a newer one, and on Windows the import could fail with a permission error. Manifest writes now
  take turns through a lock file in the vault.
- One `Vault` instance can now be shared safely between threads: every use of its database connection is
  serialised, so threads no longer interleave statements or see each other's uncommitted changes.
- A transaction whose commit fails is now rolled back instead of being left open for later statements to join.
- On Windows, removing a temporary file's ownership record is retried briefly when `check()` has it open, so it
  is no longer left behind and reported as a leftover file.
- Tests: the expected-failure workaround for the Windows extended-path problem was removed, now that it is fixed.

## [0.1.0] - 2026-12-20

The first release of LocalMind, at alpha stage. Known limits are in [docs/limitations.md](docs/limitations.md).

- **Extraction** from PDF, DOCX, PPTX, XLSX, TXT, Markdown, CSV and JSON, and from images with optional OCR,
  with a source reference on every section.
- **A local vault** in SQLite, with collections, deduplication, versions, verified backup and restore, and
  Markdown and JSON export.
- **Search and cited evidence:** keyword search, plus optional semantic and hybrid search with a local model.
  LocalMind returns verbatim excerpts and runs no language model.
- **Three interfaces:** the `localmind` command, an MCP server with 16 tools over local stdio, and an Agent
  Skill.
- **Security defaults:** the MCP server reads no files unless a folder is allowed, writing is a separate
  permission, and excerpts are wrapped as untrusted content.

The development history of this release follows, newest first.

### Phase 9: documentation and release preparation (from 2026-12-18)

- README rewritten, and `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, `THIRD_PARTY_NOTICES.md` and
  `docs/limitations.md` added.
- Vulnerabilities are reported through GitHub's private vulnerability reporting.
- Package metadata: Alpha classifier, project links, and third-party notices included in the package.

### Phase 8.4: performance and reliability (2026-12-18, `1995de6`, milestone `v0.1.0-phase8.4`)

- **Batch imports** write each collection manifest once, at the end, instead of after every file. That
  removed quadratic work: about 35% faster first import at 1,000 documents, measured.
- **Document listing** uses one SQL query instead of one per document.
- **Manifest checks:** `check()` compares the full content of `collection.json` with the database, so a stale
  manifest left by an interrupted batch is detected. `check(repair=True)` rewrites it immediately, also
  inside a batch.
- **Keyword search:** an exact ASCII fast path for accent folding, and candidate text tokenised once.
  Results are identical; search was about 4–5× faster in the benchmark.
- **Restore** resolves the staging folder once and creates each folder once, about 20% faster. Every archive
  member's destination is still checked.
- **Temporary files** now carry a locked `.owner` sidecar. `check(repair=True)` removes only files whose
  writer has provably gone, and keeps and reports files that are in use, have no sidecar, or can't be
  checked. Real-process crash tests run on Windows, Linux and macOS.
- **`CheckReport` has a `notes` field** for files deliberately left alone.
- `tools/benchmark.py` (standard library only, with deterministic generated datasets), recorded results in
  `benchmarks/`, and `docs/performance.md`.

### Phase 8.3: security hardening (2026-12-18, `9a77f7c`)

- **Changed: the MCP server reads no files without `--allow-dir`.** An empty allowlist is never treated as
  "anywhere". Vault search and retrieval keep working, and the CLI is unchanged.
- **Writing is a separate permission** (`--allow-write-dir`). Backup and export go only to the vault's own
  `backups/` and `exports/` folders (only while they resolve inside the vault) or an allowed folder.
  Restore needs `--allow-write-dir`.
- Refusals name the path as given, never a symlink's resolved target.
- Restore checks that its archive comes from an allowed folder.
- Ruff's `S` (Bandit) rules apply in full to `src/`. `pip-audit` checks every clean install in CI.
- `docs/security.md` added: the threat model, with the tests that prove each defence.

### Phase 8.2: portability and CI coverage (2026-12-18, `89dc16a` to `e27b508`)

- **Source identity** follows each filesystem's real case and Unicode rules.
- **Restore never damages an existing vault:** a failed move-in rolls back, and a failed rollback names the
  intact `.pre-restore-*` folder.
- **Vaults on detectable network storage are refused.**
- **CI:** a 3×3 cross-OS backup/restore matrix (`tools/portability_check.py`).
- **Tesseract on macOS** is found in Homebrew's fixed locations when PATH is minimal.
- **Safer skill replacement:** `localmind skill install --force` swaps the new copy in atomically, with
  rollback.
- **CI:** build and clean install on all 9 OS and Python combinations. The MCP smoke test makes a real
  `tools/call`.
- **Licence audit:** `pip`, `setuptools` and `wheel` are skipped only while nothing installed requires
  them.
- Documentation and compatibility updates.

### Phase 8.1: CI foundation and licence audit (2026-12-17, `1fa5d80`, `82a3831`, milestone `v0.1.0-phase8.1`)

- **GitHub Actions CI:**
  - tests on Windows, Ubuntu and macOS with Python 3.11–3.13;
  - Ruff, mypy, and official `skills-ref` validation;
  - wheel and source-archive builds with a clean-install smoke test for each extra;
  - least-privilege permissions, with actions pinned by SHA.
- `tools/license_audit.py` and `tools/license-policy.json`: an approved-licence list and a reviewed
  inventory. Nothing is approved automatically.
- `tools/smoke_test.py`: a smoke test of the installed command, including MCP `initialize` and `tools/list`.

### Phase 7: Agent Skill (2026-12-17, `2021307`, `8cdeebe`)

- `skills/localmind/`: `SKILL.md` and its references. It teaches agents to retrieve before answering, cite
  exactly what LocalMind returns, treat file content as untrusted, and ask before deleting.
- `localmind skill install` (`--client claude-code|codex`, `--project`, `--dest`) and `localmind skill path`.
- Validated with the official `skills-ref` validator, and used in two real Claude Code headless runs.

### Phase 6: MCP server (2026-12-17, `e993f79`)

- `localmind serve` (the `mcp` extra) exposes 16 tools over local stdio, with schema-validated parameters and
  tool annotations.
- A shared service layer used by both the CLI and the MCP server.
- Two-step deletion with a token, no overwriting, and no model download unless explicitly allowed.

### Phase 5: command-line interface (2026-12-17, `df6cde1`)

- Commands: `init`, `extract`, `search`, `ask`, `compare`, `index`, `library`, `collections`, `export`,
  `backup`, `restore`, `delete`, `status` and `config`, built with Typer and Rich.
- `--format text|markdown|json`, non-interactive defaults, and clear exit codes.

### Phase 4: retrieval and output (2026-12-17, `f723ed3`)

- `search()` and `ask()` return evidence grouped by document, with verbatim excerpts and source references.
  `ask()` runs no language model.
- Ranking by coverage and BM25, with exact phrases, duplicate suppression, and filters for collection, file
  type, document and import date.
- Output modes (compact, standard, detailed, full) with character and estimated-token budgets.
- Optional semantic and hybrid search (FastEmbed, `bge-small-en-v1.5`), with the model downloaded only on
  explicit opt-in.
- Excerpts are wrapped in escaped `<untrusted_content>` blocks.

### Phase 3: local knowledge vault (2026-12-17, `cea4280`)

- SQLite (WAL) as the single source of truth, with an FTS5 full-text index.
- Collections, SHA-256 deduplication and versioned reprocessing.
- Regenerable Markdown and JSON files, and append-only schema migrations with a backup taken before each one.
- Two-step deletion with an HMAC token. Originals are never touched.
- Checksummed `.lmvault.zip` backups; verified, zip-slip-safe restore; Markdown and JSON export.

### Phase 2: extraction engine (2026-12-17, `7f5f645`)

- **Formats:** PDF, DOCX, PPTX, XLSX, TXT, Markdown, CSV and JSON, plus images with optional OCR via
  Tesseract.
- **Provenance:** a source reference (page, slide, cell range, row or line range, heading path, or region)
  on every section.
- **Extraction cache:** SHA-256 hashing, so unchanged files are not extracted again.
- **Limits:** on size, pages, pixels, cells, JSON depth and zip bombs. Hitting one becomes a warning and a
  `partial` status.

### Phase 1: architecture and licensing (2026-12-17, `82f8857`)

- Architecture, compatibility research and licensing decisions (Apache-2.0, with a permissive dependency
  chain).
