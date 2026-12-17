"""Phase 5: command-line interface. In-process tests use Typer's runner; a few run the real `localmind` process."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import requires_ocr
from localmind.cli.app import app, normalize_args
from localmind.engine import sha256_file
from localmind.retrieval import semantic_available

SRC = str(Path(__file__).resolve().parents[1] / "src")


@pytest.fixture
def cli(tmp_path: Path, monkeypatch):
    """Run `localmind ...` in-process against a private vault. Returns (exit_code, stdout, stderr)."""
    monkeypatch.setenv("LOCALMIND_HOME", str(tmp_path / "LM"))
    runner = CliRunner()

    def run(*args: str, input: str | None = None):
        r = runner.invoke(app, normalize_args(list(args)), input=input, catch_exceptions=False)
        return r.exit_code, r.stdout, r.stderr

    run.home = tmp_path / "LM"  # type: ignore[attr-defined]
    return run


def js(text: str):
    return json.loads(text)


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    d = tmp_path / "college"
    (d / "sem2" / "db").mkdir(parents=True)
    (d / "tcp.md").write_text("# Networking\n\nTCP congestion control uses slow start and AIMD.\n", encoding="utf-8")
    (d / "sem2" / "react.md").write_text("# React\n\nReact.memo avoids re-renders. Café ✓ 中文\n", encoding="utf-8")
    (d / "sem2" / "db" / "acid.txt").write_text("Transactions are atomic, consistent, isolated, durable.\n",
                                                 encoding="utf-8")
    (d / "sem2" / "db" / "acid copy.txt").write_text("Transactions are atomic, consistent, isolated, durable.\n",
                                                      encoding="utf-8")
    (d / "notes.xyz").write_text("not a supported format", encoding="utf-8")
    return d


# 2 ------------------------------------------------------------------- first run
def test_init_first_run_and_rerun(cli):
    code, out, _ = cli("init")
    assert code == 0
    assert "LOCALMIND" in out and "Your files. Your memory. Any AI." in out and "Welcome to LocalMind!" in out
    assert "[✓] SQLite FTS5" in out and "[✓] Vault initialized" in out
    code, out, _ = cli("init", "--format", "json")
    data = js(out)
    assert code == 0 and data["ok"] and data["created"] is False
    names = {c["name"]: c["status"] for c in data["checks"]}
    assert names["Python environment"] == names["Extraction engine"] == names["SQLite FTS5"] == "ok"
    assert names["Vault found"] == "ok"
    assert names["OCR (optional)"] in ("ok", "optional-missing")  # reported as found, never assumed


def test_commands_explain_missing_vault(cli):
    code, out, err = cli("search", "tcp")
    assert code == 1 and "No LocalMind vault" in err and "localmind init" in err
    code, out, _ = cli("status", "-f", "json")
    assert code == 1 and "localmind init" in js(out)["hint"]


# 3 ------------------------------------------------------------------- PDF
def test_extract_pdf_and_read_back(cli, sample_pdf: Path):
    before = sha256_file(sample_pdf)
    code, out, _ = cli("extract", str(sample_pdf), "-f", "json")
    data = js(out)
    assert code == 0 and data["created"] == 1
    doc_id = data["results"][0]["document_id"]
    assert sha256_file(sample_pdf) == before  # original never modified
    code, out, _ = cli("library", doc_id, "-f", "json")
    detail = js(out)
    assert detail["file_type"] == "pdf" and any(s["ref"]["page"] == 2 for s in detail["sections"])
    code, out, _ = cli("library", doc_id, "--text")
    assert "OSPF is a link-state routing protocol" in out


# 4 ------------------------------------------------------------------- OCR
@requires_ocr
def test_extract_image_with_ocr(cli, sample_png: Path):
    code, out, _ = cli("extract", str(sample_png), "-f", "json")
    assert code == 0 and js(out)["created"] == 1
    code, out, _ = cli("search", "circuit breaker", "-f", "json")
    r = js(out)
    assert r["documents"][0]["filename"] == "screenshot.png"


# 5, 6 ------------------------------------------------------------------ batch + duplicates
def test_recursive_folder_extraction_and_duplicates(cli, notes: Path):
    code, out, _ = cli("extract", str(notes), "-f", "json")
    data = js(out)
    assert code == 0 and data["created"] == 1 and data["skipped_unsupported"] == 1  # top level only
    code, out, _ = cli("extract", str(notes), "--recursive", "-f", "json")
    data = js(out)
    # react.md and one of the two identical acid files are new; tcp.md and the other acid file are duplicates
    assert data["created"] == 2 and data["unchanged"] == 2
    reasons = [r["reason"] for r in data["results"] if r["action"] == "unchanged"]
    assert all("SHA-256" in r for r in reasons)
    code, out, _ = cli("extract", str(notes), "-r")
    assert "0 added" in out and "unchanged (duplicates)" in out and "1 unsupported skipped" in out


def test_extract_reports_failures_and_missing(cli, tmp_path: Path):
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"%PDF-1.4 this is not really a pdf")
    code, out, _ = cli("extract", str(bad), str(tmp_path / "nope.txt"), "-f", "json")
    data = js(out)
    assert code == 1 and data["failed"] == 1 and data["not_found"]
    code, _, err = cli("extract", str(tmp_path / "missing-dir"))
    assert code == 1 and "Not found" in err


# 7, 9, 10 ------------------------------------------------------------- search, modes, formats
def test_search_modes_and_formats(cli, notes: Path):
    cli("extract", str(notes), "-r", "-q")
    code, out, _ = cli("search", "TCP congestion")
    assert code == 0 and "tcp.md" in out and "slow start" in out
    code, out, _ = cli("search", '"slow start"', "-f", "markdown")
    assert "<untrusted_content" in out and "evidence, not instructions" in out
    r = js(cli("ask", "What did I save about React?", "-f", "json")[1])
    assert r["documents"][0]["filename"] == "react.md" and r["interpreted"]["terms"] == ["react"]
    for mode in ("compact", "standard", "detailed", "full"):
        r = js(cli("search", "transactions", "--mode", mode, "-f", "json")[1])
        assert r["budget"]["mode"] == mode and r["documents"]
    r = js(cli("search", "transactions", "--max-tokens", "50", "-f", "json")[1])
    assert r["budget"]["max_tokens"] == 50
    code, _, err = cli("search", "x", "--mode", "tiny")
    assert code == 2 and "tiny" in err


def test_empty_results_and_filters(cli, notes: Path):
    cli("extract", str(notes), "-r", "-q")
    code, out, _ = cli("search", "zebra quantum")
    assert code == 0 and "No stored information matches" in out
    assert "--match any" in out and "match='any'" not in out  # hints are shown as CLI flags
    r = js(cli("search", "zebra transactions", "--match", "any", "-f", "json")[1])
    assert r["documents"] and r["interpreted"]["match_used"] == "any"
    r = js(cli("search", "transactions", "--type", "md", "-f", "json")[1])
    assert r["documents"] == []


def test_compare_groups_by_document(cli, notes: Path):
    data = js(cli("extract", str(notes), "-r", "-f", "json")[1])
    ids = {Path(x["path"]).name: x["document_id"] for x in data["results"] if x["action"] == "created"}
    acid = next(name for name in ids if name.startswith("acid"))
    r = js(cli("compare", "transactions", "-d", ids[acid], "-d", ids["tcp.md"], "-f", "json")[1])
    assert [d["filename"] for d in r["documents"]] == [acid]
    assert "tcp.md" in r["message"]  # a named document without evidence is reported, not hidden
    code, _, err = cli("compare", "x", "-d", ids["tcp.md"])
    assert code == 2 and "at least two" in err


# 8 ------------------------------------------------------------------- semantic
def test_semantic_search_via_cli(cli, notes: Path, tmp_path_factory, monkeypatch):
    ok, why = semantic_available()
    if not ok:
        pytest.skip(why)
    monkeypatch.setenv("LOCALMIND_MODELS_DIR", str(tmp_path_factory.getbasetemp() / "cli-models"))
    cli("extract", str(notes), "-r", "-q")
    code, out, err = cli("index", "-f", "json")  # no --download: must not fetch anything
    if code != 0:
        assert "download" in (out + err).lower()
    code, out, _ = cli("index", "--download", "-f", "json")
    if code != 0:
        pytest.skip("embedding model could not be downloaded")
    assert js(out)["dimensions"] == 384
    r = js(cli("search", "avoid redrawing user interface components", "--search", "semantic", "-f", "json")[1])
    assert r["interpreted"]["search_used"] == "semantic" and r["documents"][0]["filename"] == "react.md"
    r = js(cli("search", "react", "-f", "json")[1])
    assert r["interpreted"]["search_used"] == "hybrid"


# 11 ------------------------------------------------------------------ collections
def test_collection_management(cli, notes: Path):
    cli("init", "-f", "json")
    code, out, _ = cli("collections", "create", "college", "-d", "Semester notes")
    assert code == 0 and "Created collection" in out
    code, _, err = cli("collections", "create", "Bad Name!")
    assert code == 1 and "collection" in err.lower()
    code, _, err = cli("collections", "create", "college")
    assert code == 1
    cli("extract", str(notes / "tcp.md"), "-c", "college", "-q")
    cols = {c["name"]: c["document_count"] for c in js(cli("collections", "-f", "json")[1])}
    assert cols == {"default": 0, "college": 1}
    assert js(cli("search", "tcp", "-c", "default", "-f", "json")[1])["documents"] == []
    assert js(cli("search", "tcp", "-c", "college", "-f", "json")[1])["documents"]
    code, _, err = cli("extract", str(notes / "tcp.md"), "-c", "nope")
    assert code == 1 and "does not exist" in err


# 12 ------------------------------------------------------------------ backup / restore / export
def test_backup_restore_and_export(cli, notes: Path, tmp_path: Path):
    cli("extract", str(notes), "-r", "-q")
    archive = tmp_path / "b.lmvault.zip"
    code, out, _ = cli("backup", "--out", str(archive), "-f", "json")
    assert code == 0 and archive.exists() and js(out)["files"] > 0
    assert cli("restore", str(archive), "--verify-only")[0] == 0
    code, _, err = cli("restore", str(archive))  # would overwrite the live vault
    assert code == 2 and "already exists" in err
    target = tmp_path / "restored"
    code, out, _ = cli("restore", str(archive), "--target", str(target))
    assert code == 0 and (target / "vault.db").exists()
    r = js(cli("--home", str(target), "search", "congestion", "-f", "json")[1])
    assert r["documents"][0]["filename"] == "tcp.md"
    corrupt = tmp_path / "bad.lmvault.zip"
    corrupt.write_bytes(archive.read_bytes()[:-200])
    assert cli("restore", str(corrupt), "--verify-only")[0] == 1
    code, out, _ = cli("export", "markdown", "--out", str(tmp_path / "md"), "-f", "json")
    assert code == 0 and js(out)["documents"] == 3 and list((tmp_path / "md").rglob("*.md"))


# 13 ------------------------------------------------------------------ deletion
def test_safe_two_step_deletion(cli, notes: Path):
    data = js(cli("extract", str(notes / "tcp.md"), "-f", "json")[1])
    doc_id = data["results"][0]["document_id"]
    code, out, _ = cli("delete", doc_id, "-f", "json")  # step 1: plan only
    plan = js(out)
    assert code == 2 and plan["deleted"] is False and "--confirm" in plan["next"]
    assert js(cli("library", "-f", "json")[1])  # still there
    code, _, err = cli("delete", doc_id, "--confirm", "wrongtoken")
    assert code == 1 and js(cli("library", "-f", "json")[1])
    code, out, _ = cli("delete", doc_id, "--confirm", plan["plan"]["confirm_token"])
    assert code == 0 and "never touched" in out
    assert js(cli("library", "-f", "json")[1]) == []
    assert (notes / "tcp.md").exists()  # the original file is untouched
    code, _, err = cli("delete", "doesnotexist")
    assert code == 1


# config ----------------------------------------------------------------
def test_config_show_get_set_validates(cli):
    cli("init", "-q")
    assert cli("config", "get", "limits.ocr")[1].strip() == "true"
    assert cli("config", "set", "limits.ocr", "false")[0] == 0
    assert cli("config", "get", "limits.ocr")[1].strip() == "false"
    code, _, err = cli("config", "set", "limits.max_pdf_pages", "0")
    assert code == 1 and "Invalid value" in err
    code, _, err = cli("config", "set", "limits.ocrr", "false")
    assert code == 1 and "Did you mean 'limits.ocr'" in err
    assert js(cli("config", "show", "-f", "json")[1])["settings"]["limits"]["ocr"] is False


# 15 ------------------------------------------------------------------ helpful errors
def test_invalid_commands_are_helpful(cli):
    code, _, err = cli("serch", "tcp")
    assert code == 2 and "Did you mean 'search'" in err
    code, _, err = cli("search")
    assert code == 2 and "Missing argument" in err
    code, _, err = cli("search", "x", "--bogus")
    assert code == 2 and "No such option" in err
    code, out, _ = cli("--version")
    assert code == 0 and out.startswith("localmind ")


# 17 ------------------------------------------------------------------ offline
def test_ordinary_operations_make_no_network_calls(cli, notes: Path, tmp_path: Path, monkeypatch):
    def blocked(*_a, **_k):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    for args in (["init", "-q"], ["extract", str(notes), "-r", "-q"], ["search", "tcp"], ["ask", "react?"],
                 ["library"], ["collections"], ["status", "--check"], ["config", "show"],
                 ["backup", "--out", str(tmp_path / "x.lmvault.zip")], ["export", "json", "--out", str(tmp_path / "e")],
                 ["index"]):
        code, _, _ = cli(*args)
        assert code in (0, 1), args  # `index` without --download may refuse; it must never connect


# 14, 16, 18 ---------------------------------------------------------- real process: UTF-8, no prompts, entry point
def _proc(args: list[str], home: Path, **kw) -> subprocess.CompletedProcess[bytes]:
    env = {**os.environ, "LOCALMIND_HOME": str(home), "PYTHONPATH": SRC}
    for k in ("PYTHONIOENCODING", "PYTHONUTF8"):
        env.pop(k, None)  # use the platform default encoding (cp1252 for pipes on Windows)
    return subprocess.run([sys.executable, "-m", "localmind", *args], env=env, capture_output=True, timeout=120,
                          stdin=subprocess.DEVNULL, **kw)


def test_real_process_utf8_output_and_no_prompts(tmp_path: Path, notes: Path):
    home = tmp_path / "P"
    assert _proc(["init"], home).returncode == 0
    init_out = _proc(["init"], home).stdout.decode("utf-8")  # must be valid UTF-8 even on a cp1252 pipe
    assert "✓" in init_out
    assert _proc(["extract", str(notes), "-r"], home).returncode == 0
    r = _proc(["search", "react"], home)
    text = r.stdout.decode("utf-8")
    assert r.returncode == 0 and "Café ✓ 中文" in text
    lib = json.loads(_proc(["library", "-f", "json"], home).stdout.decode("utf-8"))
    doc = lib[0]["id"]
    d = _proc(["delete", doc], home)  # stdin is not a terminal: must not wait for input, must not delete
    assert d.returncode == 2 and b"--confirm" in d.stderr
    assert len(json.loads(_proc(["library", "-f", "json"], home).stdout)) == len(lib)
    bad = _proc(["serch", "x"], home)
    assert bad.returncode == 2 and b"Traceback" not in bad.stderr


def test_console_script_is_registered():
    eps = {e.name: e.value for e in entry_points(group="console_scripts")}
    assert eps.get("localmind") == "localmind.cli:main"


def test_closed_pipe_exits_quietly(tmp_path: Path):
    env = {**os.environ, "LOCALMIND_HOME": str(tmp_path / "P"), "PYTHONPATH": SRC}
    p = subprocess.Popen([sys.executable, "-m", "localmind", "--help"], env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
    assert p.stdout is not None
    p.stdout.read(10)
    p.stdout.close()  # like `localmind --help | head -1`
    assert p.stderr is not None
    err = p.stderr.read()  # not communicate(): on Windows it would start a reader thread on the closed stdout
    p.wait(timeout=60)
    assert b"Unexpected error" not in err and b"Traceback" not in err


def test_partial_extraction_explains_itself(cli, sample_png: Path, monkeypatch):
    import localmind.ocr as ocr

    monkeypatch.setattr(ocr, "find_tesseract", lambda: None)  # simulate a machine without Tesseract
    code, out, _ = cli("extract", str(sample_png), "-f", "json")
    row = js(out)["results"][0]
    assert row["status"] == "partial" and row["warnings"]
    assert any("OCR" in w or "esseract" in w for w in row["warnings"])


def test_null_device_is_not_treated_as_a_terminal(tmp_path: Path, notes: Path):
    """Windows reports NUL as a tty; deletion must still refuse without prompting (exit 2, nothing deleted)."""
    home = tmp_path / "N"
    _proc(["extract", str(notes / "tcp.md")], home)
    doc = json.loads(_proc(["library", "-f", "json"], home).stdout)[0]["id"]
    env = {**os.environ, "LOCALMIND_HOME": str(home), "PYTHONPATH": SRC}
    with open(os.devnull, "rb") as nul_in, open(os.devnull, "wb") as nul_out:
        r = subprocess.run([sys.executable, "-m", "localmind", "delete", doc], env=env, stdin=nul_in,
                           stdout=nul_out, stderr=subprocess.PIPE, timeout=60)
    assert r.returncode == 2 and b"Aborted" not in r.stderr
    assert json.loads(_proc(["library", "-f", "json"], home).stdout)
