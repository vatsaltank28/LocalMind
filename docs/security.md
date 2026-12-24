# Security and threat model

Status: current as of version `0.1.1` (security hardening in Phase 8.3, temporary-file
ownership in Phase 8.4). This page lists what LocalMind defends against, where each defence is implemented,
and which test proves it. It also says plainly what is **not** defended. All limitations, including
non-security ones, are collected in [limitations.md](limitations.md).

**The principle:** LocalMind exposes only files the user has explicitly authorised, never everything the
connected AI agent, or the operating-system account, could reach.

## Who is trusted

| Party | Trust |
|---|---|
| The user, running the `localmind` CLI | Trusted. The CLI reads any path the user names, because the user typed it. |
| An AI agent using the MCP server or the skill | **Not trusted.** It may be prompt-injected by a document it has read. Everything it asks for is checked by LocalMind, not by the agent or its host app. |
| Document contents | **Untrusted data.** They can contain instructions aimed at the agent. |
| Backup archives | Untrusted until verified (manifest, member names, checksums). |

## Behaviour change in Phase 8.3: the MCP server denies file access by default

> **If you use the MCP server, add `--allow-dir`.** Starting with Phase 8.3, `localmind serve` without
> `--allow-dir` cannot extract or restore files from **any** folder. Before, it could read any file your
> account could read. Add one `--allow-dir` per folder to the `args` in your AI client's MCP configuration,
> for example `"args": ["serve", "--allow-dir", "D:\\Notes"]`. Searching and reading the existing vault keep
> working without it.

**Writing is a separate permission.** Backup and export write only into the vault's own `backups/` and
`exports/` folders unless you add `--allow-write-dir`. Restoring a backup needs an `--allow-write-dir` folder.
`--allow-dir` grants reading only and never writing, so a folder you let agents read is not one they can
fill with files.

An empty allowlist is never read as "anywhere". The only unrestricted mode is the CLI, which the user drives
directly.

