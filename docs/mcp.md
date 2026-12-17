# MCP server

LocalMind includes a **local stdio** MCP server, so AI agents can search the user's vault, read cited
evidence and add files. It is a thin adapter over the same service layer the CLI uses. There is no
remote or HTTP transport, and the server never needs the network.

> **Recommended:** always start the server with `--allow-dir`. Without it, an agent can ask the
> server to read any file your operating-system account can read.

## Install and run

```bash
pip install "localmind[mcp]"        # the MCP SDK brings a web stack, so it is an optional extra
localmind init
localmind serve                     # speaks MCP on stdin/stdout; logs go to stderr
localmind serve --allow-dir "D:\Notes" --allow-dir "D:\College"   # recommended: limit what agents can read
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
- **Limiting readable folders.** By default an agent can ask the server to extract any file the user
  can read. That's convenient, but a prompt-injected agent could pull in sensitive files such as keys
  or credentials. Start the server with `--allow-dir` to limit extraction to chosen folders. Paths are
  fully resolved, so symlinks pointing outside are refused.
- **Offline.** Startup loads no embedding model and needs no OCR. A test runs the server with every
  non-loopback connection and DNS lookup blocked, records any attempt, and confirms that none happen.
  A control test confirms the block does catch a real download.

## Errors

Library errors arrive as one plain message with `isError: true`, for example:
- "No LocalMind vault at … Call localmind_init first."
- "collection 'x' does not exist"
- "confirmation token does not match"

Unknown tools and invalid arguments are reported the same way. No traceback is ever sent to the client.
