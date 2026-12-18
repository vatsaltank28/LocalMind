# Licensing decisions

Status: **Phase 1, proposed.** Checked on 2026-12-17 against the packages installed in the development virtual environment (Windows, Python 3.13), using `pip-licenses` and the license files shipped inside each wheel.

## Project licenses

| Part | License |
|---|---|
| Source code, tests, scripts, skill files | Apache-2.0 |
| Original documentation in `docs/` | CC-BY-4.0 (stated in `docs/LICENSE`) |
| Contributions | Inbound = outbound under Apache-2.0 §5. No CLA. DCO sign-off (`git commit -s`) is requested. |

## PDF backend decision

| Library | License | Decision |
|---|---|---|
| pypdfium2 (+ bundled PDFium) | Apache-2.0 / BSD-3-Clause | **Default** |
| pdfplumber → pdfminer.six | MIT | **Default** (tables, word positions, font sizes for headings) |
| PyMuPDF | AGPL-3.0 or commercial | **Not used in v0.1.** If it is ever added as an optional extra, the docs must warn that installing it puts a deployment under the AGPL when the program is distributed or offered over a network. |

## Core install: full transitive chain

**Phase 2 re-check:** a clean virtual environment with only `localmind[ocr]` installed contains exactly: pydantic, pydantic_core, annotated-types, typing-inspection, typing_extensions, pypdfium2, pdfplumber, pdfminer.six, charset-normalizer, cryptography, cffi, pycparser, python-docx, python-pptx, XlsxWriter, lxml, openpyxl, et_xmlfile, Pillow, pytesseract and packaging. All are permissive.

**Phase 5 re-check (CLI):** a clean virtual environment with only the built `localmind` wheel installed contains 28 packages. Compared with Phase 2 it adds typer 0.29 (MIT), rich (MIT), markdown-it-py (MIT), mdurl (MIT), Pygments (BSD-2-Clause), shellingham (ISC), annotated-doc (MIT) and colorama (BSD-3-Clause; pulled in by typer). **Click is not installed as a separate package:** typer 0.29 ships an adapted copy of Click 8.3.1 inside `typer/_click/`, together with Click's BSD-3-Clause licence file (Copyright 2014 Pallets). The core install takes about 115 MB in `site-packages` on Windows, most of it pypdfium2's PDFium binary and lxml.

The full list, including packages that later phases add:

| Package | License | Notes |
|---|---|---|
| pydantic, pydantic_core, annotated-types, typing-inspection | MIT | |
| typing_extensions | PSF-2.0 | |
| typer, rich, markdown-it-py, mdurl | MIT | |
| click (bundled inside typer as `typer/_click`) | BSD-3-Clause | Licence file shipped with typer. |
| shellingham | ISC | |
| Pygments | BSD-2-Clause | |
| colorama (Windows only) | BSD-3-Clause | |
| pypdfium2 | Apache-2.0 / BSD-3-Clause | **Bundles binaries.** See below. |
| pdfplumber, pdfminer.six, charset-normalizer | MIT | |
| cryptography | Apache-2.0 OR BSD-3-Clause | Pulled in by pdfminer.six. Its wheel bundles OpenSSL (Apache-2.0). |
| cffi | MIT-0 | |
| pycparser | BSD-3-Clause | |
| python-docx, python-pptx, openpyxl, et_xmlfile | MIT | |
| XlsxWriter | BSD-2-Clause | Pulled in by python-pptx |
| lxml | BSD-3-Clause | The wheel bundles libxml2/libxslt (MIT) |
| Pillow | MIT-CMU (HPND) | The wheel bundles libjpeg-turbo, libpng, zlib, libtiff, freetype, etc. (permissive) |

**Binaries bundled in the pypdfium2 wheel** (license files are in `pypdfium2-*.dist-info/licenses/BUILD_LICENSES/`): PDFium (BSD-3), pdfium-binaries (MIT), abseil (Apache-2.0), AGG 2.3 (BSD-style), dragonbox (Apache-2.0 with LLVM exception / Boost), fast_float (MIT/Apache-2.0), FreeType (FTL), HarfBuzz (MIT), Highway (Apache-2.0/BSD-3), ICU (Unicode), Little CMS (MIT), libjpeg-turbo (IJG/BSD-3/zlib), OpenJPEG (BSD-2), libpng (libpng), libtiff (libtiff), simdutf (Apache-2.0/MIT), zlib (zlib). The **musl Linux** wheels also bundle libgcc/libstdc++ (GPL-3.0 **with the GCC Runtime Library Exception**, which allows this use). The scan found no GPL or AGPL code without an exception in the core chain.

**Result: the core chain is compatible with distributing LocalMind under Apache-2.0.** Attribution is still required: the NOTICE and THIRD_PARTY_NOTICES files will list these packages, and LocalMind redistributes none of their files itself (pip installs them).

## Optional extras

