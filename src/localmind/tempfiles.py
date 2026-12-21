"""Temporary files that carry proof of ownership, so repair can tell abandoned files from files in use.

Every temporary file a LocalMind process writes is protected by a sidecar ``<temp>.owner`` that the writer
creates and locks *before* the temporary file exists, and releases only *after* the temporary file is gone.
The operating system releases the lock when the process exits or crashes, so:

* lock held       -> the owner is alive: the temporary file is in use and must not be touched;
* lock obtainable -> the owner has gone: the temporary file (if any) is abandoned and can be removed;
* no sidecar      -> written by an older version or by something else: kept and reported, never deleted.

Age is never used as evidence. Every lock attempt is non-blocking, so repair never waits on another process.
A lock attempt that fails for any reason other than "held by someone else" is reported and the file is kept.

Locks are ``msvcrt.locking`` on Windows and ``flock`` elsewhere. Both need a local filesystem, which the
vault already requires.
"""

from __future__ import annotations

import errno
import os
import secrets
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

PREFIX = ".tmp-"
OWNER_SUFFIX = ".owner"
_ATTEMPTS = 8

if sys.platform == "win32":
    import msvcrt

    _HELD_ERRNOS = frozenset({errno.EACCES, errno.EDEADLK})

    def _try_lock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    _HELD_ERRNOS = frozenset({errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES})

    def _try_lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class LockHeld(Exception):
    """Another process holds the ownership lock."""


def _lock_or_raise(fd: int) -> None:
    """Take the lock without waiting. ``LockHeld`` if someone else has it; any other OSError propagates."""
    try:
        _try_lock(fd)
    except OSError as exc:
        if exc.errno in _HELD_ERRNOS:
            raise LockHeld from exc
        raise


def _same_object(fd: int, path: Path) -> bool:
    """True if ``path`` still names the file open as ``fd`` (it was not removed or replaced meanwhile)."""
    try:
        a, b = os.fstat(fd), os.stat(path)
    except FileNotFoundError:
        return False
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def owner_of(temp: Path) -> Path:
    return temp.with_name(temp.name + OWNER_SUFFIX)


def _test_pause(point: str) -> None:
    """Crash-test hook: the test suite sets LOCALMIND_TEST_PAUSE to stop a writer at a lifecycle point."""
    if os.environ.get("LOCALMIND_TEST_PAUSE") == point:
        print(f"paused:{point}", flush=True)
        sys.stdin.readline()  # the test kills the process here


@contextmanager
def owned_temp(directory: Path, suffix: str = "") -> Iterator[Path]:
    """Yield the path of a new temporary file in ``directory``, owned for as long as the block runs.

    The caller creates, writes and renames (or abandons) the file; whatever is left of it is removed on exit.
    Order: create sidecar exclusively -> lock it -> check it is still the same file -> yield (caller creates
    the temporary file) -> remove the temporary file -> release and remove the sidecar.
    """
    directory.mkdir(parents=True, exist_ok=True)
    for _ in range(_ATTEMPTS):
        temp = directory / f"{PREFIX}{secrets.token_hex(8)}{suffix}"
        side = owner_of(temp)
        fd = os.open(side, os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600)
        _test_pause("after-sidecar")
        try:
            _lock_or_raise(fd)
        except LockHeld:  # a repair is looking at this sidecar right now: give it up, use another name
            os.close(fd)
            _remove_quietly(side)
            continue
        except BaseException:
            os.close(fd)
            _remove_quietly(side)
            raise
        if not _same_object(fd, side):  # removed between create and lock: this lock protects nothing
            os.close(fd)
            continue
        break
    else:
        raise OSError(f"could not create an owned temporary file in {directory}")
    _test_pause("after-lock")
    try:
        yield temp
    finally:
        _remove_quietly(temp)
        if sys.platform == "win32":  # an open file cannot be deleted on Windows: release, close, then delete
            try:
                _unlock(fd)
            finally:
                os.close(fd)
            _remove_quietly(side)
        else:  # POSIX: delete while still holding the lock, then close (which releases it)
            _remove_quietly(side)
            os.close(fd)


