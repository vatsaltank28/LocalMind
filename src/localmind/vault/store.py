"""The persistent knowledge vault.

Design rules:
* SQLite (WAL mode) is the single source of truth. Every Markdown/JSON file under documents/ and
  collections/ is derived from it and can be regenerated with ``check(repair=True)``.
* Each import is one ``BEGIN IMMEDIATE`` transaction: after a crash a document is either fully
  present or absent. Files are written after commit, atomically.
* Several processes may use one vault: WAL allows concurrent readers, writers queue on a busy
  timeout, and the duplicate check is repeated inside the write transaction.
* Original source files are only read. Deleting a document never touches the source.
* No network access happens anywhere in this module.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from localmind import __version__, tempfiles
from localmind.config import DEFAULT_CONFIG, Settings, load_settings, resolve_home
from localmind.engine import ExtractionCache, extract_file, resolve_extractor, sha256_file
from localmind.errors import LocalMindError
from localmind.models import ExtractionResult, FileInfo, Section, SourceRef
from localmind.tempfiles import owned_temp
from localmind.vault.fs import looks_foreign, name_rules, require_local_storage, source_key
from localmind.vault.layout import COLLECTION_RE, Layout, atomic_write_text
from localmind.vault.models import (
    CheckReport,
    CollectionInfo,
    DeletePlan,
    DocumentDetail,
    DocumentRecord,
    ImportResult,
    SearchHit,
    VaultStatus,
    VersionRecord,
)
from localmind.vault.schema import current_version, migrate

_TERM = re.compile(r"\w+", re.UNICODE)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    mode = str(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]).lower()
    if mode != "wal":
        conn.close()
        raise LocalMindError(
            f"this folder's filesystem does not support SQLite's WAL mode (it stayed in {mode!r} mode), so the "
            f"vault at {db_path.parent} would not be safe there. Keep the vault on a local disk."
        )
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


class Vault:
    """Open (and if needed create) the vault at ``home`` (default: $LOCALMIND_HOME or ~/LocalMind)."""

    def __init__(self, home: str | os.PathLike[str] | None = None, *, create: bool = True) -> None:
        self.home = resolve_home(home)
        self.layout = Layout(self.home)
        if not self.layout.db.exists() and not create:
            raise LocalMindError(f"no LocalMind vault at {self.home}")
        require_local_storage(self.home)
        self.layout.create()
        if not self.layout.config.exists():
            atomic_write_text(self.layout.config, DEFAULT_CONFIG)
        self.settings: Settings = load_settings(self.home)
        # Guards every use of the one SQLite connection (see _db). Reentrant so nested reads compose.
        self._lock = threading.RLock()
        self._db_depth = threading.local()  # how deeply this thread holds _lock via _db (lock-order check)
        # Taken before the cross-process file lock so threads of this process queue on it instead of polling.
        self._manifest_thread_lock = threading.Lock()
        self._deferred_manifests: set[str] | None = None  # set while inside batch()
        self._conn = connect(self.layout.db)
        migrate(self._conn, self.layout.db, self.layout.backups)
        self._init_meta()
        if not (self.layout.collections / self.settings.default_collection / "collection.json").exists():
            self._write_collection_manifest(self.settings.default_collection)
        self.cache = ExtractionCache(self.layout.cache)

    # ------------------------------------------------------------------ lifecycle

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Vault:
        return self

    @contextmanager
    def batch(self) -> Iterator[None]:
        """Import many files with each touched collection's manifest written once, at the end.

        A collection manifest lists every document in it, so rewriting it after each file makes a batch import
        quadratic. Inside ``batch()`` the rewrites are collected and done once on exit, also when the batch fails
        part-way. The database is unaffected: every file is still its own committed transaction. If the process
        is killed mid-batch, the manifest is stale until the next write; ``check()`` reports that and
        ``check(repair=True)`` regenerates it from the database.
        """
        if self._deferred_manifests is not None:  # nested: the outer batch writes them
            yield
            return
        self._deferred_manifests = set()
        try:
            yield
        finally:
            names, self._deferred_manifests = self._deferred_manifests, None
            for name in sorted(names):
                self._write_collection_manifest(name)

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """The connection, held exclusively by this thread for the block.

        Every statement runs under it, and every result is fully fetched before the block ends, so threads sharing
        one Vault never interleave statements or read each other's uncommitted rows. Reentrant: methods that need a
        consistent view across several statements hold it around all of them.

        Lock order: the manifest lock (``_manifest_lock``) may be taken first and ``_db`` inside it, never the
        reverse. ``_manifest_lock`` refuses to start while this thread is inside ``_db``.
        """
        with self._lock:
            self._db_depth.n = getattr(self._db_depth, "n", 0) + 1
            try:
                yield self._conn
            finally:
                self._db_depth.n -= 1

    def _one(self, sql: str, params: Any = ()) -> sqlite3.Row | None:
        with self._db() as c:
            row: sqlite3.Row | None = c.execute(sql, params).fetchone()
            return row

    def _all(self, sql: str, params: Any = ()) -> list[sqlite3.Row]:
        with self._db() as c:
            return c.execute(sql, params).fetchall()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
            except BaseException:
                c.execute("ROLLBACK")
                raise
            try:
                c.execute("COMMIT")
            except BaseException:
                # A failed COMMIT leaves the transaction open; every later statement would silently join it.
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise

    def _init_meta(self) -> None:
        with self._tx() as c:
            for key, value in (("vault_id", secrets.token_hex(8)), ("secret", secrets.token_hex(32)),
                               ("created_at", _now()), ("created_by", f"localmind {__version__}")):
                c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES (?, ?)", (key, value))
            c.execute("INSERT OR IGNORE INTO collections(name, description, created_at) VALUES (?, ?, ?)",
                      (self.settings.default_collection, "Default collection", _now()))

    def _meta(self, key: str) -> str:
        return str(self._all("SELECT value FROM meta WHERE key=?", (key,))[0][0])  # written by _init_meta

    # ------------------------------------------------------------------ collections

    def create_collection(self, name: str, description: str = "") -> CollectionInfo:
        if not COLLECTION_RE.match(name):
            raise LocalMindError(
                f"invalid collection name {name!r}: use 1-63 lowercase letters, digits, '-' or '_'"
            )
        with self._tx() as c:
            if c.execute("SELECT 1 FROM collections WHERE name=?", (name,)).fetchone():
                raise LocalMindError(f"collection {name!r} already exists")
            c.execute("INSERT INTO collections(name, description, created_at) VALUES (?, ?, ?)",
                      (name, description, _now()))
        self._write_collection_manifest(name)
        return next(ci for ci in self.list_collections() if ci.name == name)

    def list_collections(self) -> list[CollectionInfo]:
        rows = self._all(
            "SELECT c.name, c.description, c.created_at, COUNT(d.id) AS n FROM collections c "
            "LEFT JOIN documents d ON d.collection = c.name GROUP BY c.name ORDER BY c.name"
        )
        return [CollectionInfo(name=r["name"], description=r["description"], created_at=r["created_at"],
                               document_count=r["n"]) for r in rows]

    def _require_collection(self, name: str) -> None:
        if not self._one("SELECT 1 FROM collections WHERE name=?", (name,)):
            raise LocalMindError(f"collection {name!r} does not exist; create it first")

    # ------------------------------------------------------------------ import

    def import_file(self, path: str | os.PathLike[str], collection: str | None = None, *,
                    reprocess: bool = False) -> ImportResult:
        """Extract a file and store it permanently.

        * Same bytes already stored in this collection: nothing is extracted or written ("unchanged").
        * Same source path but different bytes, or ``reprocess=True``: a new version is added; earlier
          versions stay in the vault.
        * Otherwise a new document is created.
        """
        collection = collection or self.settings.default_collection
        self._require_collection(collection)
        source = Path(path).expanduser()
        if not source.is_file():
            raise LocalMindError(f"file not found: {source}")
        source = source.resolve()
        resolve_extractor(source)  # fail fast on unsupported types
        sha = sha256_file(source)

        same_bytes = self._find_current_by_sha(collection, sha)
        if same_bytes is not None and not reprocess:
            return ImportResult(action="unchanged", extracted=False, document=self._record(same_bytes),
                                reason="identical content (same SHA-256) is already in this collection")
        target_id = same_bytes or self._find_by_source(collection, str(source))

        limits = self.settings.limits
        result = extract_file(source, limits=limits, cache=self.cache, reprocess=reprocess)
        if result.source.sha256 != sha:
            raise LocalMindError(f"{source.name} changed while it was being imported; try again")

        original_copy = self._copy_original(source, sha) if self.settings.keep_originals else None
        now = _now()
        with self._tx() as c:
            # Re-check inside the write lock: another process may have imported the same file meanwhile.
            raced = self._find_current_by_sha(collection, sha)
            if raced is not None and not reprocess:
                doc_id, action, reason = raced, "unchanged", "imported concurrently by another client"
            else:
                if target_id is None:
                    doc_id, action, version = secrets.token_hex(8), "created", 1
                    reason = "new document"
                    c.execute(
                        "INSERT INTO documents(id, collection, filename, source_path, file_type, current_version,"
                        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                        (doc_id, collection, source.name, str(source), result.source.file_type, now, now),
                    )
                else:
                    doc_id, action = target_id, "new_version"
                    reason = "reprocessed on request" if reprocess else "the file changed since the last import"
                    row = c.execute("SELECT MAX(version) FROM versions WHERE document_id=?", (doc_id,)).fetchone()
                    version = int(row[0]) + 1
                    c.execute(
                        "UPDATE documents SET filename=?, source_path=?, file_type=?, current_version=?, updated_at=?"
                        " WHERE id=?",
                        (source.name, str(source), result.source.file_type, version, now, doc_id),
                    )
                self._insert_version(c, doc_id, version, result, now, original_copy)
        if action != "unchanged":
            self._write_document_files(doc_id)
            self._write_collection_manifest(collection)
        return ImportResult(action=action, reason=reason, extracted=not result.from_cache,  # type: ignore[arg-type]
                            document=self._record(doc_id))

    def reprocess(self, document_id: str) -> ImportResult:
        """Re-extract a document from its recorded source path, adding a new version."""
        doc = self._record(document_id)
        if not Path(doc.source_path).is_file():
            if looks_foreign(doc.source_path):
                raise LocalMindError(
                    f"{doc.source_path} is a path from another operating system (this vault was restored here); "
                    "import the file again from its location on this computer: it is recognised by its content "
                    "and no duplicate is created"
                )
            raise LocalMindError(
                f"the source file is no longer at {doc.source_path}; import it again from its new location"
            )
        return self.import_file(doc.source_path, doc.collection, reprocess=True)

    def _insert_version(self, c: sqlite3.Connection, doc_id: str, version: int, result: ExtractionResult,
                        now: str, original_copy: str | None) -> None:
        cur = c.execute(
            "INSERT INTO versions(document_id, version, sha256, size_bytes, filename, extractor, extractor_version,"
            " methods, status, warnings, metadata, extracted_at, imported_at, extracted_path, original_copy)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (doc_id, version, result.source.sha256, result.source.size_bytes, result.source.filename,
             result.extractor, result.extractor_version, json.dumps(result.methods), result.status,
             json.dumps(result.warnings, ensure_ascii=False), json.dumps(result.metadata, ensure_ascii=False),
             result.extracted_at.isoformat(timespec="seconds"), now,
             f"documents/{doc_id}/versions/v{version}.md", original_copy),
        )
        version_id = cur.lastrowid
        c.executemany(
            "INSERT INTO chunks(version_id, document_id, ord, kind, text, ref, ref_label, section)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(version_id, doc_id, i, s.kind, s.text, s.ref.model_dump_json(), s.ref.label(), s.model_dump_json())
             for i, s in enumerate(result.sections)],
        )

    def _copy_original(self, source: Path, sha: str) -> str:
        """Content-addressed copy: identical files are stored once."""
        dest = self.layout.originals / sha[:2] / f"{sha}{source.suffix.lower()}"
        if not dest.exists():
            with owned_temp(dest.parent) as tmp:  # repair can tell it is in use
                shutil.copyfile(source, tmp)
                os.replace(tmp, dest)
        return self.layout.rel(dest)

    def _find_current_by_sha(self, collection: str, sha: str) -> str | None:
        row = self._one(
            "SELECT d.id FROM documents d JOIN versions v ON v.document_id=d.id AND v.version=d.current_version"
            " WHERE d.collection=? AND v.sha256=?", (collection, sha))
        return str(row[0]) if row else None

    def _find_by_source(self, collection: str, source_path: str) -> str | None:
        """The document last imported from this file, matching paths the way its filesystem compares names."""
        row = self._one("SELECT id FROM documents WHERE collection=? AND source_path=?", (collection, source_path))
        if row:
            return str(row[0])
        rules = name_rules(Path(source_path))
        if not (rules.case_insensitive or rules.normalization_insensitive):
            return None
        key = source_key(source_path, rules)
        for doc_id, stored in self._all(
                "SELECT id, source_path FROM documents WHERE collection=? ORDER BY updated_at DESC", (collection,)):
            if source_key(str(stored), rules) == key:
                return str(doc_id)
        return None

    # ------------------------------------------------------------------ reading

    # One statement builds every record: the counts are correlated subqueries answered from the
    # chunks_version and versions indexes, so a listing costs one query, not one per document.
    _RECORD_SQL = (
        "SELECT d.*, v.sha256, v.status, (SELECT COUNT(*) FROM chunks ch WHERE ch.version_id=v.id) AS n,"
        " (SELECT COUNT(*) FROM versions vv WHERE vv.document_id=d.id) AS vc"
        " FROM documents d LEFT JOIN versions v ON v.document_id=d.id AND v.version=d.current_version"
    )  # LEFT JOIN: a document whose current version is missing is reported, never silently left out

    def _record(self, doc_id: str) -> DocumentRecord:
        row = self._one(self._RECORD_SQL + " WHERE d.id=?", (doc_id,))
        if row is None:
            raise LocalMindError(f"no document with id {doc_id!r}")
        return self._to_record(row)

    @staticmethod
    def _to_record(row: sqlite3.Row) -> DocumentRecord:
        if row["sha256"] is None:
            raise LocalMindError(f"document {row['id']!r} has no current version; run localmind check")
        return DocumentRecord(id=row["id"], collection=row["collection"], filename=row["filename"],
                              source_path=row["source_path"], file_type=row["file_type"],
                              current_version=row["current_version"], created_at=row["created_at"],
                              updated_at=row["updated_at"], sha256=row["sha256"], status=row["status"],
                              section_count=row["n"], version_count=row["vc"])

    def list_documents(self, collection: str | None = None) -> list[DocumentRecord]:
        order = " ORDER BY d.updated_at DESC, d.id"
        with self._db():  # existence check and listing see the same state
            if collection:
                self._require_collection(collection)
                rows = self._all(self._RECORD_SQL + " WHERE d.collection=?" + order, (collection,))
            else:
                rows = self._all(self._RECORD_SQL + order)
        return [self._to_record(r) for r in rows]

    def _versions(self, doc_id: str) -> list[VersionRecord]:
        rows = self._all("SELECT * FROM versions WHERE document_id=? ORDER BY version", (doc_id,))
        return [VersionRecord(version=r["version"], sha256=r["sha256"], size_bytes=r["size_bytes"],
                              filename=r["filename"], extractor=r["extractor"],
                              extractor_version=r["extractor_version"], methods=json.loads(r["methods"]),
                              status=r["status"], warnings=json.loads(r["warnings"]),
                              metadata=json.loads(r["metadata"]), extracted_at=r["extracted_at"],
                              imported_at=r["imported_at"], extracted_path=r["extracted_path"],
                              original_copy=r["original_copy"]) for r in rows]

    def sections(self, doc_id: str, version: int | None = None) -> list[Section]:
        with self._db():  # record, sections and the existence check see the same state
            doc = self._record(doc_id)
            v = version or doc.current_version
            rows = self._all(
                "SELECT c.section FROM chunks c JOIN versions v ON v.id=c.version_id"
                " WHERE v.document_id=? AND v.version=? ORDER BY c.ord", (doc_id, v))
            if not rows and not self._one("SELECT 1 FROM versions WHERE document_id=? AND version=?", (doc_id, v)):
                raise LocalMindError(f"document {doc_id} has no version {v}")
        return [Section.model_validate_json(r[0]) for r in rows]

    def get_document(self, doc_id: str, version: int | None = None) -> DocumentDetail:
        with self._db():
            record = self._record(doc_id)
            return DocumentDetail(**record.model_dump(), versions=self._versions(doc_id),
                                  sections=self.sections(doc_id, version))

    def as_extraction(self, doc_id: str, version: int | None = None) -> ExtractionResult:
        with self._db():
            return self._as_extraction(doc_id, version)

    def _as_extraction(self, doc_id: str, version: int | None) -> ExtractionResult:
        doc = self._record(doc_id)
        v = next(x for x in self._versions(doc_id) if x.version == (version or doc.current_version))
        return ExtractionResult(
            source=FileInfo(path=doc.source_path, filename=v.filename, sha256=v.sha256, size_bytes=v.size_bytes,
                            file_type=doc.file_type, extension=Path(v.filename).suffix.lower()),
            extractor=v.extractor, extractor_version=v.extractor_version, methods=v.methods, status=v.status,
            sections=self.sections(doc_id, v.version), metadata=v.metadata, warnings=v.warnings,
            extracted_at=datetime.fromisoformat(v.extracted_at),
        )

    # ------------------------------------------------------------------ search (Phase 3: keyword, current versions)

    def search(self, query: str, *, collection: str | None = None, document_id: str | None = None,
               limit: int = 10, offset: int = 0) -> list[SearchHit]:
        """Full-text search over the current version of each document. All query words must match.

        Query text is treated as plain words: FTS5 operators in it have no effect.
        """
        terms = _TERM.findall(query)
        if not terms:
            raise LocalMindError("the search query has no words to search for")
        match = " ".join('"' + t.replace('"', '""') + '"' for t in terms)
        sql = ["SELECT c.document_id, d.collection, d.filename, v.version, c.ref, c.ref_label, c.kind,",
               " snippet(chunks_fts, 0, '[', ']', '…', 20) AS snip, bm25(chunks_fts) AS rank",
               " FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid",
               " JOIN versions v ON v.id = c.version_id",
               " JOIN documents d ON d.id = c.document_id AND d.current_version = v.version",
               " WHERE chunks_fts MATCH ?"]
        params: list[Any] = [match]
        if collection:
            self._require_collection(collection)
            sql.append(" AND d.collection = ?")
            params.append(collection)
        if document_id:
            sql.append(" AND d.id = ?")
            params.append(document_id)
        sql.append(" ORDER BY rank LIMIT ? OFFSET ?")
        params += [max(1, min(limit, 1000)), max(0, offset)]
        rows = self._all("".join(sql), params)
        return [SearchHit(document_id=r["document_id"], collection=r["collection"], filename=r["filename"],
                          version=r["version"], ref=SourceRef.model_validate_json(r["ref"]), ref_label=r["ref_label"],
                          kind=r["kind"], snippet=r["snip"], score=round(-float(r["rank"]), 4)) for r in rows]

    # ------------------------------------------------------------------ deletion (two-step)

    def _token(self, doc: DocumentRecord) -> str:
        msg = f"{doc.id}:{doc.current_version}:{doc.updated_at}".encode()
        return hmac.new(bytes.fromhex(self._meta("secret")), msg, hashlib.sha256).hexdigest()[:16]

    def plan_delete(self, doc_id: str) -> DeletePlan:
        """Step 1: describe what would be deleted and issue a confirmation token. Deletes nothing."""
        with self._db():  # the plan and its token describe one state of the document
            doc = self._record(doc_id)
            removes = [f"documents/{doc_id}/"] + [
                v.original_copy for v in self._versions(doc_id)
                if v.original_copy and self._original_refcount(v.sha256) <= 1]
            return DeletePlan(document_id=doc_id, filename=doc.filename, collection=doc.collection,
                              versions=doc.version_count, removes=removes, confirm_token=self._token(doc))

    def delete_document(self, doc_id: str, confirm_token: str) -> DeletePlan:
        """Step 2: delete the document, its versions, index entries and generated files.

        The token from ``plan_delete`` is required and becomes invalid if the document changes.
        """
        plan = self.plan_delete(doc_id)
        if not hmac.compare_digest(plan.confirm_token, confirm_token):
            raise LocalMindError("confirmation token does not match; call plan_delete again and confirm")
        originals = [rel for v in self._versions(doc_id) if (rel := v.original_copy)]
        with self._tx() as c:
            c.execute("DELETE FROM documents WHERE id=?", (doc_id,))
        doc_dir = self.layout.document_dir(doc_id)
        if doc_dir.resolve().is_relative_to(self.layout.documents.resolve()) and doc_dir.exists():
            shutil.rmtree(doc_dir)
        for rel in originals:
            sha = Path(rel).name.split(".")[0]
            if self._original_refcount(sha) == 0:
                self.layout.abs(rel).unlink(missing_ok=True)
        self._write_collection_manifest(plan.collection)
        return plan

    def _original_refcount(self, sha: str) -> int:
        rows = self._all("SELECT COUNT(*) FROM versions WHERE sha256=? AND original_copy IS NOT NULL", (sha,))
        return int(rows[0][0])

    # ------------------------------------------------------------------ derived files

    def _write_document_files(self, doc_id: str) -> None:
        record = self._record(doc_id)
        d = self.layout.document_dir(doc_id)
        for v in self._versions(doc_id):
            path = self.layout.abs(v.extracted_path)
            if not path.exists():
                atomic_write_text(path, self.as_extraction(doc_id, v.version).to_markdown())
        current = self.as_extraction(doc_id)
        atomic_write_text(d / "extracted.md", current.to_markdown())
        atomic_write_text(d / "summary.md", _outline(record, current))
        meta = {"document": record.model_dump(), "versions": [v.model_dump() for v in self._versions(doc_id)]}
        atomic_write_text(d / "metadata.json", json.dumps(meta, indent=2, ensure_ascii=False) + "\n")

    def _manifest_payload(self, name: str) -> dict[str, Any] | None:
        """The collection manifest as it should be now, built from the database. Used both to write the file and
        to check it, so the two can never drift apart. None if the collection does not exist."""
        with self._db():  # collection info and document list from the same state
            info = next((ci for ci in self.list_collections() if ci.name == name), None)
            if info is None:
                return None
            listed = self.list_documents(name)
        docs = [{"id": d.id, "filename": d.filename, "file_type": d.file_type, "current_version": d.current_version,
                 "path": f"documents/{d.id}/extracted.md"} for d in listed]
        return {"collection": info.model_dump(), "documents": docs}

    def _write_collection_manifest(self, name: str, *, immediate: bool = False) -> None:
        """Write a collection's manifest, or inside ``batch()`` defer it to the end (``immediate`` never defers)."""
        if self._deferred_manifests is not None and not immediate:
            self._deferred_manifests.add(name)
            return
        with self._manifest_lock():
            self._write_manifest_locked(name)

    @contextmanager
    def _manifest_lock(self) -> Iterator[None]:
        """Serialise manifest reads/writes across processes (and threads of this one).

        The manifest is built from the database *after* the lock is taken, so whoever writes last writes the
        newest committed state: a slower process can no longer overwrite a newer manifest with an older one.
        Never taken inside ``_tx()`` and never held while waiting for the database write lock, so the two locks
        cannot deadlock. Not re-entrant: callers holding it use ``_write_manifest_locked``.

        Lock order: this lock first, then ``_db`` inside it. Taking it while this thread holds ``_db`` could deadlock
        against a thread that holds this lock and waits for ``_db``, so that is refused outright.
        """
        if getattr(self._db_depth, "n", 0):
            raise RuntimeError("internal lock-order error: the manifest lock was requested while holding the "
                               "database lock")
        with self._manifest_thread_lock, tempfiles.exclusive_lock(self.layout.manifest_lock):
            yield

    def _write_manifest_locked(self, name: str) -> None:
        payload = self._manifest_payload(name)
        if payload is None:
            return
        atomic_write_text(self.layout.collections / name / "collection.json",
                          json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

    def _manifest_is_current(self, name: str, manifest: Path) -> bool:
        """True if the manifest file holds exactly what would be written now (every field, every document)."""
        try:
            on_disk = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False  # unreadable counts as stale
        return bool(on_disk == self._manifest_payload(name))

    # ------------------------------------------------------------------ status & integrity

    def status(self) -> VaultStatus:
        with self._db() as c:  # all counts from the same state
            one = lambda sql: int(c.execute(sql).fetchone()[0])  # noqa: E731
            return VaultStatus(home=str(self.home), schema_version=current_version(c),
                               vault_id=self._meta("vault_id"), documents=one("SELECT COUNT(*) FROM documents"),
                               versions=one("SELECT COUNT(*) FROM versions"),
                               sections=one("SELECT COUNT(*) FROM chunks"),
                               collections=one("SELECT COUNT(*) FROM collections"),
                               db_bytes=self.layout.db.stat().st_size, keep_originals=self.settings.keep_originals)

    def check(self, repair: bool = False) -> CheckReport:
        """Verify database integrity, the full-text index and derived files; optionally repair files."""
        problems: list[str] = []
        repaired: list[str] = []
        notes: list[str] = []
        integrity = str(self._all("PRAGMA integrity_check")[0][0])
        if integrity != "ok":
            problems.append(f"database integrity check failed: {integrity}")
        try:
            with self._db() as c:
                c.execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES ('integrity-check', 1)")
        except sqlite3.DatabaseError as exc:
            problems.append(f"full-text index is inconsistent: {exc}")
            if repair:
                with self._tx() as c:
                    c.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
                repaired.append("rebuilt the full-text index")
        known = {r[0] for r in self._all("SELECT id FROM documents")}
        for doc_id in sorted(known):
            d = self.layout.document_dir(doc_id)
            missing = [n for n in ("extracted.md", "summary.md", "metadata.json") if not (d / n).is_file()]
            missing += [v.extracted_path for v in self._versions(doc_id)
                        if not self.layout.abs(v.extracted_path).is_file()]
            if missing:
                problems.append(f"document {doc_id}: missing generated files {missing}")
                if repair:
                    self._write_document_files(doc_id)
                    repaired.append(f"regenerated files for document {doc_id}")
        if self.layout.documents.exists():
            for child in self.layout.documents.iterdir():
                if child.is_dir() and child.name not in known:
                    problems.append(f"orphaned folder documents/{child.name} (no database record)")
                    if repair:
                        shutil.rmtree(child)
                        repaired.append(f"removed orphaned folder documents/{child.name}")
        # Temporary files: only those whose owner has provably gone are removed (see localmind.tempfiles).
        # Cache files named tmp*.tmp come from versions before ownership records; they are reported, not removed.
        temps = tempfiles.scan([self.home], repair, legacy_patterns=("tmp*.tmp",))
        for p in temps.abandoned:
            problems.append(f"leftover temporary file {self.layout.rel(p)}")
            if repair:
                repaired.append(f"removed {self.layout.rel(p)}")
        notes += [f"temporary file {self.layout.rel(p)} is in use by another LocalMind process; left alone"
                  for p in temps.in_use]
        notes += [f"temporary file {self.layout.rel(p)} has no ownership record (older version?); left alone."
                  " Delete it by hand once no LocalMind process is running." for p in temps.unowned]
        notes += [f"temporary file {self.layout.rel(p)} left alone: {why}" for p, why in temps.errors]
        for name in (ci.name for ci in self.list_collections()):
            manifest = self.layout.collections / name / "collection.json"
            with self._manifest_lock():  # no other process is mid-write while it is compared or regenerated
                if not manifest.is_file():
                    problem = f"collection {name}: missing collection.json"
                elif not self._manifest_is_current(name, manifest):
                    problem = f"collection {name}: collection.json does not match the database (stale)"
                else:
                    continue
                problems.append(problem)
                if repair:
                    self._write_manifest_locked(name)  # written now, even inside batch()
                    repaired.append(f"regenerated collections/{name}/collection.json")
        remaining = problems if not repair else [p for p in problems if "integrity check failed" in p]
        if repair:
            gone = {f"removed {self.layout.rel(p)}" for p, _ in temps.errors}  # a failed removal is not repaired
            repaired = [r for r in repaired if r not in gone]
            remaining += [f"leftover temporary file {self.layout.rel(p)}" for p, _ in temps.errors
                          if p in temps.abandoned]
        return CheckReport(ok=not remaining, integrity=integrity, problems=problems, repaired=repaired, notes=notes)


def _outline(record: DocumentRecord, result: ExtractionResult) -> str:
    """A deterministic overview (no AI): structure, counts, warnings and the opening text."""
    lines = [f"# Overview: {record.filename}", "",
             "_Automatic outline generated by LocalMind without AI. The complete extraction is in extracted.md._", "",
             f"- Document ID: `{record.id}` · Collection: {record.collection} · Version: {record.current_version}",
             f"- Type: {record.file_type} · Sections: {len(result.sections)} · Status: {result.status}"]
    for key in ("page_count", "slide_count", "sheet_names", "row_count", "line_count", "title", "pdf_title"):
        if result.metadata.get(key) not in (None, ""):
            lines.append(f"- {key}: {result.metadata[key]}")
    if result.warnings:
        lines += ["", "## Warnings", ""] + [f"- {w}" for w in result.warnings]
    headings = [s for s in result.sections if s.kind == "heading"]
    if headings:
        lines += ["", "## Structure", ""] + [f"- {h.text} ({h.ref.label()})" for h in headings[:60]]
        if len(headings) > 60:
            lines.append(f"- … {len(headings) - 60} more headings in extracted.md")
    first = next((s for s in result.sections if s.kind in ("text", "ocr") and s.text.strip()), None)
    if first is not None:
        opening = first.text.strip()
        cut = len(opening) > 600
        lines += ["", f"## Opening text ({first.ref.label()})", "", opening[:600] + (" …" if cut else "")]
    return "\n".join(lines) + "\n"
