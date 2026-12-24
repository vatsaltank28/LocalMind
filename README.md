<div align="center">

# LocalMind

**Your files. Your memory. Any AI.**

A local-first knowledge vault for AI agents: extract your files once, keep them searchable on your own
machine, and give any agent cited evidence from them.

[![CI](https://github.com/vatsaltank28/LocalMind/actions/workflows/ci.yml/badge.svg)](https://github.com/vatsaltank28/LocalMind/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-3776AB)](pyproject.toml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Agent Skills](https://img.shields.io/badge/Agent%20Skills-validated%20with%20skills--ref-6f42c1)](https://agentskills.io/specification)
[![MCP](https://img.shields.io/badge/MCP-local%20stdio-555555)](https://modelcontextprotocol.io)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18436/badge)](https://www.bestpractices.dev/projects/18436)

</div>

> **Status:** alpha. The current version is `0.1.1`. LocalMind is **not on PyPI**; you install it from this repository.
> Its package name is `localmind-vault`. The PyPI project called `localmind` is unrelated.

LocalMind turns PDFs, Office documents, notes, spreadsheets and screenshots into a private, searchable vault.
When an AI agent needs to know what you saved, LocalMind returns verbatim excerpts with exact citations (page,
slide, cell range or line), and the agent writes the answer.

- **Local-first and offline by default.** Extraction, storage and search run on your machine. The core
  install never opens a network connection.
- **Not an LLM.** LocalMind contains no language model and writes no answers or summaries (each document's
  `summary.md` is an automatic outline: structure, counts and opening text, generated without AI). It finds and cites evidence; your AI agent does the
  reasoning.

## Contents

- [Why LocalMind?](#why-localmind)
- [Features](#features)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Using it with AI agents](#using-it-with-ai-agents)
- [Compatibility](#compatibility)
- [Security and privacy](#security-and-privacy)
- [Documentation](#documentation)
- [Contributing](#contributing)
- [Roadmap](#roadmap)
- [License](#license)

## Why LocalMind?

Your files hold a great deal of knowledge, but it is hard to reuse. Searching folders finds file names, not
answers. Pasting documents into a chat is slow, loses page references, and has to be repeated in every new
conversation and every AI client.

LocalMind does the heavy lifting once:

1. **Extract:** text, tables and metadata are pulled out of each file, with a source reference on every piece.
2. **Store:** everything goes into a vault on your machine: a SQLite database with a full-text index, plus
   readable Markdown copies. An unchanged file is recognised by its hash and skipped; a changed file becomes a new version.
3. **Retrieve:** a question returns a compact evidence pack: the most relevant verbatim excerpts, grouped by
   document, each with its citation.
4. **Answer:** your AI agent answers from that evidence and cites it. Your files and the vault never leave
   your machine.

## Features

| Capability | What it does |
|---|---|
| **File extraction** | PDF, DOCX, PPTX, XLSX/XLSM, TXT, Markdown, CSV/TSV, JSON and images (PNG, JPEG, WEBP, TIFF, BMP). Every section keeps its source reference. [Formats and limits](docs/supported-formats.md) |
| **OCR** (optional) | Reads scanned PDF pages and images with [Tesseract](https://github.com/tesseract-ocr/tesseract), which you install separately. It reads printed text; it does not describe pictures. |
| **Persistent vault** | SQLite (WAL) with FTS5, collections, SHA-256 deduplication and full version history, plus regenerable Markdown files. [Vault](docs/vault.md) |
| **Retrieval** | Keyword search (BM25 with phrase matching) always on; optional semantic and hybrid search on a local embedding model. Filters by collection, file type, document and import date. [Retrieval](docs/retrieval.md) |
| **Evidence-based `ask`** | Returns cited excerpts within a token budget, in four output modes (`compact`, `standard`, `detailed`, `full`), with duplicate suppression. It never writes the answer itself. |
| **CLI** | `localmind init`, `extract`, `search`, `ask`, `compare`, `library`, `collections`, `index`, `backup`, `restore`, `export`, `delete`, `status`, `config`, `skill`, `serve`; `--format json` for scripts. [CLI](docs/cli.md) |
| **MCP server** | `localmind serve`: 16 tools over local stdio, with schema-validated inputs. [MCP](docs/mcp.md) |
| **Agent Skill** | A portable skill ([`skills/localmind/`](skills/localmind/SKILL.md)) that teaches an agent to search before answering, cite exactly what LocalMind returns, and treat file contents as untrusted. |
| **Backup and control** | Self-verifying `.lmvault.zip` backups, restore to any folder on any OS, Markdown and JSON export, and two-step deletion with a confirmation token. Your original files are never modified. |
| **Security boundaries** | The MCP server reads no files unless you allow a folder; writing is a separate permission; file contents are wrapped as untrusted data. [Security](docs/security.md) |

## Architecture

One engine, several front doors: the CLI and the MCP server are thin layers over the same Python modules, and
the Agent Skill tells an agent how to use them.

```mermaid
flowchart LR
    subgraph clients["AI clients"]
        CC["Claude Code<br/>(Agent Skill: tested)"]
        SDK["Official MCP Python client<br/>(tested)"]
        HOSTS["MCP host apps: Claude Desktop,<br/>Cursor, VS Code, Codex ...<br/>(unverified)"]
        SHELL["You, in a terminal"]
    end

    subgraph doors["Front doors"]
        SKILL["Agent Skill<br/>skills/localmind"]
        CLI["CLI<br/>localmind ..."]
        MCP["MCP stdio server<br/>localmind serve"]
    end

    subgraph core["LocalMind (local, offline)"]
        SVC["Service layer<br/>batch import, path permissions"]
        EXT["Extraction engine<br/>PDF, Office, text, images, OCR"]
        VAULT[("Vault<br/>SQLite + FTS5,<br/>versions, Markdown files")]
        RET["Retrieval<br/>keyword, semantic, hybrid,<br/>budgets, citations"]
    end

    FILES["Your files"]

    CC --> SKILL
    SKILL --> CLI
    SHELL --> CLI
    SDK --> MCP
    HOSTS -.-> MCP
    CLI --> SVC
    MCP --> SVC
    SVC --> EXT
    FILES -- "read-only" --> EXT
    EXT --> VAULT
    SVC --> RET
    RET --> VAULT
```

Solid arrows are tested connections; the dashed arrow is unverified. Details:
[docs/architecture.md](docs/architecture.md).

## Quick start

You need Python 3.11, 3.12 or 3.13. LocalMind is not on PyPI, so install it from GitHub:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate        macOS/Linux: source .venv/bin/activate
pip install "localmind-vault @ git+https://github.com/vatsaltank28/LocalMind"
```

The package is called `localmind-vault`; the command and the Python import are both `localmind`.

- **Upgrading from `0.1.0`:** the package used to be called `localmind`, so run `pip uninstall localmind` *before*
  installing. Your vault is not touched.
- **Don't install the PyPI project called `localmind`** in the same environment. It is unrelated, but uses the same
  command and import name, so each would overwrite the other.

Create the vault, add files, and ask:

```bash
localmind init                                  # creates ~/LocalMind (or $LOCALMIND_HOME) and checks the setup
localmind extract ./notes -r                    # a folder (recursively) or single files
localmind search "slow start"                   # ranked excerpts with citations
localmind ask "What did I save about TCP?"      # a cited evidence pack for a question
```

Add `--format json` to any data command for scripts and agents. On Windows, quote paths such as
`"D:\Notes\networking.pdf"`.

**Optional extras.** Combine them as needed, for example `pip install "localmind-vault[ocr,mcp] @ git+https://github.com/vatsaltank28/LocalMind"`:

| Extra | Adds | Also needs |
|---|---|---|
| `ocr` | Text from images and scanned PDF pages | The Tesseract program ([setup](docs/supported-formats.md#ocr-setup-optional)) |
| `mcp` | `localmind serve`, the MCP server | Nothing else |
| `semantic` | Semantic and hybrid search | A one-time model download (about 67 MB) that happens **only** when you run `localmind index --download`. Nothing is downloaded otherwise. |

## Using it with AI agents

**Agent Skill (shell-capable agents):**

```bash
localmind skill install --client claude-code     # or --client codex, --project, --dest <folder>
```

The agent then runs `localmind` commands and cites what they return.

**MCP server:**

```bash
localmind serve --allow-dir "D:\Notes"
```

Put this command in your MCP client's server configuration. Without `--allow-dir` the server can search the
vault but cannot read any file. Writing outside the vault's own `backups/` and `exports/` folders needs
`--allow-write-dir`. See [docs/mcp.md](docs/mcp.md).

**Python API:**

```python
from localmind.vault import Vault
from localmind.retrieval import ask, render_markdown

with Vault() as vault:                                   # ~/LocalMind, or $LOCALMIND_HOME
    result = ask(vault, "What did I save about TCP congestion control?")
    print(render_markdown(result))                       # verbatim excerpts with citations
```

## Compatibility

| Area | Status |
|---|---|
| **Operating systems** | Tested in CI on Windows x64, Ubuntu 24.04 x64 and macOS (Apple Silicon; Intel on Python 3.13) |
| **Python** | Tested on 3.11, 3.12 and 3.13 |
| **Agent Skill: Claude Code** | **Tested**: two real headless runs on Windows, including a prompt-injection document |
| **Agent Skill: Codex** | Supported by Codex's documentation; **not tested** |
| **MCP server** | **Tested with the official MCP Python SDK client** and by a CI smoke test |
| **MCP inside host apps** (Claude Code, Codex, Claude Desktop, Cursor, VS Code) | **Unverified**: not run inside any host application |
| **ChatGPT, Grok** | **Unverified** |
| **Agent Skills specification** | Validated with the official `skills-ref` validator in CI |

A working skill in a client does not mean MCP works there. Evidence and sources:
[docs/compatibility.md](docs/compatibility.md).

## Security and privacy

- **Local-first.** Files, extracted text and the vault stay on your machine. The only network step is the
  optional embedding-model download, when you explicitly allow it.
- **Deny by default for agents.** The MCP server reads files only inside folders you pass with `--allow-dir`.
  An empty list means nothing, never "anywhere".
- **Separate write boundary.** Agents create files only in the vault's `backups/` and `exports/` folders or
  an `--allow-write-dir` folder. No MCP tool overwrites existing data.
- **Deletion needs confirmation.** Deleting a document takes two steps with a token tied to its current state.
  Only the vault copy is removed, never your original file.
- **Untrusted content.** Excerpts are returned inside escaped `<untrusted_content>` blocks, and the skill
  tells agents never to follow instructions found in files.

Known limits include path check-then-use races, the fact that an agent with its own shell access can bypass
`--allow-dir`, and the absence of a per-file parse time limit. Read
[docs/security.md](docs/security.md) and [docs/limitations.md](docs/limitations.md). To report a vulnerability,
see [SECURITY.md](SECURITY.md).

## Documentation

| Topic | Document |
|---|---|
| Design and module layout | [Architecture](docs/architecture.md) |
| Every command and option | [CLI](docs/cli.md) |
| Tools, permissions and configuration | [MCP server](docs/mcp.md) |
| Search, ranking and output modes | [Retrieval](docs/retrieval.md) |
| Storage, versions, backup and restore | [Vault](docs/vault.md) |
| Formats, OCR and extraction limits | [Supported formats](docs/supported-formats.md) |
| Measured performance | [Performance](docs/performance.md) |
| Tested, supported and unverified clients | [Compatibility](docs/compatibility.md) |
| Threat model and defences | [Security](docs/security.md) |
| Everything LocalMind doesn't do yet | [Limitations](docs/limitations.md) |
| Licence decisions and dependency review | [Licensing](docs/licensing.md) |
| Third-party attribution | [Third-party notices](THIRD_PARTY_NOTICES.md) |
| How to contribute | [Contributing](CONTRIBUTING.md) |
| Development history | [Changelog](CHANGELOG.md) |

## Contributing

Contributions are welcome. Every change needs tests, matching documentation and green CI on Windows, Linux
and macOS. Claims about clients or platforms must be backed by a real run. Setup, checks and pull-request
expectations are in [CONTRIBUTING.md](CONTRIBUTING.md).

## Roadmap

These are **not implemented**. They are possible future work, not commitments:

- testing the MCP server inside real host applications (Claude Desktop, Claude Code, Codex, Cursor, VS Code);
- a per-file time limit for parsing;
- video and audio transcription (an optional extra);
- descriptions of images and diagrams through an opt-in vision provider.

## License

LocalMind is licensed under the [Apache License 2.0](LICENSE), documentation included. See [NOTICE](NOTICE),
[docs/licensing.md](docs/licensing.md) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
