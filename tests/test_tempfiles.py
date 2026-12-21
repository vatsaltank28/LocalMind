"""Ownership-locked temporary files: repair removes a temporary file only when its owner has provably gone.

The cross-process tests use real processes and real OS locks (msvcrt on Windows, flock elsewhere): a writer
is stopped at each point of its lifecycle, then either kept alive or killed while repair runs.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from localmind import tempfiles
from localmind.tempfiles import OWNER_SUFFIX, owned_temp, scan
from localmind.vault import Vault

WRITER = """
import sys
from pathlib import Path
from localmind.tempfiles import owned_temp, _test_pause
target = Path(sys.argv[1])
with owned_temp(target.parent, ".md") as tmp:
    tmp.write_text("half written", encoding="utf-8")
    _test_pause("after-temp")
    import os; os.replace(tmp, target)
print("done", flush=True)
"""


class Writer:
    """A writer process paused at ``point``; ``kill()`` simulates a crash there, ``finish()`` resumes it."""

    def __init__(self, target: Path, point: str):
        env = {**os.environ, "LOCALMIND_TEST_PAUSE": point}
        self.proc = subprocess.Popen([sys.executable, "-c", WRITER, str(target)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True, env=env)
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline().strip()
        assert line == f"paused:{point}", line

    def kill(self) -> None:
        self.proc.kill()
        self.proc.wait(timeout=30)

    def finish(self) -> str:
        out, _ = self.proc.communicate("\n", timeout=60)
        assert self.proc.returncode == 0, out
        return out


def _scan_after_crash(folders: list[Path], deadline: float = 20.0) -> tempfiles.TempReport:
    """Windows releases a killed process's locks shortly after it exits, not at once. Until it does, the file
    is reported as in use (the safe answer); repeat until the OS has let go, or fail after ``deadline``."""
    end = time.monotonic() + deadline
    while True:
        rep = scan(folders, repair=True)
        if not (rep.in_use or rep.errors) or time.monotonic() > end:
            return rep
        time.sleep(0.2)


def _wait_unlocked(folder: Path) -> None:
    end = time.monotonic() + 20
    while (lambda r: r.in_use or r.errors)(scan([folder], repair=False)) and time.monotonic() < end:
        time.sleep(0.2)


def _temps(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.name.startswith(".tmp-") and not p.name.endswith(OWNER_SUFFIX))


def _sidecars(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.name.endswith(OWNER_SUFFIX))


# ----------------------------------------------------------------------------------- single process


def test_normal_write_leaves_nothing_behind(tmp_path: Path):
    with owned_temp(tmp_path, ".txt") as t:
        assert _sidecars(tmp_path)  # ownership established before the temporary file exists
        assert not t.exists()
        t.write_text("x", encoding="utf-8")
        os.replace(t, tmp_path / "final.txt")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["final.txt"]


def test_failed_write_leaves_nothing_behind(tmp_path: Path):
    with pytest.raises(RuntimeError), owned_temp(tmp_path) as t:
        t.write_text("half", encoding="utf-8")
        raise RuntimeError
    assert list(tmp_path.iterdir()) == []


def test_temp_without_ownership_record_is_kept_and_reported(tmp_path: Path):
    legacy = tmp_path / ".tmp-legacy.md"
    legacy.write_text("from an older version", encoding="utf-8")
    old = time.time() - 365 * 86400
    os.utime(legacy, (old, old))  # a year old: age alone never makes it removable
    rep = scan([tmp_path], repair=True)
    assert rep.unowned == [legacy] and not rep.abandoned
    assert legacy.exists()


def test_unexpected_lock_error_keeps_the_file(tmp_path: Path, monkeypatch):
    with owned_temp(tmp_path, ".md") as t:
        t.write_text("x", encoding="utf-8")
        held = (t, tempfiles.owner_of(t))
        # leave the block's cleanup out of the picture: copy the pair, as a crashed writer would leave it
        crashed = tmp_path / ".tmp-crashed.md"
        crashed.write_text("x", encoding="utf-8")
        tempfiles.owner_of(crashed).write_bytes(b"")

    def broken(fd: int) -> None:
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(tempfiles, "_try_lock", broken)
    rep = scan([tmp_path], repair=True)
    assert [p for p, _ in rep.errors] == [crashed] and not rep.abandoned
    assert crashed.exists() and tempfiles.owner_of(crashed).exists()
    assert not held[0].exists()


# ----------------------------------------------------------------------------------- real processes


@pytest.mark.parametrize("point", ["after-sidecar", "after-lock", "after-temp"])
def test_writer_killed_at_each_point_is_cleaned_up(tmp_path: Path, point: str):
    w = Writer(tmp_path / "doc.md", point)
    w.kill()
    assert _sidecars(tmp_path)  # it left its ownership record behind
    rep = _scan_after_crash([tmp_path])
    assert not rep.in_use and not rep.errors and not rep.unowned, rep
    assert rep.abandoned
    assert list(tmp_path.iterdir()) == []  # temporary file and sidecar both gone


def test_live_writer_temp_is_never_removed_however_old(tmp_path: Path):
    w = Writer(tmp_path / "doc.md", "after-temp")
    try:
        (temp,) = _temps(tmp_path)
        old = time.time() - 365 * 86400
        os.utime(temp, (old, old))
        started = time.monotonic()
        rep = scan([tmp_path], repair=True)
        assert time.monotonic() - started < 10  # repair never waits for the owner
        assert rep.in_use == [temp] and not rep.abandoned and not rep.errors
        assert temp.read_text(encoding="utf-8") == "half written"
    finally:
        out = w.finish()
    assert "done" in out
    assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "half written"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["doc.md"]


def test_repair_in_the_window_between_sidecar_creation_and_locking(tmp_path: Path):
    """Repair can take an unlocked fresh sidecar; the writer must notice and protect itself again."""
    w = Writer(tmp_path / "doc.md", "after-sidecar")
    scan([tmp_path], repair=True)  # takes the lock the writer has not yet taken
    out = w.finish()  # the writer goes on: it must still end with a complete file
    assert "done" in out
    assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "half written"
    rep = scan([tmp_path], repair=True)  # at most a leftover sidecar (Windows), never an owned temp
    assert not rep.in_use and not rep.unowned and not rep.errors
    assert sorted(p.name for p in tmp_path.iterdir()) == ["doc.md"]


def test_check_skips_a_live_temp_but_still_repairs_the_rest(tmp_path: Path, sample_md: Path):
    with Vault(tmp_path / "LM") as v:
        v.import_file(sample_md)
        manifest = v.layout.collections / v.settings.default_collection / "collection.json"
        manifest.unlink()
        w = Writer(v.home / "documents" / "live.md", "after-temp")
        try:
            report = v.check(repair=True)
            assert report.ok, report
            assert manifest.is_file()  # manifest repair still happened
            assert any("in use by another LocalMind process" in n for n in report.notes)
            assert _temps(v.home / "documents")  # the live temporary file is untouched
        finally:
            w.finish()


def test_check_reports_and_removes_a_crashed_writers_temp(tmp_path: Path, sample_md: Path):
    with Vault(tmp_path / "LM") as v:
        v.import_file(sample_md)
        Writer(v.home / "documents" / "x.md", "after-temp").kill()
        _wait_unlocked(v.home / "documents")
        before = v.check()
        assert not before.ok and any("leftover temporary file" in p for p in before.problems)
        assert _temps(v.home / "documents")  # check without repair deletes nothing
        after = v.check(repair=True)
        assert after.ok and any(r.startswith("removed") for r in after.repaired)
        assert not _temps(v.home / "documents") and not _sidecars(v.home / "documents")


def test_legacy_cache_temp_is_reported_not_removed(tmp_path: Path):
    with Vault(tmp_path / "LM") as v:
        stray = v.layout.cache / "ab" / "tmpq1w2e3.tmp"
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_text("{}", encoding="utf-8")
        report = v.check(repair=True)
        assert report.ok and stray.exists()
        assert any("no ownership record" in n for n in report.notes)


# ----------------------------------------------------------------------------------- every writer uses it


def test_atomic_writes_and_cache_writes_use_ownership(tmp_path: Path, sample_md: Path, monkeypatch):
    import localmind.engine as engine
    import localmind.vault.layout as layout
    import localmind.vault.portable as portable
    import localmind.vault.store as store

    used: list[str] = []
    real = tempfiles.owned_temp

    def spy(directory: Path, suffix: str = ""):  # type: ignore[no-untyped-def]
        used.append(directory.name)
        return real(directory, suffix)

    for mod in (engine, layout, portable, store):
        monkeypatch.setattr(mod, "owned_temp", spy)
    with Vault(tmp_path / "LM") as v:
        v.settings.keep_originals = True
        v.import_file(sample_md)
        from localmind.vault import backup

        backup(v, tmp_path / "out" / "b.lmvault.zip")
    assert len(used) >= 4  # cache entry, original copy, document files, manifest, backup
    assert "out" in used
    leftovers = [p for p in tmp_path.rglob(".tmp-*")]
    assert leftovers == []


# ------------------------------------------------------------- Windows: a scan has the ownership record open (#10)

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to delete an open file")


def _open_like_a_scan(side: Path) -> int:
    return os.open(side, os.O_RDWR | getattr(os, "O_BINARY", 0))


@windows_only
def test_ownership_record_open_in_a_scan_is_still_removed(tmp_path: Path, monkeypatch):
    """check() opens each record for an instant; a writer finishing right then must not leave its record behind."""
    handles: list[int] = []
    monkeypatch.setattr(tempfiles.time, "sleep", lambda s: os.close(handles.pop()) if handles else None)
    with owned_temp(tmp_path, ".md") as t:
        handles.append(_open_like_a_scan(tempfiles.owner_of(t)))  # closed when the writer first waits
    left = sorted(p.name for p in tmp_path.iterdir())
    for fd in handles:
        os.close(fd)
    assert left == []


@windows_only
def test_record_given_up_to_a_scan_is_still_removed(tmp_path: Path, monkeypatch):
    """A scan that locks a fresh record first makes the writer use another name; the first record must go too."""
    handles: list[int] = []
    real = tempfiles._lock_or_raise

    def scan_wins_once(fd: int) -> None:
        if not used:
            used.append(True)
            handles.append(_open_like_a_scan(_sidecars(tmp_path)[0]))
            real(handles[0])
        real(fd)

    used: list[bool] = []
    monkeypatch.setattr(tempfiles, "_lock_or_raise", scan_wins_once)
    monkeypatch.setattr(tempfiles.time, "sleep", lambda s: os.close(handles.pop()) if handles else None)
    with owned_temp(tmp_path, ".md"):
        pass
    left = sorted(p.name for p in tmp_path.iterdir())
    for fd in handles:
        os.close(fd)
    assert used and left == []


@windows_only
def test_record_that_stays_open_is_left_for_repair_after_a_bounded_wait(tmp_path: Path, monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(tempfiles.time, "sleep", waits.append)
    with owned_temp(tmp_path, ".md") as t:
        fd = _open_like_a_scan(tempfiles.owner_of(t))
    try:
        assert 0 < sum(waits) < 1  # it retried, never for long, and raised nothing
        assert _sidecars(tmp_path)
    finally:
        os.close(fd)
    assert scan([tmp_path], repair=True).abandoned
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: a refused delete is a folder permission, not a race")
def test_refused_delete_is_not_retried_on_posix(tmp_path: Path, monkeypatch):
    def refuse(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(errno.EACCES, "Permission denied")

    waits: list[float] = []
    monkeypatch.setattr(tempfiles.time, "sleep", waits.append)
    monkeypatch.setattr(Path, "unlink", refuse)
    tempfiles._remove_quietly(tmp_path / "x")
    assert waits == []


# ----------------------------------------------------------------------------------- POSIX specifics

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX semantics: open files can be unlinked")


@posix_only
def test_writer_notices_its_sidecar_was_replaced_before_it_locked(tmp_path: Path, monkeypatch):
    """(st_dev, st_ino) check: if the sidecar is removed between create and lock, that lock protects nothing."""
    real = tempfiles._try_lock
    removed: list[Path] = []

    def remove_then_lock(fd: int) -> None:
        if not removed:  # first attempt only: a repair removes the fresh, unlocked sidecar
            (side,) = _sidecars(tmp_path)
            side.unlink()
            removed.append(side)
        real(fd)

    monkeypatch.setattr(tempfiles, "_try_lock", remove_then_lock)
    with owned_temp(tmp_path, ".md") as t:
        side = tempfiles.owner_of(t)
        assert side != removed[0]  # it retried under a new name
        assert side.exists()  # and holds a sidecar that really exists
    assert list(tmp_path.iterdir()) == []


@posix_only
def test_posix_sidecar_is_unlinked_while_still_locked(tmp_path: Path, monkeypatch):
    import fcntl

    seen: list[bool] = []
    real = tempfiles._remove_quietly

    def check_then_remove(path: Path) -> None:
        if path.name.endswith(OWNER_SUFFIX):
            probe = os.open(path, os.O_RDWR)  # a separate open file description: flock conflicts with ours
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                seen.append(False)
            except BlockingIOError:
                seen.append(True)  # still locked at the moment of unlinking
            finally:
                os.close(probe)
        real(path)

    monkeypatch.setattr(tempfiles, "_remove_quietly", check_then_remove)
    with owned_temp(tmp_path) as t:
        t.write_text("x", encoding="utf-8")
    assert seen == [True]


def test_crashed_cache_writer_is_cleaned_up_by_check(tmp_path: Path):
    with Vault(tmp_path / "LM") as v:
        folder = v.layout.cache / "ab"
        folder.mkdir(parents=True, exist_ok=True)
        Writer(folder / "entry.json", "after-temp").kill()
        _wait_unlocked(folder)
        assert _temps(folder)
        report = v.check(repair=True)
        assert report.ok and any(r.startswith("removed") for r in report.repaired)
        assert list(folder.iterdir()) == []
