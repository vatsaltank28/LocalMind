# Third-party notices

LocalMind is licensed under the Apache License 2.0 (see `LICENSE` and `NOTICE`).

> **Embedding model licensing:** The default `bge-small-en-v1.5` model is MIT-licensed. Users selecting a
> different embedding model (for example through `RetrievalOptions.embedding_model`) are responsible for
> reviewing and complying with that model's own licence and usage restrictions. Some models may have
> non-commercial or other restrictive terms. FastEmbed's NOTICE includes model-specific attributions and
> licence information; it does not grant rights to every model it can load.

**LocalMind does not bundle third-party code.** Its wheel and source archive contain only LocalMind's own
files. The packages below are installed separately by pip from their own distributions, each with its own
licence files (`pip show -f <package>` lists them). This file names them for attribution and so users can
see what they are installing. The licence text and copyright notices in each package's own distribution are
authoritative. This file does not restate copyright holders except where it quotes a NOTICE file verbatim.

**Sources:**
- The reviewed licence inventory, `tools/license-policy.json`. CI checks it against every clean install on
  Windows, Linux and macOS with Python 3.11–3.13 (see [docs/licensing.md](docs/licensing.md)).
- The installed packages' metadata and licence files.

The dependency tree was taken from the development environment on Windows with Python 3.13. Versions are the
ones installed there. pip resolves versions within the ranges in `pyproject.toml`, so yours may differ.
Packages marked *(Windows)* are installed only on Windows.

## Runtime dependencies (always installed)

| Package | Licence | Notes |
|---|---|---|
| pydantic, pydantic-core | MIT | |
| annotated-types, typing-inspection | MIT | |
| typing-extensions | PSF-2.0 | |
| pypdfium2 | BSD-3-Clause AND Apache-2.0 | Bundles PDFium and other binaries; see "Binaries bundled in dependency wheels" below |
| pdfplumber, pdfminer.six | MIT | |
| charset-normalizer | MIT | |
| cryptography | Apache-2.0 OR BSD-3-Clause | Required by pdfminer.six; its wheel bundles OpenSSL (Apache-2.0) |
| cffi | MIT-0 | |
| pycparser | BSD-3-Clause | |
| python-docx, python-pptx | MIT | |
| XlsxWriter | BSD-2-Clause | Required by python-pptx |
| lxml | BSD-3-Clause | Its wheel bundles libxml2 and libxslt (MIT) |
| openpyxl, et-xmlfile | MIT | |
| Pillow | MIT-CMU | Its wheel bundles image libraries (libjpeg-turbo, libpng, zlib, libtiff, FreeType and others), under permissive licences |
| typer | MIT | Ships an adapted copy of Click inside `typer/_click/`, with Click's BSD-3-Clause licence file |
| rich, markdown-it-py, mdurl | MIT | |
| Pygments | BSD-2-Clause | |
| shellingham | ISC | |
| annotated-doc | MIT | |
| colorama *(Windows)* | BSD-3-Clause | |

## Optional dependencies

### `ocr`

| Package | Licence | Notes |
|---|---|---|
| pytesseract | Apache-2.0 | |
| packaging | Apache-2.0 OR BSD-2-Clause | |

The **Tesseract OCR engine** is a separate program that you install yourself (Apache-2.0). LocalMind does not
bundle, download or link it; pytesseract runs it as a separate process.

### `mcp`

| Package | Licence |
|---|---|
| mcp, mcp-types | MIT |
| anyio, attrs, h11, jsonschema, jsonschema-specifications, referencing, rpds-py, PyJWT, truststore | MIT |
| starlette, sse-starlette, uvicorn, httpx2, httpcore2, idna, click | BSD-3-Clause |
| opentelemetry-api, python-multipart | Apache-2.0 |
| pywin32 *(Windows)* | PSF-2.0 |

### `semantic`

