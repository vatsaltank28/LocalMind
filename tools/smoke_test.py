"""Post-install smoke test. Run it with the Python of a clean environment where the built wheel is installed:

    <venv>/bin/python tools/smoke_test.py [--expect-mcp | --expect-no-mcp]

It uses the installed `localmind` command (never the source tree) and a temporary vault. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NOTE = "Café ✓ 中文: slow start doubles the congestion window every round trip.\n"


def localmind() -> list[str]:
    exe = shutil.which("localmind", path=str(Path(sys.executable).parent))
    if exe is None:
        raise SystemExit("FAIL: the localmind command is not installed next to this Python")
    return [exe]


def run(args: list[str], env: dict[str, str], expect: int = 0, stdin: str | None = None) -> subprocess.CompletedProcess:
    p = subprocess.run(localmind() + args, env=env, capture_output=True, text=True, encoding="utf-8",
                       input=stdin, timeout=180)
    if p.returncode != expect:
        raise SystemExit(f"FAIL: localmind {' '.join(args)} exited {p.returncode} (expected {expect})\n"
                         f"stdout: {p.stdout}\nstderr: {p.stderr}")
    print(f"ok   localmind {' '.join(args)}")
    return p


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--expect-mcp", action="store_true")
    g.add_argument("--expect-no-mcp", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]  # this script's own output only
    with tempfile.TemporaryDirectory(prefix="localmind smoke ünï ") as tmp:  # spaces and non-ASCII on purpose
        root = Path(tmp)
        env = {**os.environ, "LOCALMIND_HOME": str(root / "vault"), "PYTHONIOENCODING": "utf-8"}
        note = root / "notes ✓" / "tcp notes.md"
        note.parent.mkdir()
        note.write_text("# TCP\n\n" + NOTE, encoding="utf-8")
        original = note.read_bytes()

        assert run(["--version"], env).stdout.strip()
        run(["init"], env)
        data = json.loads(run(["extract", str(note.parent), "--recursive", "-f", "json"], env).stdout)
        assert data["created"] == 1, data
        assert note.read_bytes() == original, "the original file was modified"
        ans = json.loads(run(["ask", "What did I note about slow start?", "-f", "json"], env).stdout)
        excerpt = ans["documents"][0]["excerpts"][0]
        assert "Café ✓ 中文" in excerpt["text"] and excerpt["ref_label"], excerpt
        assert json.loads(run(["status", "-f", "json"], env).stdout)["documents"] == 1
        dest = root / "skills"
        run(["skill", "install", "--dest", str(dest)], env)
        assert (dest / "localmind" / "SKILL.md").is_file()

        if a.expect_no_mcp:
            p = run(["serve"], env, expect=1)
            assert "localmind[mcp]" in p.stderr, p.stderr
        if a.expect_mcp:  # a real initialize + tools/list over stdio, with only the standard library
            msgs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-11-25", "capabilities": {},
                    "clientInfo": {"name": "smoke", "version": "0"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            ]
            p = subprocess.run(localmind() + ["serve", "--allow-dir", str(note.parent)], env=env, text=True,
                               encoding="utf-8", capture_output=True, timeout=120,
                               input="".join(json.dumps(m) + "\n" for m in msgs))
            replies = {r.get("id"): r for r in (json.loads(x) for x in p.stdout.splitlines() if x.strip())}
            tools = {t["name"] for t in replies.get(2, {}).get("result", {}).get("tools", [])}
            if "localmind_ask" not in tools or len(tools) != 16:
                raise SystemExit(f"FAIL: MCP tools/list returned {sorted(tools)}\nstderr: {p.stderr}")
            print(f"ok   localmind serve: initialize + tools/list ({len(tools)} tools)")
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
