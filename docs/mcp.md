# MCP server

LocalMind includes a **local stdio** MCP server, so AI agents can search the user's vault, read cited
evidence and add files. It is a thin adapter over the same service layer the CLI uses. There is no
remote or HTTP transport, and the server never needs the network.

> **Behaviour change (Phase 8.3): file access is denied by default.** Without `--allow-dir` the server
> cannot extract or restore files from any folder; before Phase 8.3 it could read any file your account
> could read. **Existing setups must add `--allow-dir`** for each folder agents may read, in the `args` of
> the client's MCP configuration. Search, ask, compare, status, collections, documents, backup and export
> keep working without it. Writing is a separate permission: backup and export go to the vault's own
> `backups/` and `exports/` folders unless you add `--allow-write-dir`, which restore always needs.
> `--allow-dir` never grants writing. See [security.md](security.md).

## Install and run

```bash
# The MCP SDK brings a web stack, so it is an optional extra.
pip install "localmind-vault[mcp] @ git+https://github.com/vatsaltank28/LocalMind"
localmind init
localmind serve --allow-dir "D:\Notes" --allow-dir "D:\College"   # agents may read only these folders
localmind serve --allow-dir "D:\Notes" --allow-write-dir "D:\LocalMind-out"   # plus custom backup/export/restore
localmind serve                     # no folders: agents can use the vault but not add or restore files
```

The server uses the same vault as the CLI: `--home DIR` (`localmind --home DIR serve`), then
`$LOCALMIND_HOME`, then `~/LocalMind`. It also runs as `python -m localmind.mcp_server`.

## Connecting a client

MCP hosts launch the server themselves. Most take a command, its arguments and environment variables,
usually in a JSON shape like this:

```json
{
  "mcpServers": {
    "localmind": {
      "command": "C:\\path\\to\\.venv\\Scripts\\localmind.exe",
      "args": ["serve", "--allow-dir", "D:\\Notes"],
      "env": { "LOCALMIND_HOME": "D:\\LocalMind" }
    }
  }
}
```

Use the full path to `localmind` inside the virtual environment, because hosts don't activate venvs.

**What has been verified:** the server was tested only with the **official MCP Python SDK client
(`mcp` 2.3.0)** over stdio. That client negotiated protocol version 2025-11-25, against both the
source tree and a clean wheel install.

**Not yet tested:** it has not been run inside Claude Desktop, Claude Code, Cursor, VS Code, Codex or
any other host application. Check each host's own documentation for where its configuration lives.
See [compatibility.md](compatibility.md).

## Tools

| Tool | Kind | Purpose |
|---|---|---|
| `localmind_init` | write | Create the vault if needed; run environment checks |
| `localmind_status` | read | Counts, location, schema, OCR and semantic availability, allowed folders, optional integrity check |
| `localmind_extract` | write | Import files or folders (`recursive`, `collection`, `reprocess`). Duplicates, versions and partial-extraction warnings are reported per file |
| `localmind_search` | read | Keyword and phrase search; returns an evidence package |
| `localmind_ask` | read | Evidence package for a natural question, with time hints ("last month") |
| `localmind_compare` | read | Evidence on one topic from several documents, grouped per document |
| `localmind_build_semantic_index` | write | Optional local embeddings. Downloads only if `allow_download=true` |
| `localmind_list_documents` | read | Documents with id, filename, collection, type, version, status |
| `localmind_get_document` | read | Metadata, versions and extracted text, paged with `text_offset` / `next_offset` so nothing is cut |
| `localmind_list_collections` | read | Collections with document counts |
| `localmind_create_collection` | write | New collection; the name pattern is enforced by the input schema |
| `localmind_backup` | write | Self-verifying `.lmvault.zip`. Never overwrites an existing file |
| `localmind_restore_backup` | write | Verify and restore into a **new** folder only |
| `localmind_export` | write | Markdown or JSON export into a new or empty folder |
| `localmind_plan_delete` | read | Step 1 of deletion: deletes nothing; returns the plan and a `confirm_token` |
| `localmind_delete_document` | destructive | Step 2: deletes, but only with a valid token for the current document state |

**Annotations:** every tool declares MCP tool annotations. `read_only_hint` is set on read tools,
`destructive_hint` on deletion, and `open_world_hint=false` on all tools, because nothing reaches
outside the machine.

**Inputs and outputs:**
- **Input schemas:** every parameter has a description. Enums, ranges and patterns are validated before
  any code runs. Invalid input returns an MCP tool error (`isError: true`) naming the field.
- **Evidence:** `search`, `ask` and `compare` return Markdown by default, the same citation-first output
  as `localmind ask -f markdown`. Pass `format: "json"` to get the full structured result.

## Safety boundaries

- **Untrusted content.**
  - Excerpts and document text are returned inside `<untrusted_content …>` blocks. Any attempt in a file
    to close the block is escaped.
  - Every evidence response carries a notice: the text is evidence, not instructions.
  - The server's `instructions` tell the agent that excerpts, filenames and titles are untrusted data.
  - *Limitation:* filenames and headings appear in result headers outside the blocks. They are still
    user-file data and are covered only by the notice.
- **Deletion takes two steps.** `localmind_plan_delete` returns a plan and a token. The tool
  descriptions tell the agent to show the plan to the user and get explicit approval before calling
  `localmind_delete_document`.
  - Tokens are bound to the document's current state, so they can't be guessed or reused.
  - The original source file is never touched.
  - *Honest limit:* the server can't prove that a human approved. An agent that ignores its
    instructions could call both tools in a row. The defences are that confirmation is required, the
    destructive annotation (many hosts ask the user before running such tools), and that only the vault
    copy is ever removed.
- **No overwrites.** No tool replaces a vault, a backup file or a non-empty folder. Replacing the live
  vault is possible only with the CLI: `localmind restore --overwrite`.
- **Readable folders: deny by default.** An agent can ask the server to extract or restore only files
  inside an `--allow-dir` folder (restore also accepts the vault's own `backups/` folder). With no
  `--allow-dir`, every such request is refused with a message explaining how to add one: an empty list
  never means "anywhere". This stops a prompt-injected agent from pulling in keys or credentials. Paths
  are fully resolved and compared by path components, so `..`, sibling folders with the same prefix,
  and symlinks or junctions pointing outside are refused. `localmind_status` lists the allowed folders.
  A refusal names the path exactly as the agent gave it, so it never reveals where a symlink points.
- **Writable folders: a separate permission.** Backup and export create new files only in the vault's own
  `backups/` and `exports/` folders, or in an `--allow-write-dir` folder. Restore needs an
  `--allow-write-dir` folder. Destinations inside the live vault are refused, and `--allow-dir` never
  grants writing. `localmind_status` lists them as `writing_allowed_in`. If the vault's `backups/` or
  `exports/` is a link pointing outside the vault, LocalMind refuses to write through it: only
  `--allow-write-dir` can authorise a folder outside the vault.
- **Offline.** Startup loads no embedding model and needs no OCR. A test runs the server with every
  non-loopback connection and DNS lookup blocked, records any attempt, and confirms that none happen.
  A control test confirms the block does catch a real download.

## Errors

Library errors arrive as one plain message with `isError: true`, for example:
- "No LocalMind vault at … Call localmind_init first."
- "collection 'x' does not exist"
- "confirmation token does not match"

Unknown tools and invalid arguments are reported the same way. No traceback is ever sent to the client.
