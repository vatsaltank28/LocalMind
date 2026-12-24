# Supported formats

These are the formats LocalMind extracts today. Every row is covered by automated tests in `tests/`.

**Not supported:** video and audio files (no extractor exists), the old binary Office formats (`.doc`,
`.ppt`, `.xls`), and archives such as `.zip`. Inside a folder, unsupported files are skipped and counted in the import report; a file named directly is
refused with an error.

| Format | Extensions | What is extracted | Source reference | Library |
|---|---|---|---|---|
| PDF | `.pdf` | Text per page, headings (by font size), tables, document metadata, image count | page (`p. 3`); OCR blocks get page + region | pypdfium2, pdfplumber |
| Scanned PDF | `.pdf` | OCR text for pages with no text layer (only those pages are rendered) | page + region | Tesseract (optional) |
| Word | `.docx` | Headings (with heading path), paragraphs, tables, text boxes, headers/footers, core properties | heading path + paragraph numbers | python-docx |
| PowerPoint | `.pptx` | Slide titles, text (including grouped shapes), tables, chart series data, speaker notes | slide number | python-pptx |
| Excel | `.xlsx`, `.xlsm` | Every sheet, header row, each row as `Header=value` pairs | `Sheet!A2:D51` | openpyxl |
| Text | `.txt`, `.text`, `.log` | Full text, in blocks of about 2,000 characters | line range | standard library |
| Markdown | `.md`, `.markdown` | Full text, split at headings (headings inside code fences are ignored) | line range + heading path | standard library |
| CSV / TSV | `.csv`, `.tsv` | Header and every row as `column=value` pairs; the delimiter is detected | row range | standard library |
| JSON | `.json` | Every value, flattened as `$.path.to[0].value = …` | top-level key | standard library |
| Images | `.png`, `.jpg`, `.jpeg`, `.webp`, `.tif`, `.tiff`, `.bmp` | Dimensions, format, selected EXIF, OCR text blocks with bounding boxes and confidence | region (`x,y,w,h`); multi-page TIFF adds the page | Pillow, Tesseract (optional) |

## Behaviour you can rely on

- **Originals are never modified.** Files are opened read-only. Tests check the SHA-256, size and modification time before and after extraction for every format.
- **Nothing is dropped silently.** If a limit stops extraction, or something can't be read (scanned pages without OCR, slide pictures, DOCX comments/footnotes), the result's `warnings` list says exactly what is missing and `status` becomes `partial`.
- **Unchanged files are extracted once.** With an `ExtractionCache`, the same bytes (by SHA-256), extractor version and OCR/table options return the stored result (`from_cache=True`), even under a different file name.
- **Errors are clean.** Corrupt, encrypted, mismatched (e.g. a text file named `.pdf`) and oversized files raise `CorruptFileError` or `FileTooLargeError`. Messages name the file and the reason and never include document content.
- **Works offline.** No extractor uses the network.

## OCR setup (optional)

```bash
pip install "localmind-vault[ocr] @ git+https://github.com/vatsaltank28/LocalMind"
```

You also need the Tesseract program:

- **Windows:** `winget install UB-Mannheim.TesseractOCR`. LocalMind finds it in `C:\Program Files\Tesseract-OCR` even if it isn't on PATH.
- **macOS:** `brew install tesseract`. LocalMind also looks in Homebrew's fixed locations (`/opt/homebrew/bin`, then `/usr/local/bin`) when Tesseract isn't on PATH. This matters when a desktop app starts the MCP server with a minimal PATH.
- **Debian/Ubuntu:** `sudo apt install tesseract-ocr`

Lookup order: `LOCALMIND_TESSERACT_CMD`, then PATH, then the fixed locations above (Windows and macOS only; on Linux, PATH only). LocalMind never searches the disk or installs Tesseract itself. To use a non-standard location, set `LOCALMIND_TESSERACT_CMD` to the executable's path. For other languages, install the Tesseract language pack and pass `Limits(ocr_lang="deu")` (or `"eng+hin"`, etc.).

**What OCR can and cannot do:** it reads printed text it can see. It doesn't describe photos, diagrams or charts, and handwriting accuracy is poor. Visual descriptions are not available; that would need an opt-in vision provider, which is not built.

## Known limitations

All limitations across LocalMind are also collected in [limitations.md](limitations.md).

- **PDF:** reading order follows PDFium's text order, so multi-column layouts may interleave. Table text appears both in the page text and as a structured table. This is intentional: the page text keeps everything, and the table keeps the structure.
- **PDF:** embedded images are counted (`image_count`) but not saved, and not OCRed unless the page has no text layer. Neither the extractor nor the vault stores images.
- **PDF:** heading detection is a font-size heuristic and can miss headings set in body size, or count large callouts as headings.
- **DOCX:** footnotes, endnotes and comments are not extracted. A warning says when they are present.
- **PPTX:** pictures on slides are not OCRed. A warning gives the count.
- **XLSX:** formula cells show the value last saved by the spreadsheet application. Merged cells, charts and comments are not extracted. `.xls` (the old binary format) is not supported.
- **Encodings:** non-UTF-8 text is detected heuristically. A warning names the detected encoding so you can check accented characters.
- **No time limit:** parsing has size and structure limits but no per-file time limit, and parsers run in the calling process (they are not isolated in a subprocess). A crafted file within the limits could still be slow to parse.
- **Speed and memory:** PDF extraction takes about 0.15 s per page on the benchmark machine (a 500-page PDF took 77 s), and text extraction uses about 4.4× the file size in memory. See [performance.md](performance.md).
