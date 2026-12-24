"""Post-install smoke test. Run it with the Python of a clean environment where the built wheel is installed:

    <venv>/bin/python tools/smoke_test.py [--expect-mcp | --expect-no-mcp]

It uses the installed `localmind` command (never the source tree) and a temporary vault. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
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


def mcp_check(serve: list[str], env: dict[str, str], artifacts: Path | None) -> None:
    """Drive `localmind serve` like a real MCP client: send one message, wait for its reply, then the next.

    stdin is closed only after the last expected reply. On failure the raw server stdout and stderr are saved to
    ``artifacts`` (if given) and the script exits with an error.
    """
    proc = subprocess.Popen(serve, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8")
    assert proc.stdin and proc.stdout and proc.stderr
    raw: list[str] = []
    err: list[str] = []
    lines: queue.Queue[str | None] = queue.Queue()

    def pump_out() -> None:
        for line in proc.stdout:  # type: ignore[union-attr]
            raw.append(line)
            lines.put(line)
        lines.put(None)  # end of output

    def pump_err() -> None:
        err.extend(proc.stderr)  # type: ignore[arg-type]

    threads = [threading.Thread(target=pump_out, daemon=True), threading.Thread(target=pump_err, daemon=True)]
    for t in threads:
        t.start()

    def fail(why: str) -> None:
        proc.kill()
        proc.wait(timeout=30)
        for t in threads:
            t.join(timeout=5)
        if artifacts:
            artifacts.mkdir(parents=True, exist_ok=True)
            (artifacts / "mcp-stdout.txt").write_text("".join(raw), encoding="utf-8")
            (artifacts / "mcp-stderr.txt").write_text("".join(err), encoding="utf-8")
        raise SystemExit(f"FAIL: MCP smoke check: {why}\nexit code: {proc.returncode}\n"
                         f"raw stdout:\n{''.join(raw)}\nstderr:\n{''.join(err)}")

    def send(msg: dict) -> None:
        try:
            proc.stdin.write(json.dumps(msg) + "\n")  # type: ignore[union-attr]
            proc.stdin.flush()  # type: ignore[union-attr]
        except OSError as exc:
            fail(f"could not send {msg.get('method')}: {exc}")

    def reply(msg_id: int, timeout: float = 60) -> dict:
        while True:
            try:
                line = lines.get(timeout=timeout)
            except queue.Empty:
                fail(f"no reply to request {msg_id} within {timeout:.0f}s")
                raise
            if line is None:
                fail(f"server closed its output before replying to request {msg_id}")
                raise AssertionError
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                fail(f"server wrote a non-JSON line: {line!r}")
                raise
            if data.get("id") == msg_id:
                if "error" in data:
                    fail(f"request {msg_id} returned an error: {data['error']}")
                return data["result"]

    send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "0"}}})
    info = reply(1)
    print(f"ok   MCP initialize: {info.get('serverInfo', {}).get('name')} "
          f"{info.get('serverInfo', {}).get('version')}, protocol {info.get('protocolVersion')}")
    send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = {t["name"] for t in reply(2).get("tools", [])}
    if "localmind_ask" not in tools or len(tools) != 16:
        fail(f"tools/list returned {sorted(tools)}")
    send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
          "params": {"name": "localmind_search", "arguments": {"query": "slow start", "format": "json"}}})
    called = reply(3)
    text = "".join(c.get("text", "") for c in called.get("content", []))
    if called.get("isError") or "tcp notes.md" not in text:
        fail(f"tools/call localmind_search did not find the imported note: {called}")
    print("ok   MCP tools/call localmind_search found the imported note")
    proc.stdin.close()  # only now: every expected reply has arrived; EOF is how clients ask stdio servers to stop
    try:
        code = proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        fail("server did not exit within 30s after its stdin was closed")
        raise
    for t in threads:
        t.join(timeout=5)
    if code != 0:
        fail(f"server exited with code {code} after its stdin was closed")
    print(f"ok   localmind serve: initialize, tools/list ({len(tools)} tools), tools/call, clean exit on EOF")


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--expect-mcp", action="store_true")
    g.add_argument("--expect-no-mcp", action="store_true")
    ap.add_argument("--artifacts", type=Path, help="folder for raw MCP output if the MCP check fails")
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
        forced = json.loads(run(["skill", "install", "--dest", str(dest), "--force", "-f", "json"], env).stdout)
        assert Path(forced["replaced_copy_moved_to"], "SKILL.md").is_file(), forced  # old copy kept aside
        assert not [p for p in dest.iterdir() if ".installing-" in p.name], "staging folder left behind"

        if a.expect_no_mcp:
            p = run(["serve"], env, expect=1)
            assert "localmind-vault[mcp]" in p.stderr, p.stderr
        if a.expect_mcp:
            mcp_check(localmind() + ["serve", "--allow-dir", str(note.parent)], env, a.artifacts)
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
