"""Phase 8.2.2: filesystem and vault portability (source identity, restore safety, network storage)."""

from __future__ import annotations

import os
import sqlite3
import sys
import unicodedata
from contextlib import closing
from pathlib import Path

import pytest

from localmind.errors import LocalMindError
from localmind.vault import Vault, backup, fs, restore
from localmind.vault import portable as portable_mod
from localmind.vault.fs import NameRules, looks_foreign, name_rules, source_key

NFC_NAME = unicodedata.normalize("NFC", "résumé.md")
NFD_NAME = unicodedata.normalize("NFD", "résumé.md")


@pytest.fixture
def vault(tmp_path: Path):
    v = Vault(tmp_path / "LocalMind")
    yield v
    v.close()


# ------------------------------------------------------------------------------------------ comparison keys

def test_source_key_follows_the_filesystem_rules():
    both = NameRules(case_insensitive=True, normalization_insensitive=True)
    none = NameRules(case_insensitive=False, normalization_insensitive=False)
    case_only = NameRules(case_insensitive=True, normalization_insensitive=False)
    a, b = f"/Users/Asha/Docs/{NFC_NAME}", f"/users/asha/DOCS/{NFD_NAME.upper()}"
    assert source_key(a, both) == source_key(b, both)
    assert source_key(a, none) != source_key("/users/asha/docs/" + NFC_NAME, none)  # ext4: case matters
    assert source_key(f"/d/{NFC_NAME}", case_only) != source_key(f"/d/{NFD_NAME}", case_only)  # NTFS
    assert source_key("/d/Notes.MD", case_only) == source_key("/d/notes.md", case_only)
    assert source_key(a, both) != source_key("/Users/Asha/Docs/resume.md", both)  # accents are not dropped


def test_name_rules_probe_matches_the_real_filesystem(tmp_path: Path):
    f = tmp_path / "Probe.md"
    f.write_text("x", encoding="utf-8")
    rules = name_rules(f)
    assert rules.case_insensitive == (tmp_path / "PROBE.md").exists()


@pytest.mark.parametrize(("path", "win", "posix"), [
    ("C:\\Users\\a\\x.md", False, True), ("D:/notes/x.md", False, True), ("\\\\server\\share\\x", False, True),
    ("/home/a/x.md", True, False), ("relative/x.md", False, False),
])
def test_looks_foreign(path: str, win: bool, posix: bool):
    assert looks_foreign(path) == (win if sys.platform == "win32" else posix)


# ------------------------------------------------------------------------------------------ document identity

def _case_insensitive(folder: Path) -> bool:
    probe = folder / "CaseProbe.tmp"
    probe.write_text("x", encoding="utf-8")
    try:
        return (folder / "caseprobe.tmp").exists()
    finally:
        probe.unlink()


