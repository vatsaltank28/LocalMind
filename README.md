# LocalMind

**Your files. Your memory. Any AI.**

> **Status: pre-alpha, under active development.** The extraction engine, the local knowledge
> vault, retrieval with output modes, the `localmind` command line and a local stdio MCP server
> (Phases 2–6) are done. There is no Agent Skill yet, and LocalMind is not on PyPI yet. See
> [docs/architecture.md](docs/architecture.md) for the plan.

## Quick start (about two minutes)

```bash
git clone <repository> localmind && cd localmind
python -m venv .venv && .venv\Scripts\activate     # macOS/Linux: source .venv/bin/activate
pip install .
localmind init
localmind extract "D:\Notes\networking.pdf"         # or a folder: localmind extract ./college -r
localmind ask "What did I save about TCP?"
```

Other everyday commands are `localmind search`, `library`, `collections`, `compare`, `backup`,
`restore`, `export`, `delete` and `status`. Add `--format json` for scripts and AI agents. See
[docs/cli.md](docs/cli.md).

**For AI agents:** `pip install ".[mcp]"`, then `localmind serve --allow-dir <your notes folder>`
starts a local MCP server with 16 tools (search, ask, compare, extract, library, backup, safe
deletion and more). It is tested with the official MCP Python SDK client, not yet inside specific host
apps. See [docs/mcp.md](docs/mcp.md).

LocalMind extracts text, tables and metadata from your files on your own machine, keeping a
source reference (page, slide, cell or line) on every piece it extracts.

## Python API

```python
from localmind import extract_file
from localmind.engine import ExtractionCache

result = extract_file("notes.pdf", cache=ExtractionCache("./.lm-cache"))
print(result.status, result.warnings)
for section in result.sections[:5]:
    print(section.ref.label(), "→", section.text[:80])
print(result.to_markdown())
```

Supported formats: PDF, DOCX, PPTX, XLSX, TXT, Markdown, CSV, JSON, and PNG/JPEG/WEBP/TIFF/BMP images.
Images and scanned PDF pages need the optional OCR extra (`pip install "localmind[ocr]"`) plus the
[Tesseract](https://github.com/tesseract-ocr/tesseract) program. Details are in
[docs/supported-formats.md](docs/supported-formats.md).

## The vault

```python
from localmind.vault import Vault, backup, restore

with Vault() as vault:                      # ~/LocalMind, or $LOCALMIND_HOME
    vault.create_collection("college")
    vault.import_file("notes.pdf", "college")   # extracted once, stored permanently
    for hit in vault.search("congestion window", collection="college"):
        print(hit.filename, hit.ref_label, hit.snippet)
    backup(vault)                           # portable .lmvault.zip
```

See [docs/vault.md](docs/vault.md).

## Asking what you already know

```python
from localmind.retrieval import ask, render_markdown

with Vault() as vault:
    result = ask(vault, "What did I save about TCP congestion control?")   # compact evidence, ~900 tokens max
    print(render_markdown(result))   # verbatim excerpts with page/slide/cell references
```

There are four output modes (`compact`, `standard`, `detailed`, `full`), with token budgets, duplicate
suppression and grouping by document. Semantic and hybrid search are optional and run on a local
embedding model. See [docs/retrieval.md](docs/retrieval.md).

## License

Apache-2.0. See [LICENSE](LICENSE), [NOTICE](NOTICE) and [docs/licensing.md](docs/licensing.md).
