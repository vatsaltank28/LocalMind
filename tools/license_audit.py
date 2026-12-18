"""Dependency licence audit. Standard library only, so it runs inside any clean virtual environment.

Run it with the Python of the environment to check:

    <venv>/bin/python tools/license_audit.py            # audit; exit 1 on any problem
    <venv>/bin/python tools/license_audit.py --report   # list what was detected, change nothing

Policy (tools/license-policy.json):
- ``allowed``: the licences approved for LocalMind's dependencies (SPDX identifiers).
- ``packages``: the reviewed inventory. Every installed distribution must be listed with its reviewed licence.

A distribution fails the audit when:
- it is not in the reviewed inventory (a new dependency must be reviewed first);
- its reviewed licence is not in ``allowed``;
- the licence its metadata declares differs from the reviewed one (the licence may have changed: review again);
- its metadata declares no recognisable licence and the inventory entry is not marked ``"manual_review": true``.

Packaging tools (``pip``, ``setuptools``, ``wheel``) that ``python -m venv`` puts in an environment by itself are
not LocalMind's dependencies, so they are skipped, but only while no other installed distribution requires them.
Once anything installed depends on one of them, it is audited like every other distribution.

Nothing is ever approved automatically.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from importlib import metadata
from pathlib import Path
from typing import Any

POLICY = Path(__file__).with_name("license-policy.json")

# Common free-text licence names and trove classifiers -> SPDX.
ALIASES = {
    "mit": "MIT", "mit license": "MIT", "the mit license": "MIT", "mit-cmu": "MIT-CMU",
    "bsd": "BSD-3-Clause", "bsd license": "BSD-3-Clause", "new bsd": "BSD-3-Clause",
    "new bsd license": "BSD-3-Clause", "bsd-3-clause": "BSD-3-Clause", "3-clause bsd": "BSD-3-Clause",
    "bsd 3-clause": "BSD-3-Clause", "bsd-2-clause": "BSD-2-Clause", "simplified bsd": "BSD-2-Clause",
    "apache 2.0": "Apache-2.0", "apache-2.0": "Apache-2.0", "apache license 2.0": "Apache-2.0",
    "apache software license": "Apache-2.0", "apache license, version 2.0": "Apache-2.0",
    "apache 2": "Apache-2.0", "apache license version 2.0": "Apache-2.0",
    "isc": "ISC", "isc license": "ISC", "isc license (iscl)": "ISC",
    "psf": "PSF-2.0", "psf-2.0": "PSF-2.0", "python software foundation license": "PSF-2.0",
    "mpl-2.0": "MPL-2.0", "mozilla public license 2.0 (mpl 2.0)": "MPL-2.0",
    "hpnd": "HPND", "historical permission notice and disclaimer (hpnd)": "HPND",
    "unlicense": "Unlicense", "the unlicense (unlicense)": "Unlicense",
    "zpl-2.1": "ZPL-2.1", "zope public license": "ZPL-2.1",
}
CLASSIFIER_PREFIX = "License :: OSI Approved :: "

# Installed by venv/ensurepip, not by LocalMind. Skipped only while nothing installed requires them.
BOOTSTRAP_TOOLS = frozenset({"pip", "setuptools", "wheel"})


def norm_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def to_spdx(text: str) -> str | None:
    t = text.strip()
    if not t:
        return None
    if t.lower() in ALIASES:
        return ALIASES[t.lower()]
    if re.fullmatch(r"[A-Za-z0-9.+-]+(\s+(AND|OR|WITH)\s+[A-Za-z0-9.+-]+)*", t):  # already an SPDX expression
        return t
    return None


def detect(dist: metadata.Distribution) -> str | None:
    md: Any = dist.metadata  # an email.message.Message at runtime
    expr = md.get("License-Expression")
    if expr:
        return to_spdx(expr) or expr.strip()
    lic = md.get("License") or ""
    first = lic.strip().splitlines()[0] if lic.strip() else ""
    if first and len(first) < 80:  # a short name, not the whole licence text
        found = to_spdx(first)
        if found:
            return found
    trove = md.get_all("Classifier") or []
    classifiers = [c[len(CLASSIFIER_PREFIX):] for c in trove if c.startswith(CLASSIFIER_PREFIX)]
    spdx = sorted({s for s in (to_spdx(c) for c in classifiers) if s})
    if len(spdx) == 1:
        return spdx[0]
    if len(spdx) > 1:
        return " OR ".join(spdx)  # dual-licensed per classifiers
    return None


def expression_allowed(expr: str, allowed: set[str]) -> bool:
    """`A OR B` needs one allowed option; `A AND B` needs all; `X WITH exception` checks X."""
    expr = expr.replace("(", " ").replace(")", " ")
    return any(all(re.split(r"\s+WITH\s+", part.strip())[0] in allowed for part in re.split(r"\s+AND\s+", alt))
               for alt in re.split(r"\s+OR\s+", expr))


def installed() -> dict[str, metadata.Distribution]:
    dists: dict[str, metadata.Distribution] = {}
    for d in metadata.distributions():
        md: Any = d.metadata
        name = md.get("Name")
        if name:
            dists.setdefault(norm_name(name), d)
    return dists


def required_names(dists: dict[str, metadata.Distribution], selves: set[str]) -> set[str]:
    """Names any installed distribution (other than the bootstrap tools themselves) declares in Requires-Dist.

    For third-party packages, requirements limited to one of their extras are left out (those extras are not what
    LocalMind installs); for LocalMind itself every requirement counts, extras included. Other environment markers
    are not evaluated, so a requirement counts even when its marker would exclude it: when unsure, audit.
    """
    names: set[str] = set()
    for name, dist in dists.items():
        if name in BOOTSTRAP_TOOLS:
            continue
        for req in dist.requires or []:
            spec, _, marker = req.partition(";")
            if "extra" in marker and name not in selves:
                continue
            m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
            if m:
                names.add(norm_name(m.group(1)))
    return names


def audit(policy: dict, dists: dict[str, metadata.Distribution]) -> list[str]:
    allowed = set(policy["allowed"])
    reviewed = {norm_name(k): v for k, v in policy["packages"].items()}
    ignore = {norm_name(n) for n in policy.get("self", [])}
    skip = ignore | (BOOTSTRAP_TOOLS - required_names(dists, ignore))
    problems = []
    for name, dist in sorted(dists.items()):
        if name in skip:
            continue
        found = detect(dist)
        entry = reviewed.get(name)
        if entry is None:
            problems.append(f"{name} {dist.version}: not in the reviewed inventory (declares {found or 'no licence'})")
            continue
        if not expression_allowed(entry["license"], allowed):
            problems.append(f"{name}: reviewed licence {entry['license']} is not in the approved list")
        if found is None:
            if not entry.get("manual_review"):
                problems.append(f"{name} {dist.version}: no recognisable licence in its metadata; review it manually")
        elif found != entry["license"]:
            problems.append(f"{name} {dist.version}: declares {found!r} but was reviewed as {entry['license']!r}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--policy", type=Path, default=POLICY)
    ap.add_argument("--report", action="store_true", help="list detected licences and exit 0")
    args = ap.parse_args(argv)
    dists = installed()
    if args.report:
        for name, d in sorted(dists.items()):
            print(f"{name}\t{d.version}\t{detect(d) or '?'}")
        return 0
    policy = json.loads(args.policy.read_text(encoding="utf-8"))
    problems = audit(policy, dists)
    for p in problems:
        print(f"FAIL {p}")
    print(f"{len(dists)} distributions checked, {len(problems)} problem(s) "
          f"(Python {sys.version.split()[0]}, {sys.platform})")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
