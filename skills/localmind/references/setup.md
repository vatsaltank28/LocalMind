# Setup and platforms

The instructions in `SKILL.md` work in any agent that can run local shell commands or call the
LocalMind MCP tools. Installing the skill and the `localmind` command depends on the platform.

## Install LocalMind (all platforms)

LocalMind isn't on PyPI yet, and the PyPI project called `localmind` is unrelated: don't install that one. This
package is called `localmind-vault`. Install it from the project repository:

```bash
git clone https://github.com/vatsaltank28/LocalMind localmind && cd localmind
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install .                   # add ".[ocr]", ".[semantic]" or ".[mcp]" for optional features
localmind init
```

The agent must be able to find `localmind` on its PATH. Otherwise, use the full path to the command
inside the virtual environment.

## Install this skill

`localmind skill install` copies this skill folder to a client's skills directory. It never
overwrites an existing copy unless you pass `--force`; the old copy is moved aside, not deleted.

| Client | Command | Destination (from the client's documentation) |
|---|---|---|
| Claude Code (personal) | `localmind skill install --client claude-code` | `~/.claude/skills/localmind/` |
| Claude Code (this project) | `localmind skill install --client claude-code --project` | `.claude/skills/localmind/` |
| OpenAI Codex (personal) | `localmind skill install --client codex` | `~/.agents/skills/localmind/` |
| OpenAI Codex (this repository) | `localmind skill install --client codex --project` | `.agents/skills/localmind/` |
| Any other folder | `localmind skill install --dest <folder>` | `<folder>/localmind/` |

`localmind skill path` prints where the bundled copy lives.

**Tested so far:** see the project's `docs/compatibility.md`. Clients not listed there as tested may
still work, but haven't been verified.

## Platforms without local access

Web chat apps that can't run local commands or reach a local MCP server can't use this skill directly.
The user can run `localmind ask "<question>" --format markdown` themselves and paste the output. The
answering rules in `SKILL.md` still apply to pasted evidence.

## Troubleshooting

| Problem | Fix |
|---|---|
| `command not found` | Activate the venv, or call `<venv>/Scripts/localmind` (Windows) or `<venv>/bin/localmind` |
| `No LocalMind vault at …` | `localmind init`, or pass `--home <folder>` / set `LOCALMIND_HOME` |
| Images give no text | Install OCR: `pip install ".[ocr]"` plus the Tesseract program, then `localmind extract <file> --reprocess` |
| Semantic search unavailable | `pip install ".[semantic]"`, then `localmind index --download` once (about 67 MB) |
| Garbled symbols on an old Windows console | Output is UTF-8; use Windows Terminal, or read `-f json` output |
