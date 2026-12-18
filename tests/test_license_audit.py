"""The licence audit must fail closed: unknown, unapproved, changed or undeclared licences are problems."""

from __future__ import annotations

import importlib.util
import json
from email.message import Message
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("license_audit", ROOT / "tools" / "license_audit.py")
assert spec and spec.loader
la = importlib.util.module_from_spec(spec)
spec.loader.exec_module(la)


class FakeDist:
    def __init__(self, name: str, *, expr: str | None = None, lic: str | None = None, classifiers=(), requires=()):
        self.version = "1.0"
        self.requires = list(requires)
        self.metadata = Message()
        self.metadata["Name"] = name
        if expr:
            self.metadata["License-Expression"] = expr
        if lic:
            self.metadata["License"] = lic
        for c in classifiers:
            self.metadata["Classifier"] = c


POLICY = {"allowed": ["MIT", "BSD-3-Clause", "Apache-2.0"], "self": ["localmind"], "packages": {
    "good": {"license": "MIT"},
    "gpl-thing": {"license": "GPL-3.0-only"},
    "no-meta": {"license": "MIT"},
    "no-meta-reviewed": {"license": "MIT", "manual_review": True},
    "dual": {"license": "Apache-2.0 OR GPL-2.0-only"},
    "both": {"license": "MIT AND GPL-3.0-only"},
    "changed": {"license": "MIT"},
    "setuptools": {"license": "MIT"},
}}


def run(*dists: FakeDist) -> list[str]:
    return la.audit(POLICY, {la.norm_name(d.metadata["Name"]): d for d in dists})


def test_reviewed_permissive_package_passes():
    assert run(FakeDist("good", expr="MIT"), FakeDist("localmind", expr="Apache-2.0")) == []


def test_unreviewed_package_fails_even_if_permissive():
    (p,) = run(FakeDist("brand-new", expr="MIT"))
    assert "not in the reviewed inventory" in p


def test_unapproved_licence_fails():
    (p,) = run(FakeDist("gpl-thing", expr="GPL-3.0-only"))
    assert "not in the approved list" in p


def test_missing_metadata_fails_unless_manually_reviewed():
    (p,) = run(FakeDist("no-meta"))
    assert "no recognisable licence" in p
    assert run(FakeDist("no-meta-reviewed")) == []


def test_changed_licence_fails():
    (p,) = run(FakeDist("changed", expr="BSD-3-Clause"))
    assert "reviewed as 'MIT'" in p


def test_or_needs_one_allowed_and_needs_all():
    assert run(FakeDist("dual", expr="Apache-2.0 OR GPL-2.0-only")) == []
    (p,) = run(FakeDist("both", expr="MIT AND GPL-3.0-only"))
    assert "not in the approved list" in p


def test_detection_from_license_field_and_classifiers():
    assert la.detect(FakeDist("x", lic="The MIT License")) == "MIT"
    assert la.detect(FakeDist("x", classifiers=["License :: OSI Approved :: BSD License"])) == "BSD-3-Clause"
    text = "Permission is hereby granted, free of charge, to any person obtaining a copy of this software"
    assert la.detect(FakeDist("x", lic=text)) is None  # licence text, not a licence name


def test_shipped_policy_is_consistent():
    policy = json.loads((ROOT / "tools" / "license-policy.json").read_text(encoding="utf-8"))
    allowed = set(policy["allowed"])
    for name, entry in policy["packages"].items():
        assert la.expression_allowed(entry["license"], allowed), name
        if entry.get("manual_review"):
            assert entry.get("note"), f"{name}: a manual review must say why"


def test_bootstrap_tools_installed_by_venv_are_skipped():
    # setuptools 79 on Python 3.11 runners declares no recognisable licence, and nothing here requires it.
    assert run(FakeDist("setuptools"), FakeDist("pip"), FakeDist("wheel"), FakeDist("good", expr="MIT")) == []


def test_bootstrap_tool_is_audited_once_something_requires_it():
    (p,) = run(FakeDist("setuptools"), FakeDist("good", expr="MIT", requires=["setuptools>=61"]))
    assert p.startswith("setuptools ") and "no recognisable licence" in p
    (p,) = run(FakeDist("wheel"), FakeDist("localmind", requires=['wheel; extra == "build"']))
    assert p.startswith("wheel ") and "not in the reviewed inventory" in p


def test_third_party_extra_requirement_does_not_pull_a_tool_in():
    assert run(FakeDist("setuptools"), FakeDist("good", expr="MIT", requires=['setuptools; extra == "dev"'])) == []


def test_bootstrap_tools_do_not_vouch_for_each_other():
    assert run(FakeDist("setuptools"), FakeDist("pip", requires=["setuptools"])) == []


def test_unrecognised_licence_still_fails_for_other_packages():
    (p,) = run(FakeDist("no-meta"), FakeDist("setuptools"))
    assert p.startswith("no-meta ") and "no recognisable licence" in p
