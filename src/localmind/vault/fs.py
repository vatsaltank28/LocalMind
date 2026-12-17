"""Filesystem facts the vault depends on, decided per path rather than per operating system.

* Source identity: whether two spellings of a path name the same file depends on the filesystem that holds
  it (NTFS and APFS ignore case, ext4 does not; APFS ignores Unicode normalisation, NTFS and ext4 do not).
  We ask the filesystem by probing the real file instead of guessing from ``sys.platform``.
* Network storage: SQLite's locking cannot be trusted on network filesystems, so a vault is refused there
  unless the user explicitly opts in. Only reliable signals are used (Windows drive type and UNC paths,
  the Linux mount table); anything we cannot classify is allowed, and cloud-sync folders are not guessed at.
"""

from __future__ import annotations

import os
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

ALLOW_NETWORK_ENV = "LOCALMIND_ALLOW_NETWORK_STORAGE"

_LINUX_NETWORK_FS = frozenset({
    "nfs", "nfs4", "cifs", "smb3", "smbfs", "ncpfs", "afs", "9p", "ceph", "glusterfs", "lustre", "gpfs",
    "davfs", "sshfs", "fuse.sshfs", "fuse.davfs2", "fuse.glusterfs", "fuse.rclone", "fuse.s3fs",
})


# ------------------------------------------------------------------------------------------------ identity


@dataclass(frozen=True)
class NameRules:
    """How the filesystem holding a path compares names."""

    case_insensitive: bool
    normalization_insensitive: bool


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def name_rules(path: Path) -> NameRules:
    """Probe the filesystem that holds the existing file ``path``.

    For case: take the nearest component with letters, swap its case and ask whether that names the same
    file. For Unicode: the same with the composed/decomposed form of a component that has accents. When no
    component can be probed the question cannot matter for this path, and the rule falls back to the
    platform default for case and to "sensitive" for normalisation.
    """
    case: bool | None = None
    norm: bool | None = None
    for part in (path, *path.parents):
        name = part.name
        if not name:
            break
        if case is None and name.swapcase() != name:
            case = _same_file(part, part.with_name(name.swapcase()))
        if norm is None:
            nfc, nfd = unicodedata.normalize("NFC", name), unicodedata.normalize("NFD", name)
            if nfc != nfd:
                norm = _same_file(part, part.with_name(nfd if name == nfc else nfc))
        if case is not None and norm is not None:
            break
    if case is None:
        case = sys.platform in ("win32", "darwin")
    return NameRules(case_insensitive=case, normalization_insensitive=bool(norm))


def source_key(path: str, rules: NameRules) -> str:
    """A comparison key for a source path: two paths with equal keys name the same file under ``rules``.

    Only used for comparing; the path as the user gave it is what the vault stores and shows.
    """
    key = path
    if rules.normalization_insensitive:
        key = unicodedata.normalize("NFC", key)
    if rules.case_insensitive:
        key = key.casefold()
        if rules.normalization_insensitive:
            key = unicodedata.normalize("NFC", key)
    return key


def looks_foreign(path: str) -> bool:
    """True if ``path`` is an absolute path written by another operating system (e.g. after a restore)."""
    windows_style = len(path) > 2 and path[1] == ":" and path[2] in "\\/" or path.startswith("\\\\")
    if sys.platform == "win32":
        return path.startswith("/") and not windows_style
    return windows_style


# ------------------------------------------------------------------------------------------ network storage


def _existing(path: Path) -> Path:
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def _windows_network(path: Path) -> str | None:
    s = str(path)
    if s.startswith("\\\\?\\UNC\\") or (s.startswith("\\\\") and not s.startswith(("\\\\?\\", "\\\\.\\"))):
        return "a network share (UNC path)"
    drive = path.drive
    if len(drive) == 2 and drive[1] == ":":
        import ctypes

        kernel32 = getattr(ctypes, "windll").kernel32  # noqa: B009 - windll exists only on Windows
        if kernel32.GetDriveTypeW(drive + "\\") == 4:  # DRIVE_REMOTE
            return f"a network drive ({drive})"
    return None


def _unescape_mount(field: str) -> str:
    # /proc/self/mounts writes space, tab, newline and backslash as 3-digit octal escapes.
    out, i = [], 0
    while i < len(field):
        if field[i] == "\\" and i + 3 < len(field) and field[i + 1:i + 4].isdigit():
            out.append(chr(int(field[i + 1:i + 4], 8)))
            i += 4
        else:
            out.append(field[i])
            i += 1
    return "".join(out)


def _linux_network(path: Path, mounts_file: str = "/proc/self/mounts") -> str | None:
    try:
        with open(mounts_file, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    best: tuple[int, str] | None = None
    target = path.as_posix()
    for line in lines:
        fields = line.split()
        if len(fields) < 3:
            continue
        mount, fstype = _unescape_mount(fields[1]), fields[2]
        inside = target == mount or target.startswith(mount.rstrip("/") + "/")
        if inside and (best is None or len(mount) > best[0]):
            best = (len(mount), fstype)
    if best is not None and best[1] in _LINUX_NETWORK_FS:
        return f"a network filesystem ({best[1]})"
    return None


def network_storage(path: Path) -> str | None:
    """Describe the network storage holding ``path``, or None if it is local or cannot be classified."""
    p = _existing(path)
    try:
        if sys.platform == "win32":
            return _windows_network(p)
        if sys.platform.startswith("linux"):
            return _linux_network(p)
    except (OSError, AttributeError, ValueError):
        return None
    return None  # macOS: no reliable check without extra dependencies; documented as a limitation


NETWORK_WARNING = (
    "WARNING: the LocalMind vault at {home} is on {where}, and {env}=1 overrides the safety refusal. "
    "Network storage is NOT supported: SQLite's WAL locking is unreliable there, and two computers or processes "
    "using the vault at once can corrupt it and lose data without any error. Use it from one process on one "
    "computer at a time, keep regular backups (`localmind backup`) on a local disk, and move the vault to a "
    "local disk as soon as you can."
)
_warned: set[str] = set()


def require_local_storage(home: Path) -> None:
    """Refuse a vault on network storage. ``$LOCALMIND_ALLOW_NETWORK_STORAGE=1`` downgrades the refusal to a
    loud warning on stderr (stdout stays clean for JSON and MCP); it does not make the setup supported."""
    from localmind.errors import LocalMindError

    where = network_storage(home)
    if where is None:
        return
    if os.environ.get(ALLOW_NETWORK_ENV) != "1":
        raise LocalMindError(
            f"the vault folder {home} is on {where}. SQLite cannot lock files reliably there, so the vault "
            "could be corrupted and data lost. Keep the vault on a local disk (move it with `localmind backup` "
            "and `localmind restore`). Network storage is not supported."
        )
    if str(home) not in _warned:  # once per vault per process, so long-running servers do not flood the log
        _warned.add(str(home))
        print(NETWORK_WARNING.format(home=home, where=where, env=ALLOW_NETWORK_ENV), file=sys.stderr, flush=True)
