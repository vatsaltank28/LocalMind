"""Cross-OS backup/restore check (Phase 8.2.2). CI makes a backup on every OS, then restores every backup on every OS.

    python tools/portability_check.py make   --out DIR      # vault + backup + expected.json in DIR
    python tools/portability_check.py verify --from DIR...  # restore each backup here and compare

``verify`` checks the archive checksums, SQLite's integrity check, the vault's own check, document identity and
search results, then that the restored vault still accepts imports and recognises known content.
"""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from localmind.vault import Vault, backup, restore, verify_backup

FILES = {
    "notes/Café ✓ 中文.md": "# Café notes\n\nCongestion window doubles each round trip. 中文 ✓\n",
    "notes/résumé (v2).md": "# Résumé\n\nPortable vaults move between Windows, Linux and macOS.\n",
    "data/budget.csv": "item,cost\nlaptops,4200\ntraining,900\n",
}
QUERIES = ["congestion", "portable", "laptops"]


def make(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="lm port src ") as tmp:
        src = Path(tmp)
        with Vault(src / "Vault ✓") as v:
            v.create_collection("college")
            for rel, text in FILES.items():
                f = src / rel
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(text, encoding="utf-8", newline="\n")
                v.import_file(f, "college" if rel.endswith(".md") else None)
            info = backup(v, out / "vault.lmvault.zip")
            expected = {
                "made_on": f"{platform.system()} {platform.machine()} Python {platform.python_version()}",
                "vault_id": v.status().vault_id,
                "documents": sorted((d.id, d.filename, d.collection) for d in v.list_documents()),
                "search": {q: [h.document_id for h in v.search(q)] for q in QUERIES},
            }
    (out / "expected.json").write_text(json.dumps(expected, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"made {info.path} ({info.files} files, {info.bytes} bytes) on {expected['made_on']}")


def verify(src: Path) -> list[str]:
    expected = json.loads((src / "expected.json").read_text(encoding="utf-8"))
    archive = src / "vault.lmvault.zip"
    problems: list[str] = []
    verify_backup(archive)  # manifest + every member's SHA-256
    with tempfile.TemporaryDirectory(prefix="lm restore ") as tmp:
        target = restore(archive, Path(tmp) / "Restored ✓ vault")
        with closing(sqlite3.connect(target / "vault.db")) as c:
            integrity = c.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            problems.append(f"SQLite integrity_check: {integrity}")
        with Vault(target, create=False) as v:
            report = v.check()
            if not report.ok:
                problems.append(f"vault check: {report.problems}")
            if v.status().vault_id != expected["vault_id"]:
                problems.append("vault id changed")
            docs = sorted([d.id, d.filename, d.collection] for d in v.list_documents())
            if docs != expected["documents"]:
                problems.append(f"documents differ: {docs} != {expected['documents']}")
            for q, ids in expected["search"].items():
                got = [h.document_id for h in v.search(q)]
                if got != ids:
                    problems.append(f"search {q!r}: {got} != {ids}")
            # still writable here, and content identity survives the move between machines
            again = Path(tmp) / "Café ✓ 中文.md"
            again.write_text(FILES["notes/Café ✓ 中文.md"], encoding="utf-8", newline="\n")
            if v.import_file(again, "college").action != "unchanged":
                problems.append("re-import of known content was not recognised")
            fresh = Path(tmp) / "new here.md"
            fresh.write_text("# New\n\nwritten after restore\n", encoding="utf-8")
            if v.import_file(fresh).action != "created" or not v.check().ok:
                problems.append("restored vault does not accept new imports")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("make").add_argument("--out", type=Path, required=True)
    sub.add_parser("verify").add_argument("--from", dest="sources", type=Path, nargs="+", required=True)
    args = ap.parse_args()
    if args.cmd == "make":
        make(args.out)
        return 0
    here = f"{platform.system()} {platform.machine()}"
    failed = 0
    for src in args.sources:
        made_on = json.loads((src / "expected.json").read_text(encoding="utf-8"))["made_on"]
        problems = verify(src)
        status = "OK  " if not problems else "FAIL"
        print(f"{status} backup made on {made_on} -> restored on {here}")
        for p in problems:
            print(f"     {p}")
        failed += bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
