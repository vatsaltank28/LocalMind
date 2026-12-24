"""Release metadata stays consistent: one version everywhere, honest classifier, notices shipped."""

from __future__ import annotations

import re
import tomllib
from importlib.metadata import packages_distributions, version
from pathlib import Path

import yaml

import localmind
from localmind.errors import install_command

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def _skill_metadata() -> dict:
    text = (ROOT / "skills" / "localmind" / "SKILL.md").read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m
    return yaml.safe_load(m.group(1))["metadata"]


def test_package_and_skill_versions_match():
    """pyproject.toml is the reference; the package and the Agent Skill must carry the same version."""
    version = PROJECT["version"]
    assert localmind.__version__ == version
    assert _skill_metadata()["version"] == version


def test_development_status_is_alpha():
    statuses = [c for c in PROJECT["classifiers"] if c.startswith("Development Status")]
    assert statuses == ["Development Status :: 3 - Alpha"]


def test_licence_files_and_notices_are_declared():
    assert PROJECT["license"] == "Apache-2.0"
    assert PROJECT["license-files"] == ["LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"]
    for name in PROJECT["license-files"]:
        assert (ROOT / name).is_file()


def test_unreleased_version_is_not_presented_as_released():
    """While the version is a development version, the changelog keeps everything under [Unreleased]."""
    if ".dev" not in PROJECT["version"]:
        return
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]" in changelog
    assert not re.search(r"^## \[\d", changelog, re.M)  # no dated release sections yet


def test_distribution_is_renamed_but_import_and_command_are_not():
    assert PROJECT["name"] == "localmind-vault"
    assert PROJECT["scripts"] == {"localmind": "localmind.cli:main"}
    assert version("localmind-vault") == localmind.__version__
    assert "localmind-vault" in packages_distributions()["localmind"]


def test_no_install_command_points_to_the_unrelated_pypi_project():
    """`pip install localmind` would fetch someone else's package, with or without extras."""
    wrong = re.compile(r"pip install[^\n`#]*?[ \"']localmind(?![\w/-])|\blocalmind\[")
    assert wrong.search('pip install "localmind[mcp]"') and wrong.search("pip install -U localmind")
    assert not wrong.search(install_command("mcp"))
    assert "localmind-vault[mcp] @ git+https://github.com/" in install_command("mcp")  # not on PyPI either
    files = [ROOT / "pyproject.toml", ROOT / "README.md", *(ROOT / "src").rglob("*.py")]
    files += [p for d in ("docs", "skills") for p in (ROOT / d).rglob("*.md")]
    assert not [(p.name, m.group(0)) for p in files for m in wrong.finditer(p.read_text(encoding="utf-8"))]
