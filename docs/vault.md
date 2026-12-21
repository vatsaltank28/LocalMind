# The LocalMind vault

The vault is where LocalMind keeps everything it has extracted, permanently, on your machine. It's a plain
folder: you can move it, back it up, and read its Markdown files without LocalMind.

## Location

The vault location is chosen in this order: the `home` passed in code (or `--home` on the CLI),
then `$LOCALMIND_HOME`, then `~/LocalMind`.

```
LocalMind/
├── vault.db                       SQLite database: the source of truth
├── config.toml                    settings (keep_originals, default_collection, [limits])
├── documents/<document-id>/
│   ├── extracted.md               full extraction of the current version, with source anchors
│   ├── summary.md                 automatic outline (no AI): structure, counts, warnings, opening text
│   ├── metadata.json              document record and every version's metadata
│   └── versions/v1.md, v2.md …    full extraction of every version, kept forever
├── collections/<name>/collection.json   manifest of the collection's documents
├── originals/<sha[:2]>/<sha>.<ext>      only if keep_originals = true (content-addressed, stored once)
├── .manifest.lock                 empty; locked while a collection manifest is written (not backed up)
├── backups/   exports/   logs/
└── cache/extractions/             persistent extraction cache (safe to delete; never backed up)
```

**Everything under `documents/` and `collections/` is generated from `vault.db`.** If a file goes missing
(say after a crash), `Vault.check(repair=True)` regenerates it from the database.

## Documents, versions, collections

- A **collection** is a separate knowledge space (`college`, `research`, …). Names are 1–63 lowercase
  letters, digits, `-` or `_`. Searches with a collection never return documents from another one.
  `default` always exists.
- A **document** has a random 16-hex-character id that never changes, even when the file changes.
- A **version** is one extraction of one exact file content (SHA-256).

What happens when you import:

| Situation (within the same collection) | Result | Extraction runs? |
|---|---|---|
| Same SHA-256 as a document's current version, under any name | `unchanged`. Nothing is written. | No |
| Same source path, different bytes | `new_version`. Earlier versions are kept. | Yes |
| `reprocess=True` or `Vault.reprocess(id)` | `new_version` | Yes |
| Anything else | `created` | Only if this exact content hasn't been extracted before (persistent cache) |

Search covers the **current** version of each document. Earlier versions stay readable with
`vault.sections(doc_id, version=N)` and in `versions/vN.md`.

## Database schema (version 1)

| Table | Purpose |
|---|---|
| `meta` | `schema_version`, `vault_id`, `created_at`, `created_by`, and a random `secret` for delete-confirmation tokens |
| `collections` | name, description, created_at |
| `documents` | id, collection, filename, source_path, file_type, current_version, created_at, updated_at |
| `versions` | per version: sha256, size, filename, extractor and version, methods, status, warnings, metadata (JSON), extracted_at, imported_at, extracted_path, original_copy |
| `chunks` | one row per extracted section: kind, text, `ref` (SourceRef JSON), `ref_label` (e.g. `p. 3`), the full section JSON |
| `chunks_fts` | FTS5 index over `chunks.text` and `ref_label` (`unicode61`, accents folded), kept in sync by triggers |

Foreign keys cascade: deleting a document deletes its versions and chunks, and the triggers remove their
full-text index entries. Timestamps are UTC ISO-8601. Stored file paths are relative to the vault and use `/`.

## Migrations

- `meta.schema_version` records the schema. Migrations are an append-only list in
  `localmind/vault/schema.py`. A released migration is never edited.
- When a vault is opened, each pending migration runs in **its own transaction**. Before the first one,
  `vault.db` is copied to `backups/pre-migration-vX-to-vY-<time>.db`.
- A vault created by a **newer** LocalMind is refused with a clear message. It is never downgraded.
- Restoring an older backup runs the same migrations on the restored copy.

## Crash safety and concurrent clients

- **Each import is a single `BEGIN IMMEDIATE` transaction.** After a crash, power loss or kill, a document
  is either fully stored or absent. SQLite runs in WAL mode with `synchronous=FULL`.
- **Files are written after commit**, by writing to a temp file and renaming it. A crash between commit and
  file writing leaves files missing, never corrupt. `check(repair=True)` regenerates them.
- **Several processes** (for example the CLI and an MCP server at once) can use one vault:
  - WAL lets readers work while one writer writes.
  - Writers queue with a 30-second busy timeout.
  - Extraction happens outside the transaction, and the duplicate check is repeated inside it, so two
    clients importing the same file at once still produce one document.
