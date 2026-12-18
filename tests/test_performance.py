"""Scaling regressions, checked by counting work (SQL statements, manifest writes), never by timing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from localmind.errors import LocalMindError
from localmind.service import import_paths
from localmind.vault import Vault


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    d = tmp_path / "notes"
    d.mkdir()
    for i in range(30):
        (d / f"n{i:02}.md").write_text(f"# Note {i}\n\nTCP slow start note {i}.\n", encoding="utf-8")
    return d


@pytest.fixture
def vault(tmp_path: Path):
    v = Vault(tmp_path / "LM")
    yield v
    v.close()


def _count_statements(v: Vault, fn) -> int:
    seen: list[str] = []
    v._conn.set_trace_callback(seen.append)
    try:
        fn()
    finally:
        v._conn.set_trace_callback(None)
    return len(seen)


def test_listing_uses_a_constant_number_of_queries(vault: Vault, notes: Path):
    files = sorted(notes.iterdir())
    for f in files[:5]:
        vault.import_file(f)
    small = _count_statements(vault, vault.list_documents)
    for f in files[5:]:
        vault.import_file(f)
    large = _count_statements(vault, vault.list_documents)
    assert small == large  # independent of the number of documents (was one query per document)


def test_single_query_listing_matches_per_document_records(vault: Vault, notes: Path):
    for f in sorted(notes.iterdir())[:8]:
        vault.import_file(f)
    vault.import_file(notes / "n00.md", reprocess=True)  # a second version, so counts differ per document
    listed = vault.list_documents()
    assert [d.model_dump() for d in listed] == [vault._record(d.id).model_dump() for d in listed]
    assert next(d for d in listed if d.filename == "n00.md").version_count == 2


def test_batch_import_writes_each_manifest_once(vault: Vault, notes: Path, monkeypatch):
    import localmind.vault.store as store

    writes: list[str] = []
    real = store.atomic_write_text

    def spy(path, text):
        if Path(path).name == "collection.json":
            writes.append(str(path))
        return real(path, text)

    monkeypatch.setattr(store, "atomic_write_text", spy)
    report = import_paths(vault, [notes])
    assert report.created == 30
    assert len(writes) == 1  # was once per imported file
    manifest = json.loads(Path(writes[0]).read_text(encoding="utf-8"))
    assert {d["id"] for d in manifest["documents"]} == {d.id for d in vault.list_documents()}


def test_batch_writes_manifest_even_when_it_fails_part_way(vault: Vault, notes: Path):
    files = sorted(notes.iterdir())
    with pytest.raises(RuntimeError), vault.batch():
        vault.import_file(files[0])
        vault.import_file(files[1])
        raise RuntimeError("interrupted")
    manifest = vault.layout.collections / vault.settings.default_collection / "collection.json"
    assert len(json.loads(manifest.read_text(encoding="utf-8"))["documents"]) == 2
    assert vault.check().ok


def test_nested_batches_write_once_at_the_outer_end(vault: Vault, notes: Path):
    files = sorted(notes.iterdir())
    manifest = vault.layout.collections / vault.settings.default_collection / "collection.json"
    with vault.batch():
        with vault.batch():
            vault.import_file(files[0])
        assert json.loads(manifest.read_text(encoding="utf-8"))["documents"] == []  # still deferred
    assert len(json.loads(manifest.read_text(encoding="utf-8"))["documents"]) == 1


def test_check_detects_and_repairs_a_stale_manifest(vault: Vault, notes: Path):
    """A process killed mid-batch leaves the manifest stale; check() must notice and repair must fix it."""
    files = sorted(notes.iterdir())
    vault.import_file(files[0])
    manifest = vault.layout.collections / vault.settings.default_collection / "collection.json"
    stale = manifest.read_text(encoding="utf-8")
    vault.import_file(files[1])
    manifest.write_text(stale, encoding="utf-8")  # as if the final rewrite never happened
    report = vault.check()
    assert not report.ok and any("stale" in p for p in report.problems)
    fixed = vault.check(repair=True)
    assert fixed.ok and any("collection.json" in r for r in fixed.repaired)
    assert len(json.loads(manifest.read_text(encoding="utf-8"))["documents"]) == 2


def test_document_without_current_version_is_reported_not_hidden(vault: Vault, notes: Path):
    r = vault.import_file(sorted(notes.iterdir())[0])
    with vault._tx() as c:
        c.execute("UPDATE documents SET current_version=99 WHERE id=?", (r.document.id,))
    with pytest.raises(LocalMindError, match="no current version"):
        vault.list_documents()


def test_check_detects_a_manifest_left_stale_by_an_interrupted_reprocessing_batch(vault: Vault, notes: Path):
    """Same document IDs, but the database moved to a new version: the manifest must still be reported stale."""
    files = sorted(notes.iterdir())
    for f in files[:3]:
        vault.import_file(f)
    manifest = vault.layout.collections / vault.settings.default_collection / "collection.json"
    before = manifest.read_text(encoding="utf-8")
    files[0].write_text("# Note 0\n\nChanged: TCP fast retransmit.\n", encoding="utf-8")
    with pytest.raises(KeyboardInterrupt), vault.batch():
        vault.import_file(files[0])  # new version committed; manifest write deferred
        vault._deferred_manifests.clear()  # simulate a kill: the deferred write never happens
        raise KeyboardInterrupt
    assert manifest.read_text(encoding="utf-8") == before  # ids unchanged, content stale
    ids = {d["id"] for d in json.loads(before)["documents"]}
    assert ids == {d.id for d in vault.list_documents()}
    report = vault.check()
    assert not report.ok and any("stale" in p for p in report.problems), report.problems
    assert vault.check(repair=True).ok
    entry = next(d for d in json.loads(manifest.read_text(encoding="utf-8"))["documents"] if d["filename"] == "n00.md")
    assert entry["current_version"] == 2


def test_repair_inside_a_batch_writes_the_manifest_before_returning(vault: Vault, notes: Path):
    files = sorted(notes.iterdir())
    vault.import_file(files[0])
    manifest = vault.layout.collections / vault.settings.default_collection / "collection.json"
    manifest.unlink()
    with vault.batch():
        report = vault.check(repair=True)
        assert any("collection.json" in r for r in report.repaired)
        assert manifest.is_file()  # written now, not deferred to the end of the batch
        assert len(json.loads(manifest.read_text(encoding="utf-8"))["documents"]) == 1
        assert vault.check().ok


def test_manifest_writer_and_checker_share_one_representation(vault: Vault, notes: Path):
    vault.import_file(sorted(notes.iterdir())[0])
    manifest = vault.layout.collections / vault.settings.default_collection / "collection.json"
    expected = vault._manifest_payload(vault.settings.default_collection)
    assert json.loads(manifest.read_text(encoding="utf-8")) == expected
    assert vault.check().ok
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["documents"][0]["filename"] = "renamed.md"  # any field drifting is detected, not only ids
    manifest.write_text(json.dumps(data), encoding="utf-8")
    assert any("stale" in p for p in vault.check().problems)


# ---------------------------------------------------------------------------------------------- keyword search


def _reference_fold(text: str) -> str:
    """fold() exactly as it was before the ASCII fast path (the per-character implementation)."""
    import unicodedata

    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def test_ascii_fold_fast_path_is_exactly_the_old_output():
    import random

    from localmind.retrieval.query import fold

    every_ascii = "".join(chr(i) for i in range(128))
    assert fold(every_ascii) == _reference_fold(every_ascii)
    rng = random.Random(7)  # noqa: S311
    for _ in range(500):
        s = "".join(rng.choice(every_ascii) for _ in range(rng.randint(0, 200)))
        assert fold(s) == _reference_fold(s)


@pytest.mark.parametrize("text", ["Café ÉCOLE naïve", "Straße", "ﬁle ligature", "Ångström", "İstanbul", "中文 ✓",
                                  "e\u0301", "ΣΊΣΥΦΟΣ", "mixed ascii and é"])
def test_non_ascii_folding_is_unchanged(text: str):
    from localmind.retrieval.query import fold

    assert fold(text) == _reference_fold(text)


@pytest.fixture
def search_vault(tmp_path: Path):
    d = tmp_path / "corpus"
    d.mkdir()
    texts = {
        "tcp.md": "# Networking\n\nTCP congestion control uses slow start and AIMD.\n\n## Recovery\n\nFast retransmit.",
        "cafe.md": "# Café notes\n\nThe café serves crème brûlée; naïve résumé of TCP slow start.",
        "db.md": "# Databases\n\nTransaction isolation and commit rollback. Slow queries need an index.",
        "mixed.txt": "Straße and Ångström units. Slow start again, and congestion windows.",
    }
    for name, body in texts.items():
        (d / name).write_text(body, encoding="utf-8")
    v = Vault(tmp_path / "LM")
    import_paths(v, [d])
    yield v
    v.close()


@pytest.mark.parametrize("query", ["slow start", '"slow start"', "cafe creme brulee", "café", "STRASSE angstrom",
                                   "transaction isolation", "congestion", "resume naive"])
def test_search_results_are_identical_with_the_old_folding(search_vault: Vault, query: str, monkeypatch):
    """Ranking, scores, excerpts and citations must be exactly what the old fold() produced."""
    import localmind.retrieval.query as q
    from localmind.retrieval import search

    new = search(search_vault, query, search="keyword").model_dump()
    monkeypatch.setattr(q, "fold", _reference_fold)
    old = search(search_vault, query, search="keyword").model_dump()
    assert new == old


def test_candidate_text_is_tokenised_once(search_vault: Vault, monkeypatch):
    import localmind.retrieval.engine as engine
    from localmind.retrieval import search

    calls: list[str] = []
    real = engine.tokens

    def spy(text: str) -> list[str]:
        calls.append(text)
        return real(text)

    monkeypatch.setattr(engine, "tokens", spy)
    result = search(search_vault, "slow start", search="keyword")
    assert result.documents
    assert len(calls) == len(set(calls))  # each candidate's text once (was twice)
