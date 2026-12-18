"""Security regression tests for the path guard: only folders the user explicitly authorised are exposed."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from localmind.errors import LocalMindError
from localmind.service import NO_ALLOWED_DIRS, gather_files, resolve_within


@pytest.fixture
def tree(tmp_path: Path) -> dict[str, Path]:
    allowed = tmp_path / "allowed"
    (allowed / "sub").mkdir(parents=True)
    (allowed / "note.md").write_text("ok", encoding="utf-8")
    (allowed / "sub" / "deep.md").write_text("ok", encoding="utf-8")
    sibling = tmp_path / "allowed-but-not-really"  # shares a name prefix; must not count as inside
    sibling.mkdir()
    (sibling / "x.md").write_text("no", encoding="utf-8")
    secret = tmp_path / "secret.md"
    secret.write_text("api key 12345", encoding="utf-8")
    return {"allowed": allowed.resolve(), "sibling": sibling, "secret": secret, "root": tmp_path}


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("creating symlinks needs Developer Mode or admin rights on this system")


# ---------------------------------------------------------------------------------------------- deny by default


def test_empty_allowlist_denies_everything(tree):
    for p in (tree["allowed"] / "note.md", tree["secret"], tree["allowed"]):
        with pytest.raises(LocalMindError) as e:
            resolve_within(p, [])
        assert str(e.value) == NO_ALLOWED_DIRS
    assert "--allow-dir" in NO_ALLOWED_DIRS and "Searching and reading the existing vault still work" in NO_ALLOWED_DIRS


def test_empty_allowlist_denies_folder_scans(tree):
    with pytest.raises(LocalMindError, match="no folders it may read"):
        gather_files([tree["allowed"]], recursive=True, roots=[])


def test_none_means_the_user_is_driving(tree):
    """roots=None is the CLI, run by the user directly; it is the only unrestricted mode."""
    assert resolve_within(tree["secret"], None) == tree["secret"].resolve()


# ---------------------------------------------------------------------------------------------- allowed folders


def test_allowed_folder_and_its_subfolders_work(tree):
    roots = [tree["allowed"]]
    assert resolve_within(tree["allowed"] / "sub" / "deep.md", roots).name == "deep.md"
    files, skipped, missing = gather_files([tree["allowed"]], recursive=True, roots=roots)
    assert sorted(f.name for f in files) == ["deep.md", "note.md"] and not skipped and not missing


@pytest.mark.parametrize("make", [
    lambda t: t["secret"],
    lambda t: t["allowed"] / ".." / "secret.md",
    lambda t: t["allowed"] / "sub" / ".." / ".." / "secret.md",
    lambda t: t["sibling"] / "x.md",
    lambda t: t["allowed"].parent,
])
def test_paths_outside_allowed_folders_are_refused(tree, make):
    with pytest.raises(LocalMindError, match="outside the folders"):
        resolve_within(make(tree), [tree["allowed"]])


@pytest.mark.skipif(os.name != "nt", reason="Windows path forms")
@pytest.mark.parametrize("raw", [r"\\?\C:\Windows\win.ini", r"\\localhost\C$\Windows\win.ini", r"C:\Windows\win.ini"])
def test_windows_device_unc_and_drive_paths_are_refused(tree, raw):
    with pytest.raises(LocalMindError):
        resolve_within(raw, [tree["allowed"]])


# ---------------------------------------------------------------------------------------------- symlinks


def test_symlinked_file_pointing_outside_is_refused(tree):
    link = tree["allowed"] / "innocent.md"
    _symlink(link, tree["secret"])
    with pytest.raises(LocalMindError, match="outside the folders"):
        resolve_within(link, [tree["allowed"]])
    files, skipped, _ = gather_files([tree["allowed"]], recursive=True, roots=[tree["allowed"]])
    assert link not in files and link in skipped
    assert all("secret" not in str(f.resolve()) for f in files)


def test_symlinked_folder_pointing_outside_is_refused(tree):
    outside = tree["root"] / "outside-dir"
    outside.mkdir()
    (outside / "private.md").write_text("private", encoding="utf-8")
    link = tree["allowed"] / "linked-dir"
    _symlink(link, outside)
    with pytest.raises(LocalMindError, match="outside the folders"):
        gather_files([link], recursive=True, roots=[tree["allowed"]])
    files, _, _ = gather_files([tree["allowed"]], recursive=True, roots=[tree["allowed"]])
    assert all(f.resolve().parent != outside.resolve() for f in files)


def test_symlinked_allowed_root_still_confines_to_its_target(tree):
    """An --allow-dir given through a symlink is resolved once; its real target is the boundary."""
    link_root = tree["root"] / "via-link"
    _symlink(link_root, tree["allowed"])
    roots = [link_root.resolve()]
    assert resolve_within(link_root / "note.md", roots).name == "note.md"
    with pytest.raises(LocalMindError, match="outside the folders"):
        resolve_within(tree["secret"], roots)


# ---------------------------------------------------------------------------------------------- logs


def test_logs_never_contain_document_text_or_names(tmp_path: Path, caplog):
    """Logs carry ids, sizes and timings only: no document text, file names or folder names."""
    import logging

    from localmind.service import import_paths
    from localmind.vault import Vault

    folder = tmp_path / "Private Medical"
    folder.mkdir()
    doc = folder / "diagnosis-letter.md"
    doc.write_text("# Letter\n\nCONFIDENTIAL-PHRASE-7319 patient record.\n", encoding="utf-8")
    caplog.set_level(logging.DEBUG)
    with Vault(tmp_path / "LM") as v:
        report = import_paths(v, [doc], None, roots=[folder.resolve()])
        import_paths(v, [doc], None, roots=[folder.resolve()], reprocess=True)  # cache-hit path too
    assert report.results, report
    assert any("extracting" in r.getMessage() for r in caplog.records)  # the check is not vacuous
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for leak in ("CONFIDENTIAL-PHRASE-7319", "patient record", "diagnosis-letter", "Private Medical"):
        assert leak not in logged, leak


# ---------------------------------------------------------------------------------------------- disclosure, writes


def test_refusal_names_the_path_as_given_not_its_symlink_target(tree):
    link = tree["allowed"] / "harmless.md"
    _symlink(link, tree["secret"])
    with pytest.raises(LocalMindError) as e:
        resolve_within(link, [tree["allowed"]])
    assert str(link) in str(e.value) and "secret.md" not in str(e.value)


def test_plain_outside_path_error_explains_why(tree):
    with pytest.raises(LocalMindError) as e:
        resolve_within(tree["secret"], [tree["allowed"]])
    assert str(tree["secret"]) in str(e.value) and "outside the folders this server may read" in str(e.value)
    assert str(tree["allowed"]) in str(e.value)  # says which folders are allowed


def test_write_boundary_is_its_own_permission(tree):
    from localmind.service import NO_WRITE_DIRS, resolve_new_within

    out = tree["root"] / "out"
    out.mkdir()
    with pytest.raises(LocalMindError) as e:
        resolve_new_within(out / "b.zip", [])
    assert str(e.value) == NO_WRITE_DIRS and "--allow-dir grants reading only" in NO_WRITE_DIRS
    assert resolve_new_within(out / "b.zip", [out.resolve()]) == (out / "b.zip").resolve()
    for bad in (tree["root"] / "b.zip", out / ".." / "b.zip", out):  # out itself: its staging would be outside
        with pytest.raises(LocalMindError, match="outside the folders this server may write to"):
            resolve_new_within(bad, [out.resolve()])


def test_write_destinations_inside_the_live_vault_are_refused(tree):
    from localmind.service import resolve_new_within

    home = (tree["root"] / "LM").resolve()
    (home / "backups").mkdir(parents=True)
    roots = [tree["root"].resolve()]
    with pytest.raises(LocalMindError, match="inside the live vault"):
        resolve_new_within(home / "documents" / "x.zip", roots, forbidden=[home])
    ok = resolve_new_within(home / "backups" / "x.zip", roots, forbidden=[home],
                            allowed_inside_forbidden=[home / "backups"])
    assert ok.parent == home / "backups"


def test_symlinked_write_parent_pointing_outside_is_refused(tree):
    from localmind.service import resolve_new_within

    w = tree["root"] / "w"
    w.mkdir()
    outside = tree["root"] / "outside"
    outside.mkdir()
    _symlink(w / "link", outside)
    with pytest.raises(LocalMindError) as e:
        resolve_new_within(w / "link" / "b.zip", [w.resolve()])
    assert "outside the folders this server may write to" in str(e.value) and str(outside) not in str(e.value)
