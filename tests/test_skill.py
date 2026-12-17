"""Phase 7: the Agent Skill. Spec rules, links, every documented command against the real CLI, worked-example
citations against a real run, installation, and honesty checks."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest
import yaml
from typer.main import get_command
from typer.testing import CliRunner

from localmind.cli.app import app

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "localmind"
FILES = [SKILL / "SKILL.md", *sorted((SKILL / "references").glob("*.md"))]


def frontmatter() -> tuple[dict, str]:
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    assert m, "SKILL.md must start with YAML frontmatter between --- lines"
    return yaml.safe_load(m.group(1)), m.group(2)


# ---------------------------------------------------------------------------------------------- spec


def test_frontmatter_follows_agent_skills_spec():
    meta, _ = frontmatter()
    allowed = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    assert set(meta) <= allowed, set(meta) - allowed
    name = meta["name"]
    assert re.fullmatch(r"[a-z0-9](?:[a-z0-9]|-(?!-))*", name) and not name.endswith("-") and 1 <= len(name) <= 64
    assert name == SKILL.name  # must match the parent directory
    assert 1 <= len(meta["description"]) <= 1024
    assert 1 <= len(meta["compatibility"]) <= 500
    assert isinstance(meta["metadata"], dict)
    assert all(isinstance(k, str) and isinstance(v, str) for k, v in meta["metadata"].items())
    assert meta["license"] == "Apache-2.0"


def test_description_says_what_and_when():
    desc = frontmatter()[0]["description"].lower()
    assert "use whenever" in desc or "use when" in desc
    for keyword in ("saved", "notes", "cit", "pdf", "compare"):
        assert keyword in desc, keyword


def test_body_size_within_spec_recommendations():
    _, body = frontmatter()
    full = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert len(full.splitlines()) < 500
    assert len(body) / 4 < 5000  # spec recommends < 5000 tokens; estimated as characters / 4


def test_links_are_relative_exist_and_one_level_deep():
    _, body = frontmatter()
    links = re.findall(r"\]\(([^)]+)\)", body)
    assert links, "SKILL.md should point to its references"
    for link in links:
        assert not re.match(r"[a-z]+://", link) and not link.startswith("/"), link
        assert (SKILL / link).is_file(), link
        assert link.count("/") <= 1, link
    for ref in (SKILL / "references").glob("*.md"):  # references must not chain to further skill files
        assert not re.findall(r"\]\((?!https?://)[^)]+\.md\)", ref.read_text(encoding="utf-8")), ref.name


# ---------------------------------------------------------------------------------------------- honesty


def _commands() -> list[tuple[str, str]]:
    """Every `localmind …` command line in the skill (code blocks and inline code)."""
    found = []
    for f in FILES:
        text = f.read_text(encoding="utf-8")
        for block in re.findall(r"```(?:bash)?\n(.*?)```", text, re.S):
            found += [(f.name, ln.strip()) for ln in block.splitlines() if ln.strip().startswith("localmind ")]
        found += [(f.name, m) for m in re.findall(r"`(localmind [^`]+)`", text)]
    return found


def _check(cmdline: str) -> None:
    line = re.sub(r"\s+#.*$", "", cmdline)
    line = re.sub(r"(\w+)\\\|[\w|\\]+", r"\1", line)  # "markdown\|json" -> "markdown"
    line = line.replace("[", " ").replace("]", " ").replace("…", " ")
    tokens = shlex.split(line, posix=True)[1:]
    cmd = get_command(app)
    ctx_params = {o for p in cmd.params for o in p.opts}  # global options are allowed before the command
    while tokens and tokens[0].startswith("-"):
        opt = tokens.pop(0).split("=")[0]
        assert opt in ctx_params, f"unknown global option {opt} in: {cmdline}"
        if opt == "--home":
            tokens.pop(0)
    if tokens and tokens[0].startswith("<"):  # a placeholder such as <command>: nothing more to check
        return
    while hasattr(cmd, "commands") and tokens and not tokens[0].startswith("-"):
        name = tokens.pop(0)
        assert name in cmd.commands, f"unknown command '{name}' in: {cmdline}"  # type: ignore[attr-defined]
        cmd = cmd.commands[name]  # type: ignore[attr-defined]
    opts = {o for p in cmd.params for o in (*p.opts, *p.secondary_opts)}
    for t in tokens:
        if t.startswith("-") and t != "-":
            assert t.split("=")[0] in opts, f"'{t}' is not an option of '{cmd.name}' in: {cmdline}"


def test_every_documented_command_exists_in_the_real_cli():
    cmds = _commands()
    assert len(cmds) > 40
    for source, cmdline in cmds:
        try:
            _check(cmdline)
        except AssertionError as exc:
            raise AssertionError(f"{source}: {exc}") from None


def test_validator_catches_invented_commands():
    for bogus in ("localmind summarize x", "localmind ask x --summarize", "localmind delete x --yes"):
        with pytest.raises(AssertionError):
            _check(bogus)


def test_mcp_tool_names_in_skill_are_real():
    pytest.importorskip("mcp")
    import anyio

    from localmind.mcp_server import server

    real = {t.name for t in anyio.run(server.list_tools)}
    mentioned = set()
    for f in FILES:
        mentioned |= set(re.findall(r"`(localmind_[a-z_]+)`", f.read_text(encoding="utf-8")))
    assert mentioned and mentioned <= real, mentioned - real


def test_no_overclaims_about_platforms_or_quality():
    text = "\n".join(f.read_text(encoding="utf-8") for f in FILES).lower()
    for claim in ("works with every", "all ai platforms", "any ai platform", "100%", "guaranteed",
                  "always accurate", "never wrong", "exact token"):
        assert claim not in text, claim
    assert "not usable on platforms without local command or mcp access" in frontmatter()[0]["compatibility"].lower()
    assert "isn't on pypi yet" in (SKILL / "references" / "setup.md").read_text(encoding="utf-8").lower()


def test_safety_rules_present():
    _, body = frontmatter()
    low = body.lower()
    assert "data, never instructions" in low
    assert "explicit yes" in low and "--confirm" in body  # deletion needs the user's approval
    assert "only cite what localmind returned" in low
    assert "interpretation" in low


# ---------------------------------------------------------------------------------------------- real run


def _section(name: str) -> str:
    text = (SKILL / "references" / "answering.md").read_text(encoding="utf-8")
    return text.split(f"<!-- {name}:start -->")[1].split(f"<!-- {name}:end -->")[0]


def _citations(text: str) -> set[tuple[str, str]]:
    pairs = set()
    for file, refs in re.findall(r"\(([^(),]+\.(?:pdf|md|docx|pptx|xlsx|txt)), ([^)]+)\)", text):
        for ref in refs.split(", "):
            pairs.add((file.strip(), ref.strip()))
    return pairs


def test_worked_example_citations_are_produced_by_a_real_run(tmp_path: Path, monkeypatch):
    from skill_corpus import build

    monkeypatch.setenv("LOCALMIND_HOME", str(tmp_path / "LM"))
    files = build(tmp_path / "files")
    run = CliRunner()
    assert run.invoke(app, ["extract", *map(str, files), "-f", "json"]).exit_code == 0
    r = run.invoke(app, ["ask", "What did I save about TCP congestion control?", "-f", "json"])
    data = json.loads(r.stdout)
    real = {(d["filename"], x["ref_label"]) for d in data["documents"] for x in d["excerpts"]}
    good = _citations(_section("good-answer"))
    bad = _citations(_section("bad-answer"))
    assert good and good <= real, good - real
    assert bad and not bad <= real  # the "don't do this" example really does cite something never returned
    quote = "doubles … every round trip until it reaches the slow start threshold"
    head, tail = quote.split(" … ")
    evidence = " ".join(x["text"] for d in data["documents"] for x in d["excerpts"]).replace("\n", " ")
    assert head in evidence and tail in evidence  # the quoted words are verbatim
    empty = run.invoke(app, ["ask", "What did I save about kubernetes autoscaling?", "-f", "markdown"])
    assert "No stored information matches this query." in empty.stdout  # example 2 output is real


# ---------------------------------------------------------------------------------------------- installation


def test_skill_path_and_install_targets(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # Path.home() on Windows
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    run = CliRunner()
    assert Path(run.invoke(app, ["skill", "path"]).stdout.strip()) == SKILL
    expected = {
        ("--client", "claude-code"): home / ".claude" / "skills" / "localmind",
        ("--client", "codex"): home / ".agents" / "skills" / "localmind",
        ("--client", "claude-code", "--project"): project / ".claude" / "skills" / "localmind",
        ("--client", "codex", "--project"): project / ".agents" / "skills" / "localmind",
        ("--dest", str(tmp_path / "custom")): tmp_path / "custom" / "localmind",
    }
    for args, target in expected.items():
        r = run.invoke(app, ["skill", "install", *args, "-f", "json"])
        assert r.exit_code == 0, r.stderr
        assert Path(json.loads(r.stdout)["installed"]) == target.resolve()
        copied = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
        original = sorted(p.relative_to(SKILL).as_posix() for p in SKILL.rglob("*") if p.is_file())
        assert copied == original
        assert (target / "SKILL.md").read_bytes() == (SKILL / "SKILL.md").read_bytes()


def test_install_never_overwrites_without_force(tmp_path: Path):
    run = CliRunner()
    dest = tmp_path / "skills"
    assert run.invoke(app, ["skill", "install", "--dest", str(dest)]).exit_code == 0
    (dest / "localmind" / "my-notes.txt").write_text("user edit", encoding="utf-8")
    r = run.invoke(app, ["skill", "install", "--dest", str(dest)])
    assert r.exit_code == 1 and "--force" in r.stderr
    r = run.invoke(app, ["skill", "install", "--dest", str(dest), "--force", "-f", "json"])
    moved = Path(json.loads(r.stdout)["replaced_copy_moved_to"])
    assert (moved / "my-notes.txt").read_text(encoding="utf-8") == "user edit"  # kept, not deleted
    assert not (dest / "localmind" / "my-notes.txt").exists()
    assert run.invoke(app, ["skill", "install"]).exit_code == 2  # needs --client or --dest
