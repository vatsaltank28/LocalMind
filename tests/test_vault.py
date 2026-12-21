"""Phase 3 acceptance tests for the local knowledge vault."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path

import pytest

from localmind.engine import sha256_file
from localmind.errors import LocalMindError
from localmind.vault import Vault, backup, export, restore, verify_backup
from localmind.vault import schema as schema_mod

SRC = str(Path(__file__).resolve().parents[1] / "src")
CHILD_ENV = {"PYTHONPATH": SRC, "PATH": "", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}


def run_py(code: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run code in a brand-new Python process (a real restart, no shared state)."""
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code), *args], capture_output=True, text=True,
                          env=CHILD_ENV,
                          timeout=120)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "LocalMind"


@pytest.fixture
def vault(home: Path):
    v = Vault(home)
    yield v
    v.close()


# 1 ---------------------------------------------------------------- import + persist

def test_import_pdf_persists_everything(vault: Vault, sample_pdf: Path):
    r = vault.import_file(sample_pdf)
    assert r.action == "created" and r.extracted is True
    doc = vault.get_document(r.document.id)
    assert doc.collection == "default" and doc.file_type == "pdf"
    assert doc.sha256 == sha256_file(sample_pdf)
    assert any("Slow start doubles" in s.text and s.ref.page == 1 for s in doc.sections)
    d = vault.home / "documents" / doc.id
    assert "## [p. 1]" in (d / "extracted.md").read_text(encoding="utf-8")
    assert "TCP Congestion Control" in (d / "summary.md").read_text(encoding="utf-8")
    meta = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
    assert meta["document"]["sha256"] == doc.sha256 and meta["versions"][0]["version"] == 1
    assert (d / "versions" / "v1.md").is_file()
    assert (vault.home / "collections" / "default" / "collection.json").is_file()


# 2 ---------------------------------------------------------------- restart persistence

def test_data_survives_process_restart(home: Path, sample_pdf: Path):
    first = run_py("""
        import sys; from localmind.vault import Vault
        v = Vault(sys.argv[1]); r = v.import_file(sys.argv[2]); print(r.document.id); v.close()
    """, str(home), str(sample_pdf))
    assert first.returncode == 0, first.stderr
    doc_id = first.stdout.strip()
    second = run_py("""
        import sys; from localmind.vault import Vault
        v = Vault(sys.argv[1], create=False)
        hit = v.search("congestion window")[0]
        print(hit.document_id, hit.ref_label, hit.filename)
    """, str(home))
    assert second.returncode == 0, second.stderr
    assert second.stdout.split()[:3] == [doc_id, "p.", "1"]


# 3 + 12 ----------------------------------------------------------- search across documents, provenance

def test_search_across_documents_with_source_refs(vault: Vault, sample_pdf, sample_pptx, sample_xlsx, sample_docx):
    for f in (sample_pdf, sample_pptx, sample_xlsx, sample_docx):
        vault.import_file(f)
    pdf_hit = vault.search("OSPF Dijkstra")[0]
    assert pdf_hit.filename == "networking notes.pdf" and pdf_hit.ref.page == 2 and pdf_hit.ref_label == "p. 2"
    assert "[OSPF]" in pdf_hit.snippet
    slide = vault.search("revenue grew")[0]
    assert slide.ref.slide == 1 and slide.ref_label == "slide 1"
    cell = vault.search("laptops")[0]
    assert cell.ref.sheet == "Budget" and cell.ref_label == "Budget!A2:C3"
    para = vault.search("user interface")[0]
    assert para.ref.heading_path == ["Project Plan", "Scope"] and para.ref.paragraph_start
    assert {h.filename for h in vault.search("ocr")} >= {"plan.docx"}


def test_search_treats_operators_as_plain_words(vault: Vault, sample_md: Path):
    vault.import_file(sample_md)
    assert vault.search('installer OR "NEAR(" *') == []  # no syntax error, operators are literal words
    assert vault.search("Run the installer")
    with pytest.raises(LocalMindError):
        vault.search("   ...  ")


# 4 ---------------------------------------------------------------- collections