def test_case_variant_reimport_of_changed_file_is_a_new_version(vault: Vault, tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    if not _case_insensitive(src):
        pytest.skip("this filesystem is case-sensitive")
    f = src / "Notes.md"
    f.write_text("# Notes\n\nfirst draft\n", encoding="utf-8")
    first = vault.import_file(f)
    f.write_text("# Notes\n\nsecond draft\n", encoding="utf-8")
    second = vault.import_file(src.parent / "SRC" / "NOTES.md")
    assert second.action == "new_version" and second.document.id == first.document.id
    assert len(vault.list_documents()) == 1


def test_case_variant_match_with_a_differently_spelled_stored_path(vault: Vault, tmp_path: Path):
    """macOS keeps the spelling the user typed; a stored path that differs only in case is the same file."""
    src = tmp_path / "src"
    src.mkdir()
    if not _case_insensitive(src):
        pytest.skip("this filesystem is case-sensitive")
    f = src / "Report.md"
    f.write_text("# Report\n\nv1\n", encoding="utf-8")
    doc = vault.import_file(f).document
    with closing(sqlite3.connect(vault.layout.db)) as c:  # what a macOS import of ~/src/report.md would have stored
        c.execute("UPDATE documents SET source_path=? WHERE id=?", (str(f).swapcase(), doc.id))
        c.commit()
    f.write_text("# Report\n\nv2\n", encoding="utf-8")
    again = vault.import_file(f)
    assert again.action == "new_version" and again.document.id == doc.id
    assert again.document.source_path == str(f.resolve())  # the current spelling is recorded


def test_different_case_files_stay_distinct_on_case_sensitive_filesystems(vault: Vault, tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    if _case_insensitive(src):
        pytest.skip("this filesystem is case-insensitive")
    (src / "a.md").write_text("# lower\n\nalpha\n", encoding="utf-8")
    (src / "A.md").write_text("# upper\n\nbeta\n", encoding="utf-8")
    ids = {vault.import_file(src / "a.md").document.id, vault.import_file(src / "A.md").document.id}
    assert len(ids) == 2
    (src / "A.md").write_text("# upper\n\nbeta changed\n", encoding="utf-8")
    assert vault.import_file(src / "A.md").action == "new_version"
    assert len(vault.list_documents()) == 2


def test_composed_and_decomposed_names(vault: Vault, tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    f = src / NFC_NAME
    f.write_text("# CV\n\none\n", encoding="utf-8")
    first = vault.import_file(f)
    nfd = src / NFD_NAME
    if nfd.exists() and os.path.samefile(nfd, f):
        # APFS/HFS+: both spellings open the same file, so they are one document
        f.write_text("# CV\n\ntwo\n", encoding="utf-8")
        again = vault.import_file(nfd)
        assert again.action == "new_version" and again.document.id == first.document.id
    else:
        # NTFS/ext4: the other spelling is a different file name; it must stay a separate document
        nfd.write_text("# CV\n\nother\n", encoding="utf-8")
        other = vault.import_file(nfd)
        assert other.action == "created" and other.document.id != first.document.id
    assert vault.import_file(f).action == "unchanged"


# ------------------------------------------------------------------------------------------ restore safety

def _vault_with_doc(tmp_path: Path, name: str, text: str) -> Path:
    home = tmp_path / name
    f = tmp_path / f"{name}.md"
    f.write_text(text, encoding="utf-8")
    with Vault(home) as v:
        v.import_file(f)
    return home


def _snapshot(home: Path) -> dict[str, bytes]:
    return {p.relative_to(home).as_posix(): p.read_bytes() for p in home.rglob("*") if p.is_file()}


def test_restore_over_existing_vault_succeeds(tmp_path: Path):
    old = _vault_with_doc(tmp_path, "old", "# Old\n\nold vault\n")
    new = _vault_with_doc(tmp_path, "new", "# New\n\nnew vault\n")
    with Vault(new) as v:
        archive = backup(v, tmp_path / "new.lmvault.zip").path
    before = _snapshot(old)
    restore(archive, old, overwrite=True)
    with Vault(old, create=False) as v:
        assert v.search("vault")[0].filename == "new.md" and v.check().ok
    aside = next(p for p in tmp_path.iterdir() if p.name.startswith("old.pre-restore-"))
    assert _snapshot(aside) == before


@pytest.mark.parametrize("fail_on", ["move_aside", "move_in"])
def test_failed_restore_never_touches_existing_vault(tmp_path: Path, monkeypatch, fail_on: str):
    old = _vault_with_doc(tmp_path, "old", "# Old\n\nold vault\n")
    new = _vault_with_doc(tmp_path, "new", "# New\n\nnew vault\n")
    with Vault(new) as v:
        archive = backup(v, tmp_path / "new.lmvault.zip").path
    before = _snapshot(old)
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if (fail_on == "move_aside" and calls["n"] == 1) or (fail_on == "move_in" and calls["n"] == 2):
            raise PermissionError(13, "The process cannot access the file because it is being used")
        return real_replace(src, dst)

    monkeypatch.setattr(portable_mod.os, "replace", flaky)
    with pytest.raises(LocalMindError, match="Another program is probably using it") as info:
        restore(archive, old, overwrite=True)
    assert "Nothing was changed" in str(info.value)
    assert _snapshot(old) == before
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith((".localmind-restore-", "old.pre-restore-"))]
    assert leftovers == []
    with Vault(old, create=False) as v:
        assert v.check().ok and v.search("vault")[0].filename == "old.md"


def test_failed_rollback_leaves_original_intact_and_names_the_recovery_folder(tmp_path: Path, monkeypatch):
    old = _vault_with_doc(tmp_path, "old", "# Old\n\nold vault\n")
    new = _vault_with_doc(tmp_path, "new", "# New\n\nnew vault\n")
    with Vault(new) as v:
        archive = backup(v, tmp_path / "new.lmvault.zip").path
    before = _snapshot(old)
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src, dst):  # 1: move aside works, 2: move staged vault in fails, 3: move original back fails
        calls["n"] += 1
        if calls["n"] in (2, 3):
            raise PermissionError(13, "Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr(portable_mod.os, "replace", flaky)
    with pytest.raises(LocalMindError) as info:
        restore(archive, old, overwrite=True)
    monkeypatch.undo()
    assert calls["n"] == 3
    aside = [p for p in tmp_path.iterdir() if p.name.startswith("old.pre-restore-")]
    assert len(aside) == 1 and _snapshot(aside[0]) == before  # nothing deleted or overwritten
    msg = str(info.value)
    assert str(aside[0]) in msg and "intact and unchanged" in msg and str(old) in msg
    assert not old.exists()  # the new vault never landed half-way
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".localmind-restore-")]  # staging cleaned up
    with Vault(aside[0], create=False) as v:  # the recovery folder is a working vault
        assert v.check().ok and v.search("vault")[0].filename == "old.md"

