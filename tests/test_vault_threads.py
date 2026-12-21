"""One Vault instance shared by several threads (issue #8).

Every use of the single SQLite connection must go through Vault._db / Vault._tx, so threads never interleave
statements or read each other's uncommitted rows, and the manifest lock is always taken before the database lock.
"""

from __future__ import annotations

import ast
import json
import sqlite3
import sys
import threading
import traceback
from collections.abc import Callable
from pathlib import Path

import pytest

from localmind.vault import Vault

SRC = Path(__file__).resolve().parent.parent / "src" / "localmind"
JOIN_TIMEOUT = 180  # a deadlock fails the test instead of hanging the suite


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "LocalMind"


def make_files(root: Path, prefix: str, threads: int, per_thread: int) -> list[list[Path]]:
    batches = []
    for t in range(threads):
        files = []
        for i in range(per_thread):
            f = root / "in" / f"{prefix}-t{t}-{i}.csv"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(f"thread,item\n{prefix}-{t},{i}\n", encoding="utf-8")
            files.append(f)
        batches.append(files)
    return batches


def run_threads(targets: list[Callable[[], None]]) -> list[str]:
    """Start every target at once; return the full traceback of each failure. Fails on a hang."""
    errors: list[str] = []
    guard = threading.Lock()
    start = threading.Barrier(len(targets))

    def wrap(fn: Callable[[], None]) -> Callable[[], None]:
        def run() -> None:
            start.wait()
            try:
                fn()
            except BaseException:
                with guard:
                    errors.append(traceback.format_exc())
        return run

    threads = [threading.Thread(target=wrap(fn), daemon=True) for fn in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(JOIN_TIMEOUT)
    hung = [t.name for t in threads if t.is_alive()]
    assert not hung, f"threads still running after {JOIN_TIMEOUT}s (deadlock?): {hung}"
    return errors


# Known, separate Windows defect (not thread safety): Path.resolve() can return the extended "\\?\C:\..." form while a
# file is being replaced, and Layout.abs then wrongly reports a vault path as escaping the vault. It surfaces only
# when check() runs while files are being written. Tracked in issue #9; Layout.abs is deliberately unchanged here.
KNOWN_WINDOWS_PATH_RACE = "ValueError: stored path escapes the vault: "


def known_windows_path_race_only(errors: list[str]) -> bool:
    """True only on Windows and only if every failure's final exception is exactly the known Layout.abs error."""
    return sys.platform == "win32" and bool(errors) and all(
        e.strip().splitlines()[-1].startswith(KNOWN_WINDOWS_PATH_RACE) for e in errors)


def finish(errors: list[str]) -> None:
    """Fail on any error, except an xfail when the only errors are the known Windows Layout.abs race."""
    if known_windows_path_race_only(errors):
        pytest.xfail("known Windows Path.resolve() extended-path race in Layout.abs (issue #9); "
                     f"{len(errors)} check() call(s) hit it")
    assert not errors, "\n".join(errors)


def manifest_ids(home: Path, collection: str = "default") -> set[str]:
    data = json.loads((home / "collections" / collection / "collection.json").read_text(encoding="utf-8"))
    return {d["id"] for d in data["documents"]}


def assert_consistent(v: Vault, home: Path, expected_docs: int, collection: str = "default") -> None:
    ids = {d.id for d in v.list_documents(collection)}
    assert len(ids) == expected_docs
    assert manifest_ids(home, collection) == ids
    report = v.check()
    assert report.ok, report.problems


@pytest.mark.parametrize("round_", range(3))
def test_threads_sharing_one_vault_import_concurrently(home: Path, tmp_path: Path, round_: int):
    """The issue #8 reproduction: 6 threads x 8 imports on one instance. Before the fix most imports failed, some
    after committing, and the derived files of those documents were never written."""
    batches = make_files(tmp_path, f"r{round_}", threads=6, per_thread=8)
    with Vault(home) as v:
        errors = run_threads([lambda b=b: [v.import_file(f) for f in b] for b in batches])  # type: ignore[misc]
        assert not errors, "\n".join(errors)
        assert_consistent(v, home, 48)


def test_reads_while_other_threads_write(home: Path, tmp_path: Path, sample_csv: Path):
    with Vault(home) as v:
        seed = v.import_file(sample_csv).document.id
        batches = make_files(tmp_path, "w", threads=3, per_thread=8)
        done = threading.Event()
        writers_left = [len(batches)]
        guard = threading.Lock()

        def writer(batch: list[Path]) -> None:
            try:
                for f in batch:
                    v.import_file(f)
            finally:
                with guard:
                    writers_left[0] -= 1
                    if not writers_left[0]:
                        done.set()

        def reader() -> None:
            while not done.is_set():
                for d in v.list_documents():
                    assert d.sha256 and d.current_version >= 1
                v.get_document(seed)
                v.search("thread")
                v.status()

        errors = run_threads([lambda b=b: writer(b) for b in batches] + [reader] * 3)  # type: ignore[misc]
        assert not errors, "\n".join(errors)
        assert_consistent(v, home, 25)


def test_check_while_other_threads_import(home: Path, tmp_path: Path):
    """check() may report files not written yet while imports run; it must never raise or deadlock."""
    with Vault(home) as v:
        batches = make_files(tmp_path, "c", threads=4, per_thread=6)
        done = threading.Event()

        def importers() -> None:
            inner = run_threads([lambda b=b: [v.import_file(f) for f in b] for b in batches])  # type: ignore[misc]
            done.set()
            assert not inner, "\n".join(inner)

        def checker() -> None:
            while not done.is_set():
                v.check()

        errors = run_threads([importers, checker])
        if not known_windows_path_race_only(errors):
            assert not errors, "\n".join(errors)
        assert_consistent(v, home, 24)  # verified even when the known race was hit
        finish(errors)


def test_other_threads_never_see_uncommitted_or_rolled_back_rows(home: Path):
    with Vault(home) as v:
        inserted = threading.Event()
        seen: list[set[str]] = []

        def writer() -> None:
            with pytest.raises(RuntimeError), v._tx() as c:
                c.execute("INSERT INTO collections(name, description, created_at) VALUES ('ghost', '', 'now')")
                inserted.set()
                threading.Event().wait(0.3)  # give the reader time to try
                raise RuntimeError("abort: roll back")

        def reader() -> None:
            inserted.wait(JOIN_TIMEOUT)
            seen.append({c.name for c in v.list_collections()})

        errors = run_threads([writer, reader])
        assert not errors, "\n".join(errors)
        assert seen == [{"default"}]


class _FailingCommit:
    """Stands in for the connection and makes the next COMMIT fail, as SQLITE_BUSY/IOERR on commit would."""

    def __init__(self, real: sqlite3.Connection) -> None:
        self.real = real
        self.fail_next_commit = True

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
        if sql == "COMMIT" and self.fail_next_commit:
            self.fail_next_commit = False
            raise sqlite3.OperationalError("simulated commit failure")
        return self.real.execute(sql, *args)

    def __getattr__(self, name: str) -> object:
        return getattr(self.real, name)


def test_failed_commit_is_rolled_back_and_the_vault_stays_usable(home: Path, sample_csv: Path):
    with Vault(home) as v:
        real = v._conn
        v._conn = _FailingCommit(real)  # type: ignore[assignment]
        try:
            with pytest.raises(sqlite3.OperationalError, match="simulated"):
                v.create_collection("lost")
            assert not real.in_transaction  # not left open for later statements to join
        finally:
            v._conn = real
        assert "lost" not in {c.name for c in v.list_collections()}
        v.create_collection("kept")
        v.import_file(sample_csv, "kept")
        assert_consistent(v, home, 1, "kept")


def test_manifest_writers_and_checks_across_collections_do_not_deadlock(home: Path, tmp_path: Path):
    with Vault(home) as v:
        v.create_collection("other")
        batches = make_files(tmp_path, "m", threads=4, per_thread=5)
        stop = threading.Event()

        def importer(batch: list[Path], collection: str) -> None:
            for f in batch:
                v.import_file(f, collection)

        def creator() -> None:
            for i in range(10):
                v.create_collection(f"extra-{i}")

        def checker() -> None:
            while not stop.is_set():
                v.check()

        def work() -> None:
            inner = run_threads([lambda b=b, i=i: importer(b, "default" if i % 2 else "other")  # type: ignore[misc]
                                 for i, b in enumerate(batches)] + [creator])
            stop.set()
            assert not inner, "\n".join(inner)

        errors = run_threads([work, checker, checker])
        if not known_windows_path_race_only(errors):
            assert not errors, "\n".join(errors)
        for name in ("default", "other", *(f"extra-{i}" for i in range(10))):
            assert manifest_ids(home, name) == {d.id for d in v.list_documents(name)}
        assert v.check().ok  # verified even when the known race was hit
        finish(errors)


def test_manifest_lock_refuses_to_start_inside_the_database_lock(home: Path):
    """The lock order is enforced, not just documented: manifest lock first, then the database lock."""
    with Vault(home) as v:
        with v._db(), pytest.raises(RuntimeError, match="lock-order"), v._manifest_lock():
            pass
        with v._manifest_lock(), v._db():  # the permitted order
            pass


def test_known_race_filter_never_hides_other_failures(monkeypatch: pytest.MonkeyPatch):
    known = "Traceback ...\nValueError: stored path escapes the vault: 'documents/x/versions/v1.md'\n"
    other = "Traceback ...\nsqlite3.InterfaceError: bad parameter or other API misuse\n"
    monkeypatch.setattr(sys, "platform", "win32")
    assert known_windows_path_race_only([known, known])
    assert not known_windows_path_race_only([])
    assert not known_windows_path_race_only([known, other])
    assert not known_windows_path_race_only(["Traceback ...\nValueError: something else\n"])
    monkeypatch.setattr(sys, "platform", "linux")
    assert not known_windows_path_race_only([known])


def test_connection_is_only_used_through_the_lock():
    """Every use of Vault._conn outside the few lifecycle methods must go through _db/_tx, which hold the lock."""
    allowed = {("vault/store.py", fn) for fn in ("__init__", "close", "_db")}
    offenders = []
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(fn):
                if (isinstance(node, ast.Attribute) and node.attr in ("_conn", "_lock")
                        and (rel, fn.name) not in allowed):
                    offenders.append(f"{rel}:{node.lineno} in {fn.name}() uses .{node.attr}")
    assert not offenders, "use Vault._db() / Vault._tx() instead:\n" + "\n".join(sorted(set(offenders)))
