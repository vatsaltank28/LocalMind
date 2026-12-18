# Platform compatibility

Research date: 2026-12-17. Every "Yes" cites a page that was read. "Unverified" means no official page confirming it was found. The "Tested" column is filled in only after a real run with LocalMind.

**Phase 8.2 status (CI, run on GitHub):** CI run `50240510573` on commit `1eef170` (2026-12-18) passed all 27
jobs. Tests, wheel and source-archive builds, and clean installs passed on Windows x64, Ubuntu 24.04 x64 and macOS
Apple Silicon, each on Python 3.11, 3.12 and 3.13. In every clean install with the `mcp` extra (all 9 OS/Python
combinations), the smoke test starts `localmind serve` over stdio. It checks `initialize` and `tools/list` (16
tools), makes a real `tools/call` to `localmind_search` that must find an imported note, and requires the server to
exit with code 0 when its stdin closes. Phase 8.2 also added:
- a 3x3 cross-OS backup/restore matrix (see [vault.md](vault.md));
- Tesseract lookup in Homebrew's fixed locations on macOS (see [supported-formats.md](supported-formats.md));
- safe replacement for `localmind skill install --force` (see [cli.md](cli.md)).

These are CI results. They are not tests inside any AI client: the "Tested" column below is unchanged.

**Phase 8.1 status (CI):** `.github/workflows/ci.yml` defines:
- tests on Windows x64, Ubuntu 24.04 x64 and macOS Apple Silicon, each on Python 3.11, 3.12 and 3.13, plus a
  non-blocking Intel macOS job;
- lint, type checks and the licence audit;
- official `skills-ref` validation;
- wheel and source-archive builds, with clean-install smoke tests on each OS.

The workflow passes `actionlint`, and its Windows steps were run locally with Python 3.13. (At Phase 8.1 it had
not yet run on Linux, on macOS, or on Python 3.11 and 3.12. See the Phase 8.2 status above for the GitHub results.)
CI leaves out the `semantic` extra in the test jobs so no model is downloaded; those tests skip with the reason
shown.

**Phase 7 status:** the Agent Skill (`skills/localmind/`) passes the project's spec checks. It was used successfully by Claude Code in two real headless runs:
- **Normal question:** the skill was invoked automatically, made the documented CLI calls, and cited only references LocalMind returned.
- **Prompt-injection document:** the planted instructions were ignored, nothing was deleted, and the user was warned.

These runs show the skill works in that setup; they don't measure answer quality in general. No other client has run it.

**Official Agent Skills reference validation:**
- Validator: `skills-ref` 0.1.0
- Source: github.com/agentskills/agentskills (the validator linked from the specification)
- Reference repository commit: `83021e2`
- Installation: isolated Python virtual environment (`pip install ./skills-ref` from the clone)
- Target: `skills/localmind/`
- Result: `Valid skill: …\skills\localmind`
- Exit code: 0
- Metadata independently inspected with `skills-ref read-properties`: name, description, license, compatibility and metadata were read exactly as written.

The reference validator accepted the skill without corrections. This verifies specification compliance. It does not establish compatibility with any particular AI platform.

To reproduce:

```bash
git clone https://github.com/agentskills/agentskills
python -m venv venv && venv/Scripts/python -m pip install ./agentskills/skills-ref   # macOS/Linux: venv/bin/
venv/Scripts/skills-ref validate skills/localmind
```

**Phase 6 status:** the LocalMind MCP server (`localmind serve`, stdio) has been tested **only with the official MCP Python SDK client** (`mcp` 2.3.0, protocol version 2025-11-25), from the source tree and from a clean wheel install. No host application below has been tested with it yet. See [mcp.md](mcp.md).

## Matrix

