r"""Layout.abs: stored paths resolve inside the vault, and everything outside it is refused.

On Windows ``Path.resolve()`` can return the extended spelling (``\\?\C:\...``) of a file that is being replaced at that
instant, while the vault home resolves to the plain one (issue #9). The race itself is not reproducible on demand, so
the tests either pass a real extended path or make ``resolve()`` return what it returned in the race.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from localmind.vault.layout import Layout

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="extended and UNC paths exist only on Windows")

STORED = "documents/abc/versions/v1.md"


@pytest.fixture
def layout(tmp_path: Path) -> Layout:
    layout = Layout(tmp_path.resolve() / "vault")
    layout.create()
    stored = layout.home / STORED
    stored.parent.mkdir(parents=True)
    stored.write_text("inside", encoding="utf-8")
    (tmp_path / "secret.md").write_text("outside", encoding="utf-8")
    (tmp_path / "vault-other").mkdir()  # shares the vault's name as a prefix
    (tmp_path / "vault-other" / "secret.md").write_text("outside", encoding="utf-8")
    return layout


def _refused(layout: Layout, rel: str) -> None:
    with pytest.raises(ValueError, match="escapes the vault"):
        layout.abs(rel)


def _resolve_returns(monkeypatch: pytest.MonkeyPatch, home: str, candidate: str) -> Layout:
    """A vault at ``home`` whose stored path resolves to ``candidate``, without touching the disk or network."""
    vault = Path(home)
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self if self == vault else Path(candidate))
    return Layout(vault)


# -------------------------------------------------------------------------------------------- every platform


def test_stored_path_resolves_inside_the_vault(layout: Layout):
    assert layout.abs(STORED).read_text(encoding="utf-8") == "inside"


def test_stored_path_need_not_exist_yet(layout: Layout):
    assert layout.abs("documents/new/v1.md") == layout.home / "documents" / "new" / "v1.md"


@pytest.mark.parametrize(
    "rel", ["../secret.md", "documents/../../secret.md", "../missing.md", "../vault-other/secret.md"]
)
def test_traversal_is_refused(layout: Layout, rel: str):
    _refused(layout, rel)


def test_absolute_path_outside_is_refused(layout: Layout):
    _refused(layout, str(layout.home.parent / "secret.md"))


def test_file_symlink_pointing_outside_is_refused(layout: Layout):
    link = layout.documents / "link.md"
    try:
        link.symlink_to(layout.home.parent / "secret.md")
    except OSError:
        pytest.skip("creating symlinks needs Developer Mode or admin rights on this system")
    _refused(layout, "documents/link.md")


def test_directory_link_pointing_outside_is_refused(layout: Layout):
    link, target = layout.documents / "link", layout.home.parent / "vault-other"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:  # Windows without symlink rights: a junction needs none
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    _refused(layout, "documents/link/secret.md")


# ------------------------------------------------------------------------------------- Windows path spellings


@windows_only
def test_real_extended_path_inside_the_vault_is_accepted(layout: Layout):
    found = layout.abs("\\\\?\\" + str(layout.home / STORED))
    assert found.read_text(encoding="utf-8") == "inside"


@windows_only
@pytest.mark.parametrize("outside", ["secret.md", "vault-other/secret.md", "missing.md"])
def test_real_extended_path_outside_is_refused(layout: Layout, outside: str):
    _refused(layout, "\\\\?\\" + str(layout.home.parent / outside))


@windows_only
@pytest.mark.parametrize(
    ("home", "candidate"),
    [
        (r"C:\data\vault", r"\\?\C:\data\vault\documents\v1.md"),  # what the race in issue #9 returned
        (r"\\?\C:\data\vault", r"C:\data\vault\documents\v1.md"),
        (r"\\?\C:\data\vault", r"\\?\C:\data\vault\documents\v1.md"),
        (r"C:\data\vault", r"\\?\c:\DATA\vault\documents\v1.md"),
        (r"\\server\share\vault", r"\\server\share\vault\documents\v1.md"),
        (r"\\server\share\vault", r"\\?\UNC\server\share\vault\documents\v1.md"),
        (r"\\?\UNC\server\share\vault", r"\\server\share\vault\documents\v1.md"),
        (r"\\server\share\vault", r"\\?\unc\server\share\vault\documents\v1.md"),
    ],
)
def test_inside_path_is_accepted_in_either_spelling(monkeypatch: pytest.MonkeyPatch, home: str, candidate: str):
    # The resolved path is returned as it is: only the comparison ignores the spelling.
    assert str(_resolve_returns(monkeypatch, home, candidate).abs("documents/v1.md")) == candidate


@windows_only
@pytest.mark.parametrize(
    ("home", "candidate"),
    [
        (r"C:\data\vault", r"\\?\C:\data\secret.md"),
        (r"C:\data\vault", r"\\?\C:\data\vault-other\secret.md"),
        (r"C:\data\vault", r"\\?\D:\data\vault\v1.md"),
        (r"C:\data\vault", r"\\?\C:\data\vault\..\secret.md"),  # Windows takes ".." literally after \\?\
        (r"C:\data\vault", r"\\?\UNC\server\share\data\vault\v1.md"),
        (r"C:\data\vault", r"\\server\share\data\vault\v1.md"),
        (r"C:\data\vault", r"\\?\GLOBALROOT\Device\HarddiskVolume1\data\vault\v1.md"),
        (r"C:\data\vault", r"\\.\C:\data\vault\v1.md"),
        (r"\\server\share\vault", r"\\?\UNC\server\share\secret.md"),
        (r"\\server\share\vault", r"\\?\UNC\server\other\vault\v1.md"),
        (r"\\server\share\vault", r"\\?\UNC\elsewhere\share\vault\v1.md"),
        (r"\\server\share\vault", r"\\?\C:\server\share\vault\v1.md"),
    ],
)
def test_outside_path_is_refused_in_any_spelling(monkeypatch: pytest.MonkeyPatch, home: str, candidate: str):
    _refused(_resolve_returns(monkeypatch, home, candidate), "documents/v1.md")
