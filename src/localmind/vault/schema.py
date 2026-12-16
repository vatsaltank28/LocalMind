"""SQLite schema and migrations.

Strategy:
* ``meta.schema_version`` records the vault's schema version.
* On open, each pending migration runs in its own transaction, in order. Before the first one,
  vault.db is copied to backups/ with SQLite's online backup API.
* A vault whose schema is newer than this LocalMind release is refused, never downgraded.
* Migrations are append-only: once released, a migration is never edited.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from localmind.errors import LocalMindError

Migration = Callable[[sqlite3.Connection], None]

_V1 = """
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE collections (
    name        TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE TABLE documents (
    id              TEXT PRIMARY KEY,                -- 16 hex chars, random, stable across versions
    collection      TEXT NOT NULL REFERENCES collections(name),
    filename        TEXT NOT NULL,                   -- original file name (latest version)
    source_path     TEXT NOT NULL,                   -- absolute path when imported; may not exist elsewhere
    file_type       TEXT NOT NULL,
    current_version INTEGER NOT NULL,
    created_at      TEXT NOT NULL,                   -- UTC ISO-8601
    updated_at      TEXT NOT NULL
);
CREATE INDEX documents_collection ON documents(collection);
CREATE INDEX documents_source ON documents(collection, source_path);

CREATE TABLE versions (
    id                INTEGER PRIMARY KEY,
    document_id       TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version           INTEGER NOT NULL,
    sha256            TEXT NOT NULL,
    size_bytes        INTEGER NOT NULL,
    filename          TEXT NOT NULL,
    extractor         TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    methods           TEXT NOT NULL,                 -- JSON array
    status            TEXT NOT NULL CHECK (status IN ('ok', 'partial')),
    warnings          TEXT NOT NULL,                 -- JSON array
    metadata          TEXT NOT NULL,                 -- JSON object
    extracted_at      TEXT NOT NULL,
    imported_at       TEXT NOT NULL,
    extracted_path    TEXT NOT NULL,                 -- vault-relative, "/" separated
    original_copy     TEXT,                          -- vault-relative, when keep_originals
    UNIQUE (document_id, version)
);
CREATE INDEX versions_sha ON versions(sha256);

CREATE TABLE chunks (
    id          INTEGER PRIMARY KEY,
    version_id  INTEGER NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL,
    ord         INTEGER NOT NULL,                    -- position in the document
    kind        TEXT NOT NULL,
    text        TEXT NOT NULL,
    ref         TEXT NOT NULL,                       -- JSON SourceRef
    ref_label   TEXT NOT NULL,                       -- rendered citation, e.g. "p. 3"
    section     TEXT NOT NULL                        -- full Section JSON (rows, confidence, method)
);
CREATE INDEX chunks_version ON chunks(version_id, ord);

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text, ref_label,
    content = 'chunks', content_rowid = 'id',
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text, ref_label) VALUES (new.id, new.text, new.ref_label);
END;
CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text, ref_label) VALUES ('delete', old.id, old.text, old.ref_label);
END;
"""


def run_script(conn: sqlite3.Connection, script: str) -> None:
    """Execute a multi-statement script inside the caller's transaction.

    ``Connection.executescript`` would COMMIT first, breaking migration atomicity, so statements
    are split with ``sqlite3.complete_statement`` (which understands trigger bodies) and run one by one.
    """
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                conn.execute(buf)
            buf = ""
    if buf.strip():
        raise ValueError("incomplete SQL statement at end of migration script")


def _v1(conn: sqlite3.Connection) -> None:
    run_script(conn, _V1)


_V2 = """
CREATE TABLE embeddings (
    chunk_id INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    model    TEXT NOT NULL,                          -- embedding model name, e.g. BAAI/bge-small-en-v1.5
    dim      INTEGER NOT NULL,
    vector   BLOB NOT NULL,                          -- little-endian float32, L2-normalised
    PRIMARY KEY (chunk_id, model)
);
CREATE INDEX embeddings_model ON embeddings(model);
CREATE INDEX versions_imported ON versions(imported_at);
"""


def _v2(conn: sqlite3.Connection) -> None:
    """Optional semantic search: locally computed embeddings (Phase 4)."""
    run_script(conn, _V2)


# Append new migrations here; never edit a released one.
MIGRATIONS: list[Migration] = [_v1, _v2]


def latest_version() -> int:
    return len(MIGRATIONS)


def current_version(conn: sqlite3.Connection) -> int:
    has_meta = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
    if not has_meta:
        return 0
    row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    return int(row[0]) if row else 0


def migrate(conn: sqlite3.Connection, db_path: Path, backups_dir: Path) -> int:
    """Bring the database to the latest schema. Returns the number of migrations applied."""
    have = current_version(conn)
    want = latest_version()
    if have > want:
        raise LocalMindError(
            f"this vault uses schema version {have}, newer than this LocalMind supports ({want}); "
            "upgrade LocalMind to open it"
        )
    if have == want:
        return 0
    if have > 0:
        backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        target = sqlite3.connect(backups_dir / f"pre-migration-v{have}-to-v{want}-{stamp}.db")
        try:
            conn.backup(target)
        finally:
            target.close()
    for number in range(have + 1, want + 1):
        try:
            conn.execute("BEGIN IMMEDIATE")
            MIGRATIONS[number - 1](conn)
            conn.execute(
                "INSERT INTO meta(key, value) VALUES ('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(number),),
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    return want - have
