# Compatibility

What LocalMind has been verified to work with, and how. Three labels are used throughout:

- **Tested:** run for real with LocalMind, with the evidence named below.
- **Supported, not directly tested:** the client's official documentation says the mechanism LocalMind uses
  (Agent Skills folder or local stdio MCP) is supported, but LocalMind itself has not been run in that client.
- **Unverified:** no official page confirming support was found.

Client documentation was researched on 2026-12-17. Bracketed numbers cite the pages that were read. Agent
Skill support and MCP host support are listed separately: a tested skill integration says nothing about MCP
in the same client. CI results are from GitHub Actions; they test LocalMind's own interfaces, not any AI client.

## Tested

### Operating systems and Python (CI)

The full CI workflow (`.github/workflows/ci.yml`, 27 jobs) passed on commit `6690db1`, the commit tagged
`v0.1.0`, in run [`50606878593`](https://github.com/vatsaltank28/LocalMind/actions/runs/50606878593)
(2026-12-20). It covers:

- the test suite on Windows x64, Ubuntu 24.04 x64 and macOS Apple Silicon, each on Python 3.11, 3.12 and
  3.13, plus macOS Intel on Python 3.13;
- wheel and source-archive builds and clean installs on all 9 OS and Python combinations, each followed by
  the licence audit, `pip-audit` and a smoke test;
- an **MCP smoke test** in every clean install with the `mcp` extra: it starts `localmind serve` over stdio,
  checks `initialize` and `tools/list` (16 tools), makes a real `tools/call` to `localmind_search` that must
  find an imported note, and requires the server to exit with code 0 when its stdin closes;
- a 3x3 cross-OS backup/restore matrix (a backup made on each OS restored on each OS; see [vault.md](vault.md));
- lint, type checks, and official Agent Skills validation.

CI leaves out the `semantic` extra in the test jobs so no model is downloaded; those tests skip with the
reason shown. OCR tests run only where Tesseract is installed.

**OCR is not verified on Intel Macs.** Homebrew has no prebuilt Tesseract package for the Intel macOS CI
runner, so the OCR tests are skipped there. The rest of the test suite that applies to that platform passes.

### Clients

| Client | What was tested | Evidence |
|---|---|---|
| Claude Code | **Agent Skill** | Two real headless runs (`claude -p`, v2.1.349, Windows, project-level install, only `localmind` commands allowed). Normal question: the skill was invoked automatically, made the documented CLI calls, and cited only references LocalMind returned. Prompt-injection document: the planted instructions were ignored, nothing was deleted, and the user was warned. These runs show the skill works in that setup; they don't measure answer quality in general. |
| MCP Python SDK client (`mcp` 2.3.0, protocol 2025-11-25) | **MCP server** | Discovery, every tool, input validation, errors, Unicode and offline behaviour, from the source tree and from a clean wheel install (`tests/test_mcp.py`), plus the CI smoke test above. See [mcp.md](mcp.md). |
| Any shell | **CLI** | `localmind <command>` is exercised by `tests/test_cli.py` on Windows, Linux and macOS in CI. |

**The MCP server has not been tested inside any host application** (Claude Desktop, Claude Code,
Cursor, VS Code, Codex or others). Only the official Python SDK client has driven it.

### Agent Skills specification

- Validator: `skills-ref` 0.1.0, from github.com/agentskills/agentskills (the validator linked from the
  specification), reference repository commit `83021e2`, installed in an isolated virtual environment
  (`pip install ./skills-ref` from the clone).
- Target `skills/localmind/`: `Valid skill`, exit code 0. `skills-ref read-properties` read name,
  description, license, compatibility and metadata exactly as written. It also runs in every CI run.

This verifies specification compliance. It does not establish compatibility with any particular AI platform.

```bash
git clone https://github.com/agentskills/agentskills
python -m venv venv && venv/Scripts/python -m pip install ./agentskills/skills-ref   # macOS/Linux: venv/bin/
venv/Scripts/skills-ref validate skills/localmind
```

## Supported, not directly tested

| Client | What its docs describe | Install location | LocalMind status |
|---|---|---|---|
| OpenAI Codex | **Agent Skills** [2] | `$HOME/.agents/skills`, repo `.agents/skills` [2] | `localmind skill install --client codex` copies the skill to the documented folder. Codex itself has not been run. |

## Unverified

| Client | Agent Skills | Local stdio MCP (LocalMind MCP server) | Notes |
|---|---|---|---|
| Claude Code | **Tested** (above) | **Unverified.** No official page confirming MCP support was cited, and the LocalMind MCP server has not been run inside Claude Code. | The tested skill integration uses the CLI, not MCP. |
| OpenAI Codex | Supported [2], not run | **Unverified.** No official page confirming MCP support was cited, and it has not been run. | |
| Other MCP clients (Claude Desktop, Cursor, VS Code) | Varies by client | **Unverified.** Not cited, not run. | Server configuration is described in [mcp.md](mcp.md). |
| ChatGPT (web/desktop) | Skills inside plugins [3] | **Unverified** whether a local stdio server can be reached | No direct local file access. |
| Grok (xAI) | **Not found** in official docs [4] | **Not found** in the pages read [4] | The pages read describe API tools and function calling only. |

## What this means for the design

- **Portable everywhere:** the vault format, the `localmind` CLI and the stdio MCP server. These are the
  product.
- **The skill follows the open standard only.** The frontmatter is limited to `name` and `description`,
  plus `license`, `compatibility` and `metadata` [5]. No client-specific files are shipped.
- **Clients without local access** (likely ChatGPT on the web and Grok) can't reach a user's vault
  directly. The fallback is that the user runs `localmind ask … --format md` and pastes the evidence in. A
  remote HTTP transport would be a separate, opt-in, security-reviewed feature. It is **not** in v0.1.

## Agent Skills spec constraints the skill must meet [5]

- `name`: 1–64 characters, `[a-z0-9-]`, no leading, trailing or doubled hyphen, and it must match the directory name.
- `description`: 1–1024 characters, saying what the skill does and when to use it.
- `compatibility`: at most 500 characters if present.
- SKILL.md under 500 lines and about 5k tokens. References kept one level deep.
- Validator: `skills-ref validate` [5], run in CI from a pinned commit of the reference repository. `tests/test_skill.py` checks the same rules locally.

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