- **Collection manifests (`collections/<name>/collection.json`) are derived files.** The database is
  authoritative; a manifest can be rebuilt from it at any time.
  - A batch import (a folder, or several files at once) writes each collection's manifest **once, at the
    end**, instead of after every file. Every file is still its own committed transaction.
  - If a batch is killed before its end, the manifest is stale. `check()` compares every field of every
    document entry with the database and reports it; `check(repair=True)` rewrites it immediately.
  - **Manifest writes are serialised across processes** by an exclusive lock on `.manifest.lock` in the vault
    folder (`msvcrt.locking` on Windows, `flock` elsewhere). The manifest is built from the database *after*
    the lock is taken, so the last writer always writes the newest committed state: a slower process can no
    longer overwrite a newer manifest with an older one. `check()` compares and repairs under the same lock.
    The lock is never held while waiting for the database write lock, so the two cannot deadlock; the operating
    system releases it if its holder crashes, and waiting for it is bounded (30 s, then a clear error).
  - On Windows, renaming onto a file that another program has open at that instant fails transiently; the
    rename is retried (10 attempts, about 1.1 s in total) before the error is raised.
  - **Known limit:** while another process's batch is still running, `check()` can report its collection's
    manifest as stale, because the batch writes it only at its end. That warning is temporary and does not
    affect stored documents.
- **Temporary files carry proof of ownership.** Before writing a temporary file, a process creates and locks
  a small `<temp>.owner` file next to it, and holds that lock until the temporary file is gone. The operating
  system releases the lock if the process exits or crashes. `check(repair=True)` therefore:
  - removes a temporary file only when it can take that lock itself (the writer has gone);
  - leaves a temporary file alone when its lock is held, and lists it under `notes` ("in use");
  - leaves alone, and lists, temporary files with no `.owner` file (from LocalMind before this change, or
    another program). Delete those by hand once no LocalMind process is running;
  - never waits for a lock, never treats a file as abandoned because it is old, and keeps (and reports) a
    file whenever a lock check fails for an unexpected reason.
  - On Windows a killed process's lock is released shortly after it exits, not instantly; a repair in that
    moment reports the file as in use, and the next repair removes it.
  - Database and manifest repairs run normally while temporary files are being skipped.
- **Not supported:** vaults on network shares (SMB/NFS). SQLite's WAL mode needs a local filesystem.

## Deletion

Deletion takes two steps, so no single call can destroy data by accident:

1. `plan_delete(id)` lists what would be removed and returns a `confirm_token`. It deletes nothing.
2. `delete_document(id, confirm_token)` removes:
   - the database rows,
   - the full-text index entries,
   - `documents/<id>/`,
   - any copies in `originals/` that no other version uses.

The token becomes invalid if the document changes in between. **The original source file is never
touched.** The CLI and MCP layers (Phases 5–6) will put an explicit user confirmation in front of step 2.

## Network and cloud storage (not supported)

Keep the vault on a local disk. SQLite's WAL locking is unreliable on network filesystems, so LocalMind
refuses to open or restore a vault on a Windows network share (UNC path) or mapped network drive, or on a
Linux network filesystem (NFS, SMB/CIFS, SSHFS and similar). It also refuses any folder where SQLite
cannot use WAL mode.

Setting `LOCALMIND_ALLOW_NETWORK_STORAGE=1` turns the refusal into a warning on stderr. **This does not
make network storage supported.** If two computers or processes use such a vault, it can be corrupted
and data can be lost without any error. If you set it, use the vault from one process on one computer
at a time and keep backups on a local disk.

Limits of the detection: macOS network volumes are not detected, and cloud-sync folders (OneDrive,
iCloud Drive, Dropbox, Google Drive) are not detected anywhere. Do not keep a vault in them either.
## Backup, restore, export

- `backup(vault)` writes `backups/localmind-backup-<time>.lmvault.zip`. It contains:
  - a consistent database snapshot (SQLite online backup, safe while other clients write),
  - `config.toml`, `documents/`, `collections/`, and `originals/` (optional),
  - `manifest.json` with the SHA-256 of every file.
- `restore(archive, target)`:
  1. Verifies the manifest and every checksum. Every archive member's destination is checked, after
     following links, to stay inside the staging folder.
  2. Rejects absolute paths, `..`, drive letters, backslashes and symlinks.
  3. Unpacks into a staging folder.
  4. Opens it (running migrations if needed) and checks integrity.
  5. Only then moves it into place.

  An existing non-empty target is refused unless `overwrite=True`, and even then it is moved aside to
  `<name>.pre-restore-<time>`, never deleted.
- Backups are portable across Windows, Linux and macOS: no absolute paths are stored, apart from each
  document's recorded `source_path`, which is used only by `reprocess`.
- `export(vault, "markdown")` writes one Markdown file per document plus `index.md`.
  `export(vault, "json")` writes one JSON file with every collection, document, version and section.
  Neither needs LocalMind to read.

## Privacy

Vault operations (import, search, export, backup, restore, delete) make no network connections. A test
blocks all socket connections and runs every one of them.
