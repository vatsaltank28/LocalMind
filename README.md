# LocalMind

**Your files. Your memory. Any AI.**

> **Status: pre-alpha, under active development.** Phase 2 (the extraction engine) is done.
> There is no vault, CLI, MCP server or Agent Skill yet. See [docs/architecture.md](docs/architecture.md)
> for the plan.

LocalMind extracts text, tables and metadata from your files on your own machine, keeping a
source reference (page, slide, cell or line) on every piece it extracts.

## What works today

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

## License

Apache-2.0. See [LICENSE](LICENSE), [NOTICE](NOTICE) and [docs/licensing.md](docs/licensing.md).