def test_collections_are_isolated(vault: Vault, sample_pdf: Path, sample_docx: Path):
    vault.create_collection("college", "Course notes")
    vault.create_collection("work")
    vault.import_file(sample_pdf, "college")
    vault.import_file(sample_docx, "work")
    assert {h.filename for h in vault.search("congestion", collection="college")} == {"networking notes.pdf"}
    assert vault.search("congestion", collection="work") == []
    assert vault.search("project", collection="college") == []
    counts = {c.name: c.document_count for c in vault.list_collections()}
    assert counts == {"college": 1, "default": 0, "work": 1}
    assert [d.filename for d in vault.list_documents("work")] == ["plan.docx"]
    with pytest.raises(LocalMindError, match="does not exist"):
        vault.import_file(sample_pdf, "missing")
    with pytest.raises(LocalMindError, match="invalid collection name"):
        vault.create_collection("../etc")


def test_same_file_in_two_collections_is_extracted_once(vault: Vault, sample_pdf: Path, monkeypatch):
    vault.create_collection("a")
    vault.create_collection("b")
    assert vault.import_file(sample_pdf, "a").extracted is True
    from localmind.extractors.pdf import PdfExtractor
    monkeypatch.setattr(PdfExtractor, "extract", lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-extracted")))
    r = vault.import_file(sample_pdf, "b")
    assert r.action == "created" and r.extracted is False  # persistent extraction cache reused


# 5 ---------------------------------------------------------------- unchanged import

def test_unchanged_document_is_not_duplicated(vault: Vault, sample_pdf: Path, tmp_path: Path, monkeypatch):
    first = vault.import_file(sample_pdf)
    from localmind.extractors.pdf import PdfExtractor
    monkeypatch.setattr(PdfExtractor, "extract", lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-extracted")))
    again = vault.import_file(sample_pdf)
    assert again.action == "unchanged" and again.extracted is False and again.document.id == first.document.id
    copy = tmp_path / "copy with new name.pdf"
    copy.write_bytes(sample_pdf.read_bytes())
    assert vault.import_file(copy).action == "unchanged"
    assert vault.status().documents == 1 and vault.status().versions == 1


def test_unchanged_after_restart_without_reextraction(home: Path, sample_pdf: Path):
    """Persistent dedup across application restarts (review item B)."""
    for expected in ("created", "unchanged"):
        out = run_py("""
            import sys; from localmind.vault import Vault
            v = Vault(sys.argv[1]); r = v.import_file(sys.argv[2]); print(r.action, r.extracted)
        """, str(home), str(sample_pdf))
        assert out.returncode == 0, out.stderr
        assert out.stdout.split()[0] == expected
    assert out.stdout.split()[1] == "False"


# 6 ---------------------------------------------------------------- versions

def test_modified_document_gets_new_version_old_kept(vault: Vault, sample_md: Path):
    v1 = vault.import_file(sample_md)
    sample_md.write_text("# Guide\n\nRewritten introduction about penguins.\n", encoding="utf-8")
    v2 = vault.import_file(sample_md)
    assert v2.action == "new_version" and v2.document.id == v1.document.id
    doc = vault.get_document(v1.document.id)
    assert doc.current_version == 2 and [v.version for v in doc.versions] == [1, 2]
    assert doc.versions[0].sha256 != doc.versions[1].sha256
    assert any("Run the installer" in s.text for s in vault.sections(doc.id, version=1))
    assert vault.search("penguins") and vault.search("installer") == []  # search uses the current version
    d = vault.home / "documents" / doc.id / "versions"
    assert "Run the installer" in (d / "v1.md").read_text(encoding="utf-8")
    assert "penguins" in (d / "v2.md").read_text(encoding="utf-8")


def test_explicit_reprocess_adds_version(vault: Vault, sample_csv: Path):
    r = vault.import_file(sample_csv)
    again = vault.reprocess(r.document.id)
    assert again.action == "new_version" and again.document.current_version == 2


# 7 ---------------------------------------------------------------- export

def test_export_markdown_and_json(vault: Vault, sample_pdf: Path, sample_md: Path, tmp_path: Path):
    vault.create_collection("notes")
    vault.import_file(sample_pdf)
    vault.import_file(sample_md, "notes")
    md = export(vault, "markdown", dest=tmp_path / "md")
    assert md.documents == 2
    index = (tmp_path / "md" / "index.md").read_text(encoding="utf-8")
    assert "networking notes.pdf" in index and "guide.md" in index
    files = sorted(p.relative_to(tmp_path / "md").as_posix() for p in (tmp_path / "md").rglob("*.md"))
    assert any(f.startswith("default/networking-notes--") for f in files)
    js = export(vault, "json", collection="notes", dest=tmp_path / "js")
    data = json.loads(Path(js.path).read_text(encoding="utf-8"))
    assert data["format"] == "localmind-export" and len(data["documents"]) == 1
    sections = data["documents"][0]["versions"][0]["sections"]
    assert sections[0]["ref"]["kind"] == "line"


# 8 + 9 ------------------------------------------------------------ backup / restore elsewhere

def test_backup_and_restore_to_another_directory(vault: Vault, sample_pdf, sample_docx, tmp_path: Path):
    vault.create_collection("college")
    a = vault.import_file(sample_pdf, "college").document.id
    vault.import_file(sample_docx)
    info = backup(vault, tmp_path / "vault.lmvault.zip")
    manifest = verify_backup(info.path)
    assert "vault.db" in manifest["files"] and f"documents/{a}/extracted.md" in manifest["files"]
    target = tmp_path / "other machine" / "Restored Vault"
    restore(info.path, target)
    with Vault(target, create=False) as restored:
        assert restored.status().documents == 2
        assert restored.status().vault_id == vault.status().vault_id
        hit = restored.search("congestion", collection="college")[0]
        assert hit.document_id == a and hit.ref_label == "p. 1"
        assert restored.check().ok
        # the restored vault keeps working: dedup still recognises the file
        assert restored.import_file(sample_pdf, "college").action == "unchanged"


def test_restore_refuses_non_empty_target_and_moves_aside_on_overwrite(vault: Vault, sample_md, tmp_path: Path):
    vault.import_file(sample_md)
    info = backup(vault, tmp_path / "b.lmvault.zip")
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("user data", encoding="utf-8")
    with pytest.raises(LocalMindError, match="not empty"):
        restore(info.path, target)
    restore(info.path, target, overwrite=True)
    aside = [p for p in tmp_path.iterdir() if p.name.startswith("target.pre-restore-")]
    assert len(aside) == 1 and (aside[0] / "keep.txt").read_text(encoding="utf-8") == "user data"


@pytest.mark.parametrize("attack", ["../evil.txt", "/abs.txt", "C:/win.txt", "documents\\..\\x"])
def test_restore_rejects_unsafe_archives(vault: Vault, tmp_path: Path, attack: str):
    info = backup(vault, tmp_path / "ok.lmvault.zip")
    bad = tmp_path / "bad.lmvault.zip"
    with zipfile.ZipFile(info.path) as src, zipfile.ZipFile(bad, "w") as dst:
        manifest = json.loads(src.read("manifest.json"))
        for item in src.infolist():
            if item.filename != "manifest.json":
                dst.writestr(item, src.read(item))
        manifest["files"][attack] = "0" * 64
        dst.writestr("manifest.json", json.dumps(manifest))
        dst.writestr(attack, b"x")
    with pytest.raises(LocalMindError):
        restore(bad, tmp_path / "victim")
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "victim").exists()


def test_restore_detects_damaged_backup(vault: Vault, sample_md, tmp_path: Path):
    vault.import_file(sample_md)
    info = backup(vault, tmp_path / "b.lmvault.zip")
    damaged = tmp_path / "damaged.lmvault.zip"
    with zipfile.ZipFile(info.path) as src, zipfile.ZipFile(damaged, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            dst.writestr(item, data + b"tampered" if item.filename.endswith("extracted.md") else data)
    with pytest.raises(LocalMindError, match="checksum mismatch"):
        restore(damaged, tmp_path / "x")


# 10 --------------------------------------------------------------- originals untouched

def test_originals_untouched_and_optional_copy(home: Path, sample_pdf: Path, tmp_path: Path):
    before = (sha256_file(sample_pdf), sample_pdf.stat().st_mtime_ns)
    with Vault(home) as v:
        r = v.import_file(sample_pdf)
        assert not any((home / "originals").iterdir())  # default: reference only, no copy
        plan = v.plan_delete(r.document.id)
        v.delete_document(r.document.id, plan.confirm_token)
    assert (sha256_file(sample_pdf), sample_pdf.stat().st_mtime_ns) == before and sample_pdf.exists()
    other = tmp_path / "KeepVault"
    other.mkdir()
    (other / "config.toml").write_text("keep_originals = true\n", encoding="utf-8")
    with Vault(other) as v:
        r = v.import_file(sample_pdf)
        copy = other / v.get_document(r.document.id).versions[0].original_copy
        assert sha256_file(copy) == before[0]


# 11 --------------------------------------------------------------- interrupted writes

CRASH_IN_TX = """
    import os, sys
    from localmind.vault import store
    from localmind.vault.store import Vault
    original = store.Vault._insert_version
    def crash(self, c, *a, **k):
        original(self, c, *a, **k)      # rows written inside the open transaction...
        os._exit(1)                     # ...then the process dies before COMMIT
    store.Vault._insert_version = crash
    Vault(sys.argv[1]).import_file(sys.argv[2])
"""

CRASH_AFTER_COMMIT = """
    import os, sys
    from localmind.vault.store import Vault
    Vault._write_document_files = lambda self, doc_id: os._exit(1)   # die after COMMIT, before files
    Vault(sys.argv[1]).import_file(sys.argv[2])
"""


def test_crash_inside_transaction_leaves_no_partial_document(home: Path, sample_pdf: Path):
    Vault(home).close()
    out = run_py(CRASH_IN_TX, str(home), str(sample_pdf))
    assert out.returncode == 1
    with Vault(home) as v:
        assert v.status().documents == 0 and v.status().sections == 0
        assert v.check().integrity == "ok"
        assert v.import_file(sample_pdf).action == "created"  # recovers cleanly


def test_crash_after_commit_is_repaired_from_database(home: Path, sample_pdf: Path):
    Vault(home).close()
    out = run_py(CRASH_AFTER_COMMIT, str(home), str(sample_pdf))
    assert out.returncode == 1
    with Vault(home) as v:
        assert v.status().documents == 1
        report = v.check()
        assert not report.ok and "missing generated files" in report.problems[0]
        fixed = v.check(repair=True)
        assert fixed.ok and fixed.repaired
        doc = v.list_documents()[0]
        assert (home / "documents" / doc.id / "extracted.md").is_file()
        assert v.search("congestion")


def test_check_removes_orphans_and_temp_files(vault: Vault, sample_md: Path):
    vault.import_file(sample_md)
    (vault.home / "documents" / "deadbeefdeadbeef").mkdir()
    legacy = vault.home / "documents" / ".tmp-abc.md"
    legacy.write_text("half", encoding="utf-8")
    report = vault.check(repair=True)
    assert report.ok and len(report.repaired) == 1  # the orphaned folder
    assert not (vault.home / "documents" / "deadbeefdeadbeef").exists()
    # A temporary file without an ownership record may belong to an older LocalMind still running: kept.
    assert legacy.exists() and any("no ownership record" in n for n in report.notes)


# concurrency -----------------------------------------------------

CONCURRENT = """
    import sys
    from localmind.vault import Vault
    v = Vault(sys.argv[1])
    for path in sys.argv[2:]:
        v.import_file(path)
    print(v.status().documents)
"""


def test_two_processes_share_one_vault(home: Path, sample_pdf, sample_docx, sample_pptx, sample_xlsx, sample_csv,
                                       sample_json):
    Vault(home).close()
    batch_a = [str(sample_pdf), str(sample_docx), str(sample_pptx), str(sample_csv)]
    batch_b = [str(sample_xlsx), str(sample_json), str(sample_pdf), str(sample_csv)]  # overlapping files
    env = CHILD_ENV
    results = run_concurrently(
        [[sys.executable, "-c", textwrap.dedent(CONCURRENT), str(home), *b] for b in (batch_a, batch_b)], env)
    with Vault(home) as v:
        assert v.status().documents == 6  # overlaps were deduplicated, nothing lost
        assert v.check().ok
        assert manifest_ids(home) == {d.id for d in v.list_documents("default")}
    assert results


def run_concurrently(commands: list[list[str]], env: dict[str, str], timeout: float = 180) -> list[str]:
    """Start every command at once and wait for all. On any failure, report each child's exit code and its full
    stdout and stderr (so a traceback is never cut short). Children still running are killed, never leaked."""
    procs = [subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for cmd in commands]
    outputs: list[tuple[int | None, str, str]] = []
    try:
        for p in procs:
            out, err = p.communicate(timeout=timeout)
            outputs.append((p.returncode, out, err))
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.communicate()
    if any(code != 0 for code, _, _ in outputs):
        report = "\n".join(f"--- child {i}: exit {code}\n[stdout]\n{out}\n[stderr]\n{err}"
                           for i, (code, out, err) in enumerate(outputs))
        pytest.fail(f"a concurrent child process failed:\n{report}", pytrace=False)
    return [out for _, out, _ in outputs]


def manifest_ids(home: Path, collection: str = "default") -> set[str]:
    data = json.loads((home / "collections" / collection / "collection.json").read_text(encoding="utf-8"))
    return {d["id"] for d in data["documents"]}


def test_concurrent_imports_leave_a_complete_manifest(home: Path, tmp_path: Path):
    """Four processes import distinct files into one collection at once. Every import must succeed and the final
    collection.json must list every document in the database: no writer may overwrite a newer manifest with an
    older one, and no Windows rename conflict may surface as an error."""
    Vault(home).close()
    workers, per_worker = 4, 6
    batches = []
    for w in range(workers):
        files = []
        for i in range(per_worker):
            f = tmp_path / "in" / f"w{w}-{i}.csv"
            f.parent.mkdir(exist_ok=True)
            f.write_text(f"worker,item\n{w},{i}\n", encoding="utf-8")
            files.append(str(f))
        batches.append(files)
    run_concurrently([[sys.executable, "-c", textwrap.dedent(CONCURRENT), str(home), *b] for b in batches],
                     CHILD_ENV)
    with Vault(home) as v:
        ids = {d.id for d in v.list_documents("default")}
        assert len(ids) == workers * per_worker
        assert manifest_ids(home) == ids
        assert v.check().ok


MANIFEST_HAMMER = """
    import sys
    from localmind.vault import Vault
    v = Vault(sys.argv[1])
    for _ in range(int(sys.argv[2])):
        v._write_collection_manifest("default")
        v.check()  # reads and compares the manifest while the other processes rewrite it
    v.close()
"""


def test_concurrent_manifest_writes_and_checks(home: Path, sample_csv, sample_json):
    """Several processes rewrite and verify one collection.json in a tight loop. Before the cross-process lock
    and the rename retry this raised PermissionError on Windows within a few hundred iterations."""
    with Vault(home) as v:
        v.import_file(sample_csv)
        v.import_file(sample_json)
        expected = {d.id for d in v.list_documents("default")}
    run_concurrently([[sys.executable, "-c", textwrap.dedent(MANIFEST_HAMMER), str(home), "60"]] * 3, CHILD_ENV)
    assert manifest_ids(home) == expected
    with Vault(home) as v:
        assert v.check().ok


HOLD_MANIFEST_LOCK = """
    import sys
    from pathlib import Path
    from localmind.tempfiles import exclusive_lock
    with exclusive_lock(Path(sys.argv[1])):
        print("locked", flush=True)
        sys.stdin.readline()  # the test kills the process here, with the lock held
"""


def test_crashed_lock_holder_does_not_block_the_vault(vault: Vault, sample_csv):
    """A process killed while holding the manifest lock must not leave the vault blocked: the operating system
    releases the lock with the process, so the next write proceeds."""
    from localmind.tempfiles import exclusive_lock

    holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(HOLD_MANIFEST_LOCK),
                               str(vault.layout.manifest_lock)], env=CHILD_ENV, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked", holder.stderr.read() if holder.stderr else ""
        with pytest.raises(TimeoutError), exclusive_lock(vault.layout.manifest_lock, timeout=0.2):
            pass  # held by the live process: a bounded wait, then a clear error
        holder.kill()
        holder.communicate(timeout=30)
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.communicate()
    vault.import_file(sample_csv)  # the dead holder's lock is gone
    assert manifest_ids(vault.home) == {d.id for d in vault.list_documents("default")}
    assert vault.check().ok


def test_replace_retries_only_transient_windows_permission_errors(tmp_path: Path, monkeypatch):
    from localmind.vault import layout

    monkeypatch.setattr(layout.time, "sleep", lambda s: None)
    calls: list[int] = []

    def flaky(failures: int, exc: type[OSError]):
        def fake(src, dst):
            calls.append(1)
            if len(calls) <= failures:
                raise exc("busy")
        return fake

    monkeypatch.setattr(layout.sys, "platform", "win32")
    monkeypatch.setattr(layout.os, "replace", flaky(3, PermissionError))
    layout.replace_with_retry(tmp_path / "a", tmp_path / "b")  # succeeds on the 4th attempt
    assert len(calls) == 4

    calls.clear()
    monkeypatch.setattr(layout.os, "replace", flaky(99, PermissionError))
    with pytest.raises(PermissionError):
        layout.replace_with_retry(tmp_path / "a", tmp_path / "b")
    assert len(calls) == layout.REPLACE_ATTEMPTS  # bounded

    calls.clear()
    monkeypatch.setattr(layout.os, "replace", flaky(99, FileNotFoundError))
    with pytest.raises(FileNotFoundError):
        layout.replace_with_retry(tmp_path / "a", tmp_path / "b")
    assert len(calls) == 1  # other errors are never retried

    calls.clear()
    monkeypatch.setattr(layout.sys, "platform", "linux")
    monkeypatch.setattr(layout.os, "replace", flaky(99, PermissionError))
    with pytest.raises(PermissionError):
        layout.replace_with_retry(tmp_path / "a", tmp_path / "b")
    assert len(calls) == 1  # POSIX renames do not fail this way: no retry


# migrations ------------------------------------------------------

def test_migration_upgrades_old_vault_with_backup(home: Path, sample_md: Path, monkeypatch):
    with Vault(home) as v:
        v.import_file(sample_md)

    def v2(conn: sqlite3.Connection) -> None:
        conn.execute("ALTER TABLE documents ADD COLUMN tags TEXT NOT NULL DEFAULT ''")

    before = schema_mod.latest_version()
    monkeypatch.setattr(schema_mod, "MIGRATIONS", [*schema_mod.MIGRATIONS, v2])
    with Vault(home) as v:
        assert v.status().schema_version == before + 1
        assert v.search("installer")  # data preserved
        cols = {r[1] for r in v._conn.execute("PRAGMA table_info(documents)")}
        assert "tags" in cols
    assert list((home / "backups").glob(f"pre-migration-v{before}-to-v{before + 1}-*.db"))


def test_newer_vault_is_refused(home: Path):
    Vault(home).close()
    conn = sqlite3.connect(home / "vault.db")
    conn.execute("UPDATE meta SET value='99' WHERE key='schema_version'")
    conn.commit()
    conn.close()
    with pytest.raises(LocalMindError, match="newer than this LocalMind supports"):
        Vault(home)


# deletion --------------------------------------------------------

def test_delete_requires_token_and_cleans_everything(vault: Vault, sample_pdf: Path, sample_md: Path):
    keep = vault.import_file(sample_md).document.id
    doc = vault.import_file(sample_pdf).document.id
    plan = vault.plan_delete(doc)
    assert plan.removes == [f"documents/{doc}/"] and vault.status().documents == 2  # plan deletes nothing
    with pytest.raises(LocalMindError, match="token"):
        vault.delete_document(doc, "wrong")
    vault.delete_document(doc, plan.confirm_token)
    assert vault.search("congestion") == [] and vault.search("installer")
    assert not (vault.home / "documents" / doc).exists()
    assert vault._conn.execute("SELECT COUNT(*) FROM chunks WHERE document_id=?", (doc,)).fetchone()[0] == 0
    assert vault.check().ok
    assert [d.id for d in vault.list_documents()] == [keep]


def test_delete_token_expires_when_document_changes(vault: Vault, sample_md: Path):
    doc = vault.import_file(sample_md).document.id
    token = vault.plan_delete(doc).confirm_token
    sample_md.write_text("# Changed\n", encoding="utf-8")
    vault.import_file(sample_md)
    with pytest.raises(LocalMindError, match="token"):
        vault.delete_document(doc, token)


# privacy ---------------------------------------------------------

def test_vault_operations_make_no_network_calls(home: Path, sample_pdf, sample_docx, tmp_path: Path, monkeypatch):
    def blocked(*_a, **_k):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    with Vault(home) as v:
        v.create_collection("c")
        doc = v.import_file(sample_pdf, "c").document.id
        v.import_file(sample_docx)
        v.search("congestion")
        export(v, "json", dest=tmp_path / "e")
        info = backup(v, tmp_path / "b.lmvault.zip")
        v.delete_document(doc, v.plan_delete(doc).confirm_token)
    restore(info.path, tmp_path / "r")


def test_fresh_vault_passes_its_own_check(tmp_path: Path):
    with Vault(tmp_path / "LM") as v:
        report = v.check()
    assert report.ok, report.problems