| Package | Licence | Notes |
|---|---|---|
| fastembed | Apache-2.0 | Ships a NOTICE file, quoted below |
| onnxruntime | MIT | Ships `ThirdPartyNotices.txt` for the components it bundles |
| numpy | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | |
| tokenizers, huggingface-hub, hf-xet, flatbuffers | Apache-2.0 | hf-xet is installed only on x86-64 and ARM64 machines |
| requests | Apache-2.0 | Ships a NOTICE file, quoted below |
| protobuf, fsspec, httpx2, httpcore2, idna, click | BSD-3-Clause | |
| loguru, mmh3, filelock, urllib3, PyYAML, anyio, h11, truststore, py-rust-stemmers | MIT | |
| packaging | Apache-2.0 OR BSD-2-Clause | |
| certifi | MPL-2.0 | Weak, file-level copyleft. Used unmodified, as a separate package |
| tqdm | MPL-2.0 AND MIT | As above |
| colorama, win32-setctime *(Windows)* | BSD-3-Clause, MIT | |

**Embedding model.** The default model is `BAAI/bge-small-en-v1.5`, downloaded as
`Qdrant/bge-small-en-v1.5-onnx-Q`. Both are MIT according to their Hugging Face model metadata. It is
downloaded only when you explicitly allow it, and is never bundled. If you choose a different model, that
model's own licence applies. fastembed's NOTICE (below) names models with non-commercial (CC-BY-NC-4.0) and
Gemma terms; LocalMind does not use them by default.

## Binaries bundled in dependency wheels

The **pypdfium2** wheel bundles these components, with licence files in
`pypdfium2-*.dist-info/licenses/BUILD_LICENSES/`:
- PDFium (BSD-3-Clause) and pdfium-binaries (MIT);
- abseil, dragonbox, Highway, simdutf (Apache-2.0, or with alternatives);
- AGG 2.3 (BSD-style), fast_float (MIT/Apache-2.0), FreeType (FTL), HarfBuzz (MIT), ICU (Unicode);
- Little CMS (MIT), libjpeg-turbo (IJG/BSD-3-Clause/zlib), OpenJPEG (BSD-2-Clause), libpng, libtiff, zlib.

The musl Linux wheels also bundle libgcc and libstdc++, under GPL-3.0 **with the GCC Runtime Library
Exception**, which permits this use. The licence review found no GPL or AGPL code without such an exception.

## NOTICE files of Apache-2.0 dependencies

Two dependencies ship a NOTICE file. They are reproduced verbatim from the installed distributions
(fastembed 0.10.0 and requests 2.34.2).

**fastembed** (`fastembed-0.10.0.dist-info/licenses/NOTICE`):

```
Copyright 2024 Qdrant

This product includes software developed by Qdrant

This distribution includes the following Jina AI models, each with its respective license:
- jinaai/jina-colbert-v2
    - License: cc-by-nc-4.0
- jinaai/jina-reranker-v2-base-multilingual
    - License: cc-by-nc-4.0
- jinaai/jina-embeddings-v3
    - License: cc-by-nc-4.0

These models are developed by Jina (https://jina.ai/) and are subject to Jina AI's licensing terms.

This distribution includes the following Gemma-based models, each with its respective license:
- Qdrant/colpali-v1.3-fp16
    - License: gemma
- google/embeddinggemma-300m
    - License: gemma

Gemma is provided under and subject to the Gemma Terms of Use found at ai.google.dev/gemma/terms

Additional Notes:
This project also includes third-party libraries with their respective licenses. Please refer to the documentation of each library for details regarding its usage and licensing terms.
```

**requests** (`requests-2.34.2.dist-info/licenses/NOTICE`):

```
Requests
Copyright 2019 Kenneth Reitz
```

## Development and test tools (not shipped, not installed for users)

pytest, pluggy, iniconfig, ruff, mypy, mypy-extensions, librt, ast-serialize, reportlab, pip-licenses,
pip-audit, build and PyYAML (MIT, BSD or Apache-2.0); pathspec (MPL-2.0, a mypy dependency). They are used
only to develop and test LocalMind.

## Known gaps

- **tokenizers** ships no licence file in its wheel. Its Apache-2.0 licence is taken from its package
  metadata and the reviewed policy.
- **py-rust-stemmers** declares no licence in its metadata. The licence file it ships is MIT (reviewed by
  hand).
- Versions differ between platforms and over time. The CI licence audit, not this file, is what checks every
  installed package on every supported platform.
