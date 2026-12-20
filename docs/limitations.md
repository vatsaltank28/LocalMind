# Known limitations

Every known limitation of LocalMind, in one place. Each is also described, with more context, on the page
linked after it. They describe the current state. They are not promises to change it.

## Extraction

- **No per-file time limit.** Size and structure limits cap the input, but parsers run in the calling process
  with no time limit and no subprocess isolation. A crafted file within the limits could still be slow to
  parse. ([security.md](security.md), [supported-formats.md](supported-formats.md))
- **PDF extraction is slow on long documents:** about 0.15 s per page on the benchmark machine. A 500-page
  PDF took 77 s, nearly all of it in heading detection. Memory stays flat, at about 83 MB at peak.
  ([performance.md](performance.md))
- **Text extraction memory grows with file size:** about 4.4× the file size. A 200 MB text file (the size
  limit) peaked at about 918 MB. ([performance.md](performance.md))
- **OCR needs Tesseract,** a separate program the user installs (plus the `ocr` extra). Without it, scanned
  pages and images yield no text, and a warning says so. OCR reads printed text only: it does not describe
  photos, diagrams or charts, and handwriting accuracy is poor. ([supported-formats.md](supported-formats.md))
- **OCR is not verified on Intel Macs.** Homebrew has no prebuilt Tesseract package for the Intel macOS CI
  runner, so the OCR tests are skipped there. ([compatibility.md](compatibility.md))
- **Format gaps:**
  - PDF reading order follows PDFium, so multi-column layouts may interleave;
  - PDF headings come from a font-size heuristic;
  - PDF images are counted but not saved;
  - DOCX footnotes, endnotes and comments are not extracted;
  - pictures on PPTX slides are not OCRed;
  - XLSX formula cells show the last saved value, and merged cells, charts and comments are not extracted;
  - non-UTF-8 text encodings are detected heuristically;
  - video, audio, archives and the old binary Office formats (`.doc`, `.ppt`, `.xls`) are not supported.

  Where content is skipped, a warning says so. ([supported-formats.md](supported-formats.md))

## Performance evidence

All figures come from one Windows 11 machine. Run-to-run noise there was about ±20% for import and up to
±40% for backup. ([performance.md](performance.md))

- **The improvement over the old implementation at 10,000 documents was not measured.** The improvement is
  measured at 1,000 documents. At 10,000 documents only the current code was run, and it kept about the same
  import throughput (16.8 documents per second).
- **Semantic search has not been benchmarked.** It needs the embedding model downloaded, and the benchmark
  never downloads it.

## Vault and concurrency

- **Network shares are not supported.** SQLite's WAL mode needs a local filesystem. Vaults on detectable
  network filesystems are refused; macOS network volumes and cloud-sync folders are not detected.
  ([vault.md](vault.md), [security.md](security.md))
- **Cross-process manifest consistency is not guaranteed.** `collection.json` is a derived file; the database
  is authoritative.
  - While another process's batch import is running, `check()` can report that collection's manifest as
    stale. That warning is temporary.
  - A repair running at the same moment as another process's import can leave a stale manifest.
  - The next manifest write or `check(repair=True)` reconciles it. ([vault.md](vault.md))
- **Temporary files from before Phase 8.4 are not cleaned up automatically.** They have no ownership sidecar,
  so `check(repair=True)` keeps them and reports them. Delete them by hand once no LocalMind process is
  running. ([vault.md](vault.md))
- **On Windows, a killed process's locks are released shortly after it exits, not instantly.** A repair run
  in that moment reports the temporary file as in use and keeps it; the next repair removes it.
  ([vault.md](vault.md))

## Security

([security.md](security.md) has the full list, with the defences that do exist.)

- **Check-then-use races (TOCTOU).** Paths are checked, then opened. A process already running on the machine
  could swap a checked file or folder for a symlink in between. Preventing that needs OS-level handles
  (`openat`-style), which LocalMind does not use.
- **An agent that also has a shell can bypass `--allow-dir`** by running `localmind extract` itself or by
  reading files directly. The host application's permission settings decide what the agent may run.
- **Everything already in the vault is readable by connected agents.** `--allow-dir` controls what can be
  added, not what can be read. Use a separate vault (`--home`) for material an agent should never see.
- **Host applications decide about confirmation.** The destructive-tool annotation is only a hint; LocalMind's
  own defence for deletion is the confirmation token.
- **`pip-audit` finds known vulnerabilities only.** It depends on its advisory databases being current.

## Integrations

([compatibility.md](compatibility.md))

- **The MCP server has not been tested inside any host application** (Claude Desktop, Claude Code,
  Cursor, VS Code, Codex or others). It has been tested only with the official MCP Python SDK
  client, and by a smoke test in CI.
- **The Agent Skill has been tested only in Claude Code,** in two headless runs on Windows, using the CLI.
  That does not cover the MCP server inside Claude Code. Codex documents Agent Skills support but has not
  been run.
- **MCP support in host applications is unverified.** No official documentation was cited for MCP support
  in Claude Code, Codex, Claude Desktop, Cursor or VS Code.
- **ChatGPT and Grok are unverified.** No official documentation was found confirming that either can reach
  a local stdio MCP server, and Grok has no documented Agent Skills support. Without local access, the
  fallback is pasting the output of `localmind ask … --format md`.