| Extra | Packages | License | Notes |
|---|---|---|---|
| `mcp` | mcp, mcp-types (MIT), plus starlette, uvicorn, sse-starlette, httpx2/httpcore2, idna (BSD-3), python-multipart, opentelemetry-api (Apache-2.0), PyJWT, anyio, h11, jsonschema, referencing, rpds-py, attrs (MIT), pywin32 (PSF, Windows only) | All permissive | Checked from the installed environment |
| `ocr` | pytesseract 0.3.13 (+ packaging: Apache-2.0 OR BSD-2-Clause) | Apache-2.0 | **Verified in Phase 2** with a clean install. The Tesseract engine (Apache-2.0, tested with 5.4.0) is a separate program the user installs. It is not bundled. |
| `video` | faster-whisper, ctranslate2, onnxruntime, tokenizers, huggingface-hub | MIT / MIT / MIT / Apache-2.0 / Apache-2.0 (from upstream; **to verify when installed in Phase 10**) | Whisper model weights are MIT. They are downloaded on first use, so this is the one opt-in network step. |
| — | FFmpeg | LGPL-2.1+, or GPL if built with GPL components | **Not bundled and not linked.** It's called as a separate program on the user's PATH, so LocalMind's license is not affected. The docs will say so. |
| `mcp` | mcp 2.3.0 and mcp-types (MIT), anyio, attrs, jsonschema, referencing, rpds-py, PyJWT, h11, truststore (MIT), starlette, sse-starlette, uvicorn, httpx2, httpcore2, idna, click (BSD-3-Clause), opentelemetry-api, python-multipart (Apache-2.0), pywin32 on Windows (PSF) | **Verified in Phase 6** with a clean install of `localmind[mcp]` (49 packages in total) | All permissive. Kept out of the core because the SDK brings a web stack that the stdio server does not use. |
| `semantic` | fastembed 0.10 (Apache-2.0), onnxruntime (MIT), numpy (BSD-3 and others), tokenizers, huggingface_hub, requests, hf-xet, flatbuffers (Apache-2.0), protobuf, fsspec (BSD-3), loguru, mmh3, filelock, urllib3, PyYAML, py_rust_stemmers (MIT; its metadata says UNKNOWN but its bundled LICENSE file is MIT), **certifi and tqdm (MPL-2.0)** | **Verified in Phase 4** with a clean install (48 packages in total, including core) | MPL-2.0 is file-level copyleft. Using these packages unmodified, installed separately by pip, places no obligations on LocalMind's code. **Default model:** `BAAI/bge-small-en-v1.5`, downloaded as `Qdrant/bge-small-en-v1.5-onnx-Q`, both **MIT** according to their Hugging Face model metadata. The model is downloaded only on explicit opt-in, never bundled. |

## Development-only tools (not shipped)

pytest, pluggy, iniconfig (MIT), ruff (MIT), mypy, mypy_extensions, librt, ast_serialize (MIT), pathspec (**MPL-2.0**, a mypy dependency, file-level copyleft that is fine for development tooling we don't distribute), reportlab (BSD, used to build test PDFs), pip-licenses (MIT), pip-audit (Apache-2.0).

## CI enforcement (Phase 8)

A CI job installs the core and `[mcp]` extra in a clean environment and fails if `pip-licenses` reports any license outside an allow-list (MIT, BSD, Apache-2.0, ISC, PSF, MIT-CMU/HPND, MIT-0, Unlicense, Zlib). Exceptions must be added to the list and explained there.

## Automated licence audit (Phase 8.1)

`tools/license_audit.py` checks every installed distribution against `tools/license-policy.json`. It uses only
the standard library, so CI runs it inside each clean install: core, `ocr`, `semantic`, `mcp`, the source
archive, and the development environment.

**Policy:**
- `allowed` is the approved licence list: MIT, MIT-0, MIT-CMU, BSD-2-Clause, BSD-3-Clause, 0BSD, Apache-2.0,
  ISC, PSF-2.0, HPND, Zlib, CC0-1.0 and MPL-2.0.
- **MPL-2.0** is weak, file-level copyleft. It is approved only for unmodified use as a dependency (certifi,
  pathspec, tqdm).
- `packages` is the reviewed inventory: 86 packages, each with its reviewed licence.

**The audit fails** (and nothing is approved automatically) when a package:
- is not in the inventory;
- has a reviewed licence outside the approved list;
- declares a licence different from the reviewed one;
- declares no recognisable licence and was not reviewed by hand.

**Packaging tools (Phase 8.2.4):** `pip`, `setuptools` and `wheel` are installed by `python -m venv` itself, not
by LocalMind. Python 3.11 environments include setuptools, and setuptools 79.0.1 declares no licence the audit can
recognise. These three are skipped only while nothing else installed requires them. LocalMind's own requirements
count, extras included. A third-party package's optional extras don't count, and the three tools don't count as
requiring each other. As soon as something installed requires one of them, it is audited like any other package.
Unrecognised licences still fail for every other package. Regression tests are in `tests/test_license_audit.py`.

**Reviewed by hand** (each with a note in the policy file):
- `pypdfium2`: its metadata lists "BSD-3-Clause, Apache-2.0, dependency licenses"; the bundled binaries are
  reviewed above.
- `py-rust-stemmers`: its metadata has no licence field; the licence file it ships is MIT.

**Verified on Windows (Python 3.13):** all six environments pass. Three deliberately broken policies each
fail with exit code 1: a package removed, a licence changed to GPL-3.0-only, and a manual review removed.

**Not yet verified:** Linux and macOS may install packages that Windows does not (and Windows installs
`pywin32`, `colorama` and `win32-setctime`, which they do not). Any such package fails the audit until it is
reviewed.