@contextmanager
def exclusive_lock(path: Path, timeout: float = 30.0) -> Iterator[None]:
    """Hold an exclusive cross-process lock on ``path`` (created if missing) for the duration of the block.

    Same primitives as the ownership records: ``msvcrt.locking`` on Windows, ``flock`` elsewhere. The operating
    system releases the lock when the holder exits or crashes, so a killed process can never leave it held.
    The lock file itself is kept (deleting lock files races with processes about to open them); it is empty.
    Waiting is a polling loop of non-blocking attempts with a capped backoff, bounded by ``timeout`` seconds;
    on timeout ``TimeoutError`` is raised instead of waiting forever.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600)
    try:
        deadline = time.monotonic() + timeout
        delay = 0.001
        while True:
            try:
                _lock_or_raise(fd)
                break
            except LockHeld:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"timed out after {timeout:g}s waiting for the lock {path}") from None
                time.sleep(delay)
                delay = min(delay * 2, 0.05)
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


# Windows refuses to delete a file that is open elsewhere, and a scan opens each ownership record for an instant to
# test its lock. That is transient, so the delete is retried: 1, 2, 4, 8, 16, 32, 50, 50, 50 ms (about 0.2 s).
_REMOVE_DELAYS = tuple(min(0.001 * 2**i, 0.05) for i in range(9)) if sys.platform == "win32" else ()


def _remove_quietly(path: Path) -> None:
    for delay in _REMOVE_DELAYS:
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            time.sleep(delay)
    with suppress(PermissionError):  # still held open by another process (Windows); a later repair cleans it up
        path.unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------------- repair


@dataclass
class TempReport:
    abandoned: list[Path] = field(default_factory=list)  # owner gone; removed when repairing
    in_use: list[Path] = field(default_factory=list)  # owner alive; untouched
    unowned: list[Path] = field(default_factory=list)  # no sidecar; untouched
    errors: list[tuple[Path, str]] = field(default_factory=list)  # could not decide; untouched


def scan(roots: list[Path], repair: bool, legacy_patterns: tuple[str, ...] = ()) -> TempReport:
    """Classify every temporary file under ``roots`` and, when repairing, remove only the abandoned ones."""
    report = TempReport()
    temps: set[Path] = set()
    sidecars: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for p in root.rglob(f"{PREFIX}*"):
            if p.is_file() or p.is_symlink():
                (sidecars if p.name.endswith(OWNER_SUFFIX) else temps).add(p)
        for pattern in legacy_patterns:
            temps.update(p for p in root.rglob(pattern) if p.is_file() and not p.name.endswith(OWNER_SUFFIX))
    for temp in sorted(temps):
        side = owner_of(temp)
        if side in sidecars:
            sidecars.discard(side)
            _settle(temp, side, repair, report)
        else:
            report.unowned.append(temp)
    for side in sorted(sidecars):  # sidecar whose temporary file is already gone
        _settle(None, side, repair, report)
    return report


def _settle(temp: Path | None, side: Path, repair: bool, report: TempReport) -> None:
    shown = temp if temp is not None else side
    try:
        fd = os.open(side, os.O_RDWR | getattr(os, "O_BINARY", 0))
    except FileNotFoundError:  # the owner just finished
        return
    except OSError as exc:
        report.errors.append((shown, f"cannot open ownership record: {exc.strerror or exc}"))
        return
    locked = False
    try:
        try:
            _lock_or_raise(fd)
            locked = True
        except LockHeld:
            report.in_use.append(shown)
            return
        except OSError as exc:
            report.errors.append((shown, f"cannot check ownership lock: {exc.strerror or exc}"))
            return
        if not _same_object(fd, side):  # the owner finished and removed it while we looked
            return
        report.abandoned.append(shown)
        if not repair:
            return
        try:
            if temp is not None:
                temp.unlink(missing_ok=True)
            if sys.platform != "win32":
                side.unlink(missing_ok=True)  # POSIX: while holding the lock
        except OSError as exc:
            report.errors.append((shown, f"cannot remove: {exc.strerror or exc}"))
    finally:
        if locked and sys.platform == "win32":
            _unlock(fd)
        os.close(fd)
    if locked and repair and sys.platform == "win32":
        try:
            side.unlink(missing_ok=True)
        except OSError as exc:  # e.g. a writer still has it open: kept, reported, left for the next repair
            report.errors.append((shown, f"cannot remove ownership record: {exc.strerror or exc}"))
