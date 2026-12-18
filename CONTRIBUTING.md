# Contributing to LocalMind

Thank you for helping. LocalMind is a local-first knowledge vault for AI agents. It extracts your files once,
keeps the text in a private vault on your machine, and returns cited excerpts through a CLI, an MCP server
and an Agent Skill. It works offline, and nothing leaves the machine unless you explicitly allow a model
download.

Before changing behaviour, read [docs/architecture.md](docs/architecture.md). The one rule that shapes
everything: **one engine, many front doors.** The CLI (`cli/app.py`) and the MCP server (`mcp_server.py`)
are thin adapters over the same modules: `service.py`, `engine.py`, `vault/` and `retrieval/`. A feature is
implemented once, there, never in an adapter or in the skill.

## Development setup

You need Python 3.11, 3.12 or 3.13.

```bash
git clone https://github.com/vatsaltank28/LocalMind
cd LocalMind
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
```

The `dev` extra includes the `ocr` and `mcp` extras and the test and lint tools. The other optional groups
are:

| Extra | Adds | Notes |
|---|---|---|
| `ocr` | pytesseract | Also needs the Tesseract program; see [docs/supported-formats.md](docs/supported-formats.md). OCR tests skip without it. |
| `mcp` | the MCP Python SDK | Needed for `localmind serve` and `tests/test_mcp.py`. |
| `semantic` | fastembed, numpy | Not part of `dev`. Its tests skip unless the model is already available; the suite never downloads it. |

## Checks: run all of these before opening a pull request

These are the same commands CI runs:

```bash
python -m pytest              # the full test suite
ruff check src tests tools    # lint, including the Bandit-derived security (S) rules for src/
mypy && mypy tools            # type checks
python tools/license_audit.py # licence audit of the installed packages
git diff --check              # no whitespace errors
```

CI (`.github/workflows/ci.yml`) also does the following, on Windows, Ubuntu and macOS with Python 3.11–3.13:
- runs the tests;
- builds the wheel and source archive, installs each extra into a clean environment, and checks each
  install with the licence audit, `pip-audit` and a smoke test;
- runs a cross-OS backup and restore matrix;
- validates the Agent Skill with the official `skills-ref` validator.

## Cross-platform expectations

LocalMind supports Windows, Linux and macOS equally. Code and tests must:
- use `pathlib` and never assume `/` or `\`, case sensitivity, or a particular Unicode normalisation;
- store vault paths relative to the vault and with `/`;
- write files through the existing atomic-write helpers (`vault/layout.py`, `tempfiles.py`), not ad hoc;
- not depend on symlink rights. Symlink tests skip on Windows when they aren't available; follow the
  existing patterns;
- not use the network. Tests check that ordinary operations make no network calls.

If you can only test on one operating system, say so in the pull request. CI covers the rest.

## What a change needs

- **Tests** that fail without the change and pass with it. Prefer deterministic checks (counting statements
  or files written, comparing outputs) to timing thresholds.
- **Documentation:** update the page in `docs/` that describes the behaviour you changed. New limitations go
  in [docs/limitations.md](docs/limitations.md), security-relevant changes in
  [docs/security.md](docs/security.md), and user-visible changes in `CHANGELOG.md` under "Unreleased".
- **No unverified claims.** Don't document a platform, client or integration as working unless it was
  actually run; see the labels in [docs/compatibility.md](docs/compatibility.md).
- **Security boundaries stay intact.** Don't weaken the MCP read and write permissions (`--allow-dir`,
  `--allow-write-dir`), the never-overwrite rule, the deletion token, the untrusted-content wrapping, or the
  offline default to make a test pass. If a change touches any of them, explain why in the pull request.
- **New dependencies** must be permissively licensed, reviewed, and added to `tools/license-policy.json`.
  Prefer an optional extra over a core dependency. See [docs/licensing.md](docs/licensing.md).

## Pull requests

- Keep each pull request focused on one change, with a description of what changed and why.
- Include the commands you ran and their results, and the operating systems you tested on.
- All CI jobs must pass.
- Commit messages follow the existing style, for example `fix: …`, `feat: …`, `docs: …`, `perf: …`, `ci: …`.

## Reporting security problems

Please don't report vulnerabilities in public issues. See [SECURITY.md](SECURITY.md).

## Licensing

LocalMind is licensed under the Apache License 2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE)). Under section 5 of
that licence, contributions you submit are made under the same licence. There is no contributor licence
agreement, and no sign-off is required. Third-party packages are listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