| Permission | Flag | Default | Used by |
|---|---|---|---|
| Read | `--allow-dir DIR` | none: extraction and restore-from-archive refused | `localmind_extract`, archive of `localmind_restore_backup` (also accepts the vault's own `backups/`) |
| Write (create new items) | `--allow-write-dir DIR` | only the vault's `backups/` (backup) and `exports/` (export); restore refused | `localmind_backup` path, `localmind_export` folder, `localmind_restore_backup` target |
| Replace existing data | none | never, for any tool, in any folder | all MCP tools (the CLI's `restore --overwrite` moves the old vault aside) |

## Threats and defences

| Threat | Defence | Where | Proven by |
|---|---|---|---|
| **An agent reads files the user did not authorise** | MCP server is deny-by-default. `localmind_extract` and `localmind_restore_backup` accept only paths inside an `--allow-dir` folder (restore also accepts the vault's own `backups/`). The refusal explains how to add `--allow-dir`. | `service.resolve_within`, `service.gather_files`, `mcp_server.configure` | `test_security.py::test_empty_allowlist_*`, `test_mcp.py::test_no_allow_dir_denies_files_but_vault_tools_work` |
| **An agent creates files where the user did not allow** | Separate write boundary. A destination is accepted only if its parent folder is inside the vault's own `backups/` or `exports/` (backup and export only) or an `--allow-write-dir` folder, so the temporary file or staging folder written next to it stays inside too. Destinations inside the live vault (other than those two folders) are refused. Symlinks are followed before checking. | `service.resolve_new_within`, `mcp_server._new_path` | `test_mcp.py::test_write_boundaries_are_separate_from_read_permission`, `test_without_write_dirs_restore_is_refused_and_defaults_still_work`, `test_symlinked_write_destination_pointing_outside_is_refused`, `test_security.py::test_write_boundary_is_its_own_permission`, `test_write_destinations_inside_the_live_vault_are_refused`, `test_symlinked_write_parent_pointing_outside_is_refused` |
| **The vault's `backups/` or `exports/` replaced by a link pointing outside** | Implicit write permission (and restore-from permission for `backups/`) covers these folders only while they resolve inside the vault. If one is a symlink or junction pointing elsewhere, default and explicit backups and exports there are refused, and archives reached through it are not trusted. The refusal does not name the link's target. Only `--allow-write-dir` authorises an outside folder. | `mcp_server._own_folder` | `test_mcp.py::test_vault_folder_linked_outside_grants_no_implicit_write` (both folders; uses a junction on Windows, so it runs on every OS) |
| Refusals disclosing filesystem layout | A refused path is named exactly as the agent gave it, never in resolved form, so a refusal never reveals where a symlink points. The message still says why and which folders are allowed (also shown by `localmind_status`). | `service.resolve_within`, `service.resolve_new_within` | `test_security.py::test_refusal_names_the_path_as_given_not_its_symlink_target`, `test_plain_outside_path_error_explains_why`, `test_mcp.py::test_refusals_never_reveal_where_a_symlink_points` |
| Path traversal (`..`), sibling-prefix tricks, Windows UNC (`\\host\share`), device (`\\?\`) and other-drive paths | Paths are fully resolved, then compared by path components (`D:\Notes-old` is not inside `D:\Notes`). | `service.resolve_within` | `test_security.py::test_paths_outside_allowed_folders_are_refused`, `test_windows_device_unc_and_drive_paths_are_refused`, `test_mcp.py::test_allow_dir_refuses_traversal_and_symlink_escapes` |
| Symlink or junction inside an allowed folder pointing outside | Each file is resolved after following links and re-checked, both when named directly and when found by a folder scan (it is then skipped). | `service.gather_files` | `test_security.py::test_symlinked_*` (run on Linux and macOS in CI; skipped on Windows without symlink rights) |
| Prompt injection inside documents | Extracted text is returned inside `<untrusted_content>` blocks with a fixed notice; a closing tag inside a document is escaped. The skill tells the agent to treat it as data. No tool's behaviour depends on document text. | `retrieval/engine.py`, `mcp_server.py`, `skills/localmind/SKILL.md` | `test_mcp.py::test_untrusted_text_cannot_escape_its_block`, `test_retrieval.py::test_rendered_output_wraps_and_escapes_untrusted_text`, Phase 7 headless injection run |
| Search syntax injection | Queries are passed to SQLite FTS5 as quoted terms, never as raw FTS syntax. | `retrieval/` | `test_retrieval.py::test_query_syntax_cannot_inject_fts` |
| Malicious or huge files | Limits: 512 MB per file, 2,000 PDF pages, 100 M image pixels and 200 frames, 2 M spreadsheet cells, 200 MB text, 64 MB / depth 200 JSON. Office files (zip): 2 GB uncompressed, 20,000 members, ratio 200. Files are checked against their signature. No archive is ever unpacked from a document. | `limits.py`, `engine.py`, `extractors/` | `test_engine.py::test_oversized_file_rejected`, `test_zip_bomb_office_file_rejected`, `test_decompression_bomb_image_rejected`, `test_json_depth_limit`, `test_corrupt_files_raise_clean_error`, `test_extractors.py::test_pdf_page_limit_is_reported_not_silent` |
| Destructive operations by an agent | Deletion is two steps: `localmind_plan_delete` returns a token (HMAC-SHA256 over the document's current state with a per-vault secret, compared in constant time). The token stops working once the document changes or is deleted, so it cannot be replayed. Only the vault copy is removed, never the user's original. The tool is annotated destructive. | `vault/store.py` | `test_vault.py::test_delete_requires_token_and_cleans_everything`, `test_delete_token_expires_when_document_changes`, `test_mcp.py::test_deletion_requires_plan_and_token` |
| Overwriting data | Enforced separately from the write boundary, so it holds even inside an allowed write folder. No MCP tool overwrites a vault, a backup file or a non-empty folder. Replacing the live vault needs the CLI (`restore --overwrite`), which moves the old vault aside first. `skill install --force` keeps the old copy. | `mcp_server._new_path`, `vault/portable.py`, `service.install_skill` | `test_mcp.py::test_never_overwrites_vaults_backups_or_exports` (includes an allowed but non-empty restore target), `test_vault.py::test_restore_refuses_non_empty_target_and_moves_aside_on_overwrite`, `test_skill_install.py` |
| Zip-slip and links in backup archives | Before extraction every member name is checked (no absolute, drive, backslash or `..` paths), symlink members are refused, and the manifest must list exactly the archive's members with matching SHA-256. Each destination is re-checked to stay inside the staging folder. | `vault/portable.py` | `test_vault.py::test_restore_rejects_unsafe_archives`, `test_restore_detects_damaged_backup` |
| Data leaving the machine | No network code in the core. The only download (the semantic model) needs `allow_download=true` on that call. | whole package | `test_mcp.py::test_server_is_fully_offline` (every non-loopback connect and DNS lookup recorded), `test_network_guard_is_active_control`, `test_cli.py::test_ordinary_operations_make_no_network_calls`, `test_vault.py::test_vault_operations_make_no_network_calls`, `test_retrieval.py::test_retrieval_is_offline` |
| Leaks through logs | Logs record hash prefixes, extractor names, sizes and timings, never document text, file names or folder names. The MCP server logs to stderr at WARNING. | `engine.py` | `test_security.py::test_logs_never_contain_document_text_or_names` |
| **Repair deleting a temporary file another process is still writing** | Every temporary file is created only after its writer creates and locks a `<temp>.owner` sidecar (`msvcrt.locking` on Windows, `flock` elsewhere), and the lock is held until the temporary file is gone. `check(repair=True)` removes a temporary file only if it can take that lock without waiting. Held lock: kept, reported as in use. Lock check fails unexpectedly: kept, reported. No sidecar (older versions, other programs): kept, reported, never deleted. Age is never used as evidence. The writer re-checks that its sidecar is still the same file (`st_dev`, `st_ino`) after locking, closing the gap between creating and locking it. Used by every atomic write, the extraction cache, original copies and backups. Database and manifest repair continue when cleanup is skipped. | `tempfiles.py`, `vault/store.py` (`check`) | `test_tempfiles.py` (real processes and real OS locks: writers killed after creating the sidecar, after locking and after creating the temporary file; a live writer; repair racing the writer; unexpected lock errors; POSIX-only tests for the sidecar re-check and for unlinking while locked, run on Linux and macOS in CI) |
| Vault corruption on network storage | Vaults on detectable network filesystems are refused (see [vault.md](vault.md)). | `vault/` | `test_portability.py::test_vault_refused_on_network_storage` and related |
| Vulnerable dependencies | CI runs `pip-audit` 2.10.1 on the exact package list of every clean install (core, `ocr`, `semantic`, `mcp`, source archive) on all 9 OS and Python combinations. It runs in its own environment, so it never adds packages to the ones being checked. One finding is temporarily excepted: see [below](#accepted-dependency-vulnerabilities-temporary). | `.github/workflows/ci.yml` | CI job "Build and clean-install", step "Dependency vulnerability audit" |
| Unsafe code patterns | Ruff's `S` rules (ported from Bandit) apply in full to `src/`. Exceptions exist only for `tests/` and `tools/` (asserts, fixed local subprocess calls). The library makes no subprocess calls of its own; pytesseract starts Tesseract. | `pyproject.toml` | CI job "Lint, types, licences" |
| Unreviewed licences | Licence audit of every clean install. See [licensing.md](licensing.md). | `tools/license_audit.py` | `test_license_audit.py` |

## Not defended (known limits)

- **No parse timeouts.** Limits cap input size, but a crafted file within those limits could still make a
  parser slow. Extraction runs in the calling process. A per-file time limit is future work.
- **Check-then-use races.** The path checks do not eliminate filesystem races. Paths are checked, then opened. A process already running on the machine
  could swap a checked file or folder for a symlink in between. Defending against that needs OS-level
  handles (`openat`-style), which LocalMind does not use.
- **Refusals name the allowed folders.** This is deliberate (it tells the user what to change) and the same
  list is shown by `localmind_status`.
- **Everything already in the vault is readable by agents.** `--allow-dir` controls what can be *added*.
  Agents connected to the server can search and read any document already imported. Use a separate vault
  (`--home`) for material an agent should never see.
- **Host apps decide about confirmation.** The destructive annotation is a hint: whether a host asks the user
  before running `localmind_delete_document` is up to the host. LocalMind's own defence is the token.
- **A trusted user is not protected from themselves.** The CLI reads whatever path the user gives it.
- **An agent that also has a shell can bypass `--allow-dir`** by running `localmind extract` or reading
  files directly. LocalMind cannot prevent that: the shell belongs to the host app, whose permission
  settings decide what the agent may run. The skill tells agents to report a refused path to the user and
  never read it another way.
- **Windows releases a killed process's locks shortly after it exits, not instantly.** A repair run in that
  moment reports the temporary file as in use and keeps it; the next repair removes it.
- **Temporary files from before Phase 8.4 have no ownership sidecar,** so repair keeps them and asks you to
  delete them by hand once no LocalMind process is running.
- **macOS network volumes** and cloud-sync folders are not detected as network storage.
- **`pip-audit` reports known vulnerabilities only.** It cannot find unknown ones and depends on its
  advisory databases being current.

## Accepted dependency vulnerabilities (temporary)

CI ignores exactly one advisory, by ID. Any other finding, in Pillow or in another package, still fails the build.

**CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), Pillow: accepted on 2026-12-24, not fixed.**

- **Affected versions:** every Pillow release up to and including 13.0.0, the newest one available on that date.
- **Problem:** in `PIL.ImageMath`, integer division or modulo of the smallest 32-bit integer by -1 raises a
  hardware exception. A crafted 32-bit TIFF can supply that value, so a program that runs such an operation on
  an untrusted image can be crashed.
- **Risk:** moderate (CVSS 4.0 score 5.7). The impact is loss of availability; the advisory reports no data
  exposure and no code execution.
- **Why it is accepted for now:** LocalMind does not use `ImageMath`. A text search of LocalMind's source and of
  its installed dependencies (development environment, including the `ocr`, `mcp` and `semantic` packages) found
  no use of it outside Pillow itself. The vulnerable code is still installed: a program that uses `ImageMath` in
  the same environment remains affected.
- **Current mitigation:** the minimum Pillow version is 13.0.0, which excludes older releases with many more
  known vulnerabilities. Images also stay subject to the size, pixel and frame limits above.
- **Removal condition:** the fix is merged upstream and expected in Pillow 13.1.0. Once a patched release is
  available and `pip-audit` passes with it, raise the minimum Pillow version to that release, and remove
  `--ignore-vuln CVE-2026-137940` from `.github/workflows/ci.yml` and this entry. Also remove the exception, or
  reassess it, if LocalMind or a dependency starts using `ImageMath`.

## Reporting a vulnerability

Please don't disclose a vulnerability publicly. Report it through GitHub's private vulnerability reporting, as
described in [SECURITY.md](../SECURITY.md).
