"""Phase 8.2.4: skill installation never leaves a half-copied or lost skill, on any OS."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from localmind import service
from localmind.errors import LocalMindError
from localmind.service import install_skill, skill_source


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.fixture
def installed(tmp_path: Path) -> Path:
    target = tmp_path / "skills" / "localmind"
    install_skill(target)
    (target / "my-notes.txt").write_text("user edit", encoding="utf-8")
    return target


def _no_leftovers(parent: Path) -> None:
    assert not [p.name for p in parent.iterdir() if ".installing-" in p.name]


def test_fresh_install_matches_the_bundled_skill(tmp_path: Path):
    target = tmp_path / "a b ✓" / "localmind"  # spaces and non-ASCII in the path
    path, moved = install_skill(target)
    assert path == target and moved is None
    src = {k: v for k, v in _files(skill_source()).items() if "__pycache__" not in k and not k.endswith(".pyc")}
    assert _files(target) == src
    _no_leftovers(target.parent)


def test_force_replaces_and_keeps_the_old_copy(installed: Path):
    before = _files(installed)
    _, moved = install_skill(installed, force=True)
    assert moved is not None and _files(moved) == before
    assert not (installed / "my-notes.txt").exists() and (installed / "SKILL.md").is_file()
    _no_leftovers(installed.parent)


@pytest.mark.parametrize("fail_on", [1, 2])  # 1: moving the old copy aside, 2: moving the new copy in
def test_failed_swap_keeps_the_existing_skill(installed: Path, monkeypatch, fail_on: int):
    before = _files(installed)
    real = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == fail_on:
            raise PermissionError(13, "Access is denied")
        return real(src, dst)

    monkeypatch.setattr(service.os, "replace", flaky)
    with pytest.raises(LocalMindError, match="close editors.*not changed"):
        install_skill(installed, force=True)
    monkeypatch.undo()
    assert _files(installed) == before
    assert not [p for p in installed.parent.iterdir() if ".replaced-" in p.name]
    _no_leftovers(installed.parent)


def test_failed_swap_and_failed_rollback_names_the_recovery_folder(installed: Path, monkeypatch):
    before = _files(installed)
    real = os.replace
    calls = {"n": 0}

    def flaky(src, dst):  # aside works, move-in fails, move-back fails
        calls["n"] += 1
        if calls["n"] in (2, 3):
            raise PermissionError(13, "Access is denied")
        return real(src, dst)

    monkeypatch.setattr(service.os, "replace", flaky)
    with pytest.raises(LocalMindError) as info:
        install_skill(installed, force=True)
    monkeypatch.undo()
    aside = [p for p in installed.parent.iterdir() if ".replaced-" in p.name]
    assert len(aside) == 1 and _files(aside[0]) == before and str(aside[0]) in str(info.value)
    _no_leftovers(installed.parent)


def test_copy_failure_leaves_no_partial_skill(tmp_path: Path, monkeypatch):
    target = tmp_path / "skills" / "localmind"

    def broken_copy(src, dst, **kw):
        Path(dst).mkdir(parents=True)
        (Path(dst) / "SKILL.md").write_text("half", encoding="utf-8")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("shutil.copytree", broken_copy)
    with pytest.raises(OSError):
        install_skill(target)
    assert not target.exists()
    _no_leftovers(target.parent)


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to move a folder with an open file; POSIX does not")
def test_open_file_in_old_copy_windows(installed: Path):
    before = _files(installed)
    # e.g. an editor holding the file open
    with open(installed / "my-notes.txt", encoding="utf-8"), pytest.raises(LocalMindError, match="close editors"):
        install_skill(installed, force=True)
    assert _files(installed) == before
    _no_leftovers(installed.parent)
    _, moved = install_skill(installed, force=True)  # works once the file is closed
    assert moved is not None and (moved / "my-notes.txt").is_file()