@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to move a folder with open files; POSIX does not")
def test_restore_onto_a_vault_that_is_open_elsewhere_windows(tmp_path: Path):
    old = _vault_with_doc(tmp_path, "old", "# Old\n\nold vault\n")
    new = _vault_with_doc(tmp_path, "new", "# New\n\nnew vault\n")
    with Vault(new) as v:
        archive = backup(v, tmp_path / "new.lmvault.zip").path
    with Vault(old) as busy:  # e.g. a running MCP server
        with pytest.raises(LocalMindError, match="close the LocalMind MCP server"):
            restore(archive, old, overwrite=True)
        assert busy.check().ok and busy.search("vault")[0].filename == "old.md"
    assert not [p for p in tmp_path.iterdir() if p.name.startswith((".localmind-restore-", "old.pre-restore-"))]
    restore(archive, old, overwrite=True)  # once it is closed the restore goes through
    with Vault(old, create=False) as v:
        assert v.search("vault")[0].filename == "new.md"


# ------------------------------------------------------------------------------------------ network storage

def test_vault_refused_on_network_storage(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(fs, "network_storage", lambda p: "a network drive (Z:)")
    monkeypatch.delenv(fs.ALLOW_NETWORK_ENV, raising=False)
    with pytest.raises(LocalMindError, match="network drive.*local disk"):
        Vault(tmp_path / "LocalMind")
    assert not (tmp_path / "LocalMind" / "vault.db").exists()
    monkeypatch.setenv(fs.ALLOW_NETWORK_ENV, "0")  # anything but "1" keeps the refusal
    with pytest.raises(LocalMindError, match="not supported"):
        Vault(tmp_path / "LocalMind")


def test_network_opt_in_warns_loudly_on_stderr_only(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(fs, "network_storage", lambda p: "a network drive (Z:)")
    monkeypatch.setattr(fs, "_warned", set())
    monkeypatch.setenv(fs.ALLOW_NETWORK_ENV, "1")
    with Vault(tmp_path / "LocalMind") as v:  # explicit opt-in only
        assert v.check().ok
    with Vault(tmp_path / "LocalMind"):
        pass
    out, err = capsys.readouterr()
    assert out == ""  # stdout stays clean for JSON output and the MCP protocol
    assert err.count("WARNING") == 1  # once per vault per process
    for phrase in ("NOT supported", "corrupt", "lose data", "localmind backup", "network drive (Z:)"):
        assert phrase in err


def test_no_warning_on_local_storage_even_with_opt_in(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(fs, "_warned", set())
    monkeypatch.setenv(fs.ALLOW_NETWORK_ENV, "1")
    with Vault(tmp_path / "LocalMind"):
        pass
    assert "WARNING" not in capsys.readouterr().err


def test_restore_refused_onto_network_storage(vault: Vault, tmp_path: Path, monkeypatch):
    archive = backup(vault, tmp_path / "b.lmvault.zip").path
    monkeypatch.setattr(fs, "network_storage", lambda p: "a network share (UNC path)")
    monkeypatch.delenv(fs.ALLOW_NETWORK_ENV, raising=False)
    with pytest.raises(LocalMindError, match="network share"):
        restore(archive, tmp_path / "remote")
    assert not (tmp_path / "remote").exists()


def test_local_temp_folder_is_not_network_storage(tmp_path: Path):
    assert fs.network_storage(tmp_path) is None


def test_linux_mount_table_parsing(tmp_path: Path):
    mounts = tmp_path / "mounts"
    mounts.write_text(
        "/dev/sda1 / ext4 rw 0 0\n"
        "server:/export /mnt/nfs nfs4 rw 0 0\n"
        "//nas/share /mnt/my\\040share cifs rw 0 0\n"
        "/dev/sdb1 /mnt/nfs/local ext4 rw 0 0\n", encoding="utf-8")
    m = str(mounts)
    assert fs._linux_network(Path("/mnt/nfs/vault"), m) == "a network filesystem (nfs4)"
    assert fs._linux_network(Path("/mnt/my share/LocalMind"), m) == "a network filesystem (cifs)"
    assert fs._linux_network(Path("/mnt/nfs/local/vault"), m) is None  # longest mount point wins
    assert fs._linux_network(Path("/mnt/nfsx"), m) is None
    assert fs._linux_network(Path("/home/a"), m) is None


@pytest.mark.skipif(os.name != "nt", reason="UNC paths are a Windows concept")
def test_windows_unc_is_network():
    assert fs._windows_network(Path("\\\\server\\share\\LocalMind")) == "a network share (UNC path)"
    assert fs._windows_network(Path("C:\\Users\\x")) is None or "network drive" in str(
        fs._windows_network(Path("C:\\Users\\x")))


# ------------------------------------------------------------------------------------------ cross-OS paths

def test_reprocess_after_restore_on_another_os_explains_what_to_do(vault: Vault, tmp_path: Path):
    f = tmp_path / "n.md"
    f.write_text("# N\n\nx\n", encoding="utf-8")
    doc = vault.import_file(f).document
    foreign = "/home/asha/n.md" if sys.platform == "win32" else "C:\\Users\\Asha\\n.md"
    with closing(sqlite3.connect(vault.layout.db)) as c:
        c.execute("UPDATE documents SET source_path=? WHERE id=?", (foreign, doc.id))
        c.commit()
    with pytest.raises(LocalMindError, match="another operating system"):
        vault.reprocess(doc.id)
    assert vault.import_file(f).action == "unchanged"  # content identity still works after the move
