"""Release metadata stays consistent: one version everywhere, honest classifier, notices shipped."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

import localmind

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