| Client | Native Agent Skills | Install location | MCP (local stdio) | Local file access | Command invocation | Tested |
|---|---|---|---|---|---|---|
| Claude Code | Yes [1] | `~/.claude/skills/<name>/`, project `.claude/skills/`, plugins [1] | Yes | Yes | `/localmind` (skill as slash command) [1] | **Skill: yes (Phase 7)**, two headless runs (`claude -p`, v2.1.349, Windows, project-level install, only `localmind` commands allowed). MCP inside Claude Code: not yet |
| OpenAI Codex | Yes [2] | `$HOME/.agents/skills`, repo `.agents/skills` [2] | Yes (Codex config) | Yes | Explicit skill mention, implicit invocation via `agents/openai.yaml` policy [2] | Not yet. `localmind skill install --client codex` copies the skill to the documented folder; Codex itself hasn't been run |
| ChatGPT (web/desktop) | Yes, skills inside plugins [3] | Via plugin packaging [3] | **Unverified** whether local stdio servers can be reached | No direct local access | Unverified | Not yet |
| Grok (xAI) | **Not found** in official docs [4] | n/a | **Not found** in the page read [4] | No (consumer app) | n/a | Not yet |
| Other MCP clients (Cursor, VS Code, Claude Desktop) | Varies by client | Client-specific | Usually yes | Through MCP | Client-specific | Not yet |
| MCP Python SDK client (`mcp` 2.3.0) | n/a | n/a | Yes | Through MCP | Programmatic | **Yes (Phase 6):** discovery, all tools, validation, errors, Unicode, offline |
| Anything with a shell | Manual: load SKILL.md as instructions | any | n/a | Yes | `localmind <command>` CLI | **CLI: yes on Windows (Phase 5)**; skill not yet |

## What this means for the design

- **Portable everywhere:** the vault format, the `localmind` CLI and the stdio MCP server. These are the product.
- **The skill follows the open standard only.** The frontmatter is limited to `name` and `description`, plus `license`, `compatibility` and `metadata` [5]. Client-specific extras (Claude's `disable-model-invocation`, Codex's `agents/openai.yaml`) sit next to it and nothing depends on them.
- **Clients without local access** (likely ChatGPT on the web and Grok) can't reach a user's vault directly. The supported fallback is that the user runs `localmind ask … --format md` and pastes the evidence in. A remote HTTP transport would be a separate, opt-in, security-reviewed feature. It is **not** in v0.1.

## Agent Skills spec constraints the skill must meet [5]

- `name`: 1–64 characters, `[a-z0-9-]`, no leading, trailing or doubled hyphen, and it must match the directory name.
- `description`: 1–1024 characters, saying what the skill does and when to use it.
- `compatibility`: at most 500 characters if present.
- SKILL.md under 500 lines and about 5k tokens. References kept one level deep.
- Validator: `skills-ref validate` [5]. CI will also run a local validator in case `skills-ref` can't be installed.

## MCP facts used in the design [6][7]

- The current spec version is 2026-07-28. stdio and Streamable HTTP are the standard transports.
- Tools can declare `outputSchema` and return `structuredContent`. They should also return the JSON as text.
- Tool annotations: `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`. These are hints only. Clients treat them as untrusted, so LocalMind enforces confirmation on its own side as well.
- The Python SDK (`mcp`, MIT, Python 3.11+) uses `from mcp.server import MCPServer`. Version 2.3.0 was installed for development.

## Sources

1. https://code.claude.com/docs/en/skills
2. https://learn.chatgpt.com/docs/build-skills (redirected from developers.openai.com/codex/skills). Note: https://github.com/openai/skills is marked deprecated in favour of https://github.com/openai/plugins.
3. https://developers.openai.com/plugins/concepts/skills
4. https://docs.grok.com/docs/guides/tools/overview (redirected from docs.x.ai). It describes API tools and function calling. No MCP or Agent Skills support was found on the pages read.
5. https://agentskills.io/specification
6. https://modelcontextprotocol.io/specification/2026-07-28/server/tools, https://modelcontextprotocol.io/specification/2026-07-28/schema.md
7. https://github.com/modelcontextprotocol/python-sdk

## Open research items (to be closed before Phase 7)

- ChatGPT: can a desktop or plugin connector reach a local stdio MCP server, or only remote ones?
- Grok: do any xAI clients (API "remote MCP" tools, Grok desktop) support MCP?
- `skills-ref`: is it installable from PyPI for CI?
