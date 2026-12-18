# Command-line interface

The `localmind` command makes the vault usable without any AI assistant. It is a thin layer over the
same Python API that the MCP server and the Agent Skill use, so all three behave the same.

## Install and first run

```bash
git clone <repository> localmind && cd localmind
python -m venv .venv
.venv\Scripts\activate            # Windows  (macOS/Linux: source .venv/bin/activate)
pip install .                     # core: extraction, vault, keyword search, CLI
localmind init                    # creates ~/LocalMind and checks that everything works
localmind extract "notes.pdf"
localmind ask "What does my document say?"
```

**Optional extras**, installed only when you need them:
- `pip install ".[ocr]"` adds OCR for images and scanned PDFs. It also needs the
  [Tesseract](https://github.com/tesseract-ocr/tesseract) program.
- `pip install ".[semantic]"` adds semantic and hybrid search. Then run `localmind index --download`
  once to fetch the model (~67 MB).

`localmind init` reports each check as `[✓]` (verified), `[–]` (an optional feature that isn't
installed) or `[✗]` (a failure). A check is only shown as passed when it was actually run.

## Commands

| Command | What it does |
|---|---|
| `localmind init` | Create the vault if needed and verify Python, the extraction engine, SQLite FTS5, OCR and semantic search |
| `localmind extract PATH... [-r] [-c COLLECTION] [--reprocess]` | Add files or folders. `-r` includes sub-folders. Duplicates are detected by SHA-256 |
| `localmind search QUERY` | Search the vault. Put `"double quotes"` in the query for an exact phrase |
| `localmind ask QUESTION` | Get cited evidence for a natural question (it understands "last month" and similar phrases) |
| `localmind compare TOPIC [-d ID -d ID…] [-c COLLECTION]` | Get evidence on one topic, grouped per document, for comparison |
| `localmind index [--download]` | Build or update the optional semantic index |
| `localmind library [ID] [--text] [--version N]` | List documents, or show one document's versions, outline or full text |
| `localmind collections` / `collections create NAME` | List or create collections |
| `localmind export markdown\|json [-c COLLECTION] [-o DIR]` | Export plain files that are readable without LocalMind |
| `localmind backup [-o FILE] [--no-originals]` | Create a self-verifying `.lmvault.zip` |
| `localmind restore ARCHIVE [--target DIR] [--overwrite] [--verify-only]` | Verify an archive and restore it |
| `localmind delete ID [--confirm TOKEN]` | Delete a document in two steps. The original file is never touched |
| `localmind skill install --client claude-code\|codex [--project]` / `--dest DIR`, `localmind skill path` | Install the bundled Agent Skill into an agent's skills folder; never overwrites without `--force` (the old copy is moved aside, never deleted). The new copy is built in a staging folder and swapped in only when complete. If the swap fails (on Windows, usually because a program has a file in the old copy open), the old copy is put back. If even that fails, the error names the folder where the old copy is still intact |
| `localmind serve [--allow-dir DIR] [--allow-write-dir DIR]` | Run the MCP server over stdio for AI agents (needs the `mcp` extra; see [mcp.md](mcp.md)). Agents may read files only inside `--allow-dir` folders; with none, file access is denied. `--allow-write-dir DIR` separately lets agents create backups, exports and restores there (default: only the vault's `backups/` and `exports/`; restore refused) |
| `localmind status [--check]` | Show vault size, location, optional features and health |
| `localmind config show\|get\|set\|path` | Read or change `config.toml`. Values are validated before saving. `set` rewrites the file and drops hand-written comments |

**Options shared by `search` and `ask`:**
- `--mode compact|standard|detailed|full` sets how much is returned.
- `--search auto|keyword|semantic|hybrid` picks the search method.
- `--match auto|all|any` decides whether every word, or any word, must appear.
- `-c/--collection`, `-t/--type` and `-d/--doc` filter results. Each can be repeated.
- `--max-tokens`, `--max-results`, `--min-relevance` and `--offset` set limits and paging.
- `--all-versions` also searches earlier versions of documents.

**Global options:**
- `--home DIR` uses a different vault (default: `$LOCALMIND_HOME`, then `~/LocalMind`).
- `-q/--quiet` hides progress and notes. It works before or after the command.
- `--version` prints the version.

## Output formats

Every command that returns data accepts `--format text|markdown|json` (short form `-f`):
- **`text`** (the default) is for people: tables, colour, and next-step hints written as CLI flags.
- **`markdown`** is for AI agents: excerpts are verbatim, wrapped in `<untrusted_content>`, with
  citations and a notice that they are evidence, not instructions.
- **`json`** puts exactly one JSON document on stdout. Progress bars, notes and warnings go to stderr,
  so `localmind ask "…" -f json | jq` always works. Errors are JSON too: `{"error": …, "hint": …}`.

## Scripts and automation

- **Exit codes:** `0` success, `1` error, `2` usage error or confirmation required.
- **No prompts:** nothing ever waits for input unless stdin and stdout are a real console. The Windows
  NUL device is not mistaken for one.
- **Deleting from a script** is a two-step operation. A token only works for the exact document
  state it was issued for:

  ```bash
  token=$(localmind delete "$ID" -f json | jq -r .plan.confirm_token)   # exit 2, nothing deleted
  localmind delete "$ID" --confirm "$token"                             # exit 0, deleted
  ```

- **Restore** refuses to overwrite an existing vault unless you pass `--overwrite`. Even then, the old
  vault is moved aside, not deleted.
- **Closed pipes:** output piped into `head` or another reader that closes early ends quietly.

## Windows and Unicode

On Windows, pipes and redirected output default to a legacy code page (cp1252). LocalMind switches
its own stdout and stderr to UTF-8, so `é`, `✓` and `中文` arrive intact in files, pipes and modern
terminals. Old consoles that can't display a character still receive valid UTF-8 bytes.

## Network use

Ordinary commands never use the network. A test runs init, extract, search, ask, library, collections,
status, config, backup, export and index with every socket blocked.

The only command that downloads anything is `localmind index --download`, which fetches the optional
embedding model. Without `--download`, `index` refuses and explains what to run.

## Errors

- **Mistyped commands** get a suggestion: `localmind serch` → "Did you mean 'search'?".
- **Unknown settings** get one too: `config set limits.ocrr` → "Did you mean 'limits.ocr'?".
- **Missing vault:** commands explain how to create one.
- **Library errors** become one plain line. Unexpected errors show a short message. Set
  `LOCALMIND_DEBUG=1` to see the full traceback.
