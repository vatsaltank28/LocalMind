# Security policy

## Reporting a vulnerability

**Please don't disclose a vulnerability in a public issue, pull request, discussion or commit.**

Report it privately through GitHub's private vulnerability reporting (you need a GitHub account):

1. Open https://github.com/vatsaltank28/LocalMind/security/advisories/new, or go to the repository's
   **Security** tab and choose **Report a vulnerability**.
2. Fill in the form and submit it. The report is visible only to you, the maintainers and anyone added to it
   as a collaborator, until an advisory is published.

### What to include in the private report

- The LocalMind version or commit (`localmind --version` or `git rev-parse HEAD`), your operating system and
  your Python version.
- Which interface is affected: the CLI, the MCP server (`localmind serve`, with its `--allow-dir` and
  `--allow-write-dir` settings) or the Agent Skill.
- Steps to reproduce, and the smallest file or archive that triggers the problem.
- What an attacker gains: for example reading files outside an allowed folder, writing where it shouldn't,
  deleting or overwriting data, escaping the untrusted-content wrapping, or making a network connection.

### What to keep out of public places

- Exploit details, proof-of-concept files or crafted documents and archives.
- Real documents, vault contents, backups, or file and folder names from your machine. Use synthetic files
  where you can.
- Logs that contain your paths or document text.

## Scope

**In scope:** LocalMind's own code in this repository (`src/localmind/`, `skills/localmind/`, `tools/`), its
defences against untrusted AI agents and untrusted documents, and its handling of backup archives. The threat
model, every defence and the test that proves it are in [docs/security.md](docs/security.md).

**Out of scope (report these upstream):**
- vulnerabilities in third-party packages (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)); CI runs
  `pip-audit` for known ones;
- the Tesseract program;
- AI client applications, and their permission or confirmation settings.

**Known limitations, not vulnerabilities.** These are documented in [docs/security.md](docs/security.md) and
[docs/limitations.md](docs/limitations.md):
- there is no per-file parse time limit;
- check-then-use (TOCTOU) races in path checks;
- an agent that also has a shell can bypass `--allow-dir`;
- connected agents can read everything already in the vault;
- host applications decide whether to ask before a destructive tool runs;
- macOS network volumes and cloud-sync folders are not detected as network storage.

A report showing that one of these is worse than documented is welcome.

## Supported versions

The current version is `0.1.1`. Security fixes are made on the `main` branch.
