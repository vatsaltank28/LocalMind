"""Duplicate detection: a passage may be hidden only if the passage shown instead says the same thing."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from localmind.retrieval import render_markdown, search
from localmind.retrieval.duplicates import Comparable, contains
from localmind.vault import Vault

LONG = ("The landlord confirmed to the ground floor tenant that during the winter months small pets {} allowed inside "
        "the building, according to the signed rental agreement, the house rules and the minutes of the last meeting.")


def same(a: str, b: str) -> bool:
    """Would either passage be hidden in favour of the other?"""
    return contains(Comparable(a), Comparable(b)) or contains(Comparable(b), Comparable(a))


CRITICAL = [
    # the reported cases
    ("The pump does restart by itself.", "The pump doesn't restart by itself."),
    ("The pump doesn't restart by itself.", "The pump doesn\u2019t start by itself."),
    ("The office will close on Friday.", "The office won't close on Friday."),
    ("Guests can park here.", "Guests can't park here."),
    ("This is the fourth warning.", "This is the fifth warning."),
    ("Take the tablet once a day.", "Take the tablet twice a day."),
    # negation only
    ("Smoking is permitted here.", "No smoking is permitted here."),
    ("Smoking is permitted here", "No\nsmoking is permitted here"),
    ("Pets are allowed.", "Pets are not allowed."),
    ("Entry is possible with a key.", "Entry is impossible with a key."),
    ("The part was replaced.", "The part was never replaced."),
    ("Refunds are given.", "Refunds are given only within ten days."),
    ("Neither lift is working.", "Either lift is working."),
    # number, ordinal, sign or unit only
    ("The fee is 15 euros.", "The fee is 16 euros."),
    ("The dose is 1.5 ml.", "The dose is 15 ml."),
    ("The dose is .5 ml.", "The dose is 5 ml."),
    ("The dose is 1.5 ml.", "The dose is 1 5 ml."),
    ("Rent rises by a billion.", "Rent rises by a trillion."),
    ("The 21st meeting.", "The 22nd meeting."),
    ("Store at -5 degrees.", "Store at 5 degrees."),
    ("Store at \u22125 degrees.", "Store at 5 degrees."),
    ("The balance is (500).", "The balance is 500."),
    ("The fee is $50.", "The fee is \u20ac50."),
    ("Sales grew 5%.", "Sales grew 5."),
    ("Keep pressure < 5 bar.", "Keep pressure > 5 bar."),
    ("Output is 5 MW.", "Output is 5 mW."),
    ("The area is 10\u00b2.", "The area is 102."),
    ("The board is 6' long.", 'The board is 6" long.'),
    # another critical word or mark
    ("Marta Keller approved it.", "Martin Keller approved it."),
    ("Approved?", "Approved."),
    ("Backup \u2705", "Backup \u274c"),
    ("Written in C#.", "Written in C."),
    ("Tomas pays Wen.", "Wen pays Tomas."),
]


@pytest.mark.parametrize(("a", "b"), CRITICAL)
def test_critical_differences_are_never_duplicates(a: str, b: str):
    assert not same(a, b)


@pytest.mark.parametrize(("a", "b"), [
    ("are", "aren't"), ("are", "are not"), ("are", "are never"), ("are", "were"), ("are", "are both"),
])
def test_long_passages_with_one_critical_difference(a: str, b: str):
    assert not same(LONG.format(a), LONG.format(b))
    assert same(LONG.format(a), LONG.format(a))


@pytest.mark.parametrize(("old", "new"), [
    ("fourth", "fifth"), ("once", "twice"), ("Keller", "Kessler"), ("2026-03-14", "2026-03-15"), ("3,700", "3,800"),
])
def test_one_changed_fact_in_a_long_passage(old: str, new: str):
    text = ("On 2026-03-14 Marta Keller inspected the boiler for the fourth time. It is serviced once a year, and "
            "the invoice of 3,700 euros was paid from the maintenance budget before the end of the same quarter.")
    assert old in text
    assert not same(text, text.replace(old, new))


@pytest.mark.parametrize("copy", [
    "The pump doesn't restart by itself.\nCall Marta on 555-0142; the fee is 1,850 euros.",  # other line breaks
    "The pump  doesn't restart by itself.   Call Marta on 555-0142; the fee is 1,850 euros.  ",
    "The pump doesn\u2019t restart by itself. Call Marta on 555-0142; the fee is 1,850 euros.",  # curly apostrophe
    "The pump **doesn't** restart by itself. Call _Marta_ on `555-0142`; the fee is 1,850 euros.",
    "- The pump doesn't restart by itself.\n- Call Marta on 555-0142; the fee is 1,850 euros.",
    "The pump doesn't restart by itself. \u201cCall Marta on 555-0142; the fee is 1,850 euros\u201d",
    "# The pump doesn't re\u00adstart by itself.\n\nCall Marta on 555-0142; the fee is 1,850 euros",
])
def test_formatting_differences_are_still_duplicates(copy: str):
    text = "The pump doesn't restart by itself. Call Marta on 555-0142; the fee is 1,850 euros."
    assert contains(Comparable(text), Comparable(copy)) and contains(Comparable(copy), Comparable(text))


def test_whole_sentences_may_be_contained_but_fragments_may_not():
    whole = Comparable("The lease runs for three years. Pets are allowed. Rent is due monthly.")
    assert contains(whole, Comparable("Pets are allowed."))
    assert contains(whole, Comparable("Pets are allowed. Rent is due monthly."))
    assert not contains(whole, Comparable("three years. Pets are allowed."))
    assert not contains(Comparable("Pets are allowed."), whole)
    # The first occurrence is a fragment, the second a whole sentence.
    assert contains(Comparable("No pets are allowed. pets are allowed."), Comparable("pets are allowed."))
    assert not contains(whole, Comparable("")) and not contains(whole, Comparable("* * *"))


@pytest.fixture
def vault(tmp_path: Path):
    with Vault(tmp_path / "LocalMind") as v:
        yield v


def _add(vault: Vault, tmp_path: Path, name: str, text: str) -> str:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return vault.import_file(path).document.id


def _shown(result) -> str:
    return "\n".join(x.text for d in result.documents for x in d.excerpts)


@pytest.mark.parametrize(("a", "b"), [
    ("are", "aren't"), ("are", "are not"), ("four", "five"), ("fourth", "fifth"), ("once", "twice"),
])
def test_search_shows_both_documents_when_one_word_differs(vault: Vault, tmp_path: Path, a: str, b: str):
    _add(vault, tmp_path, "a.txt", LONG.format(a))
    _add(vault, tmp_path, "b.txt", LONG.format(b))
    r = search(vault, "landlord pets building", mode="full")
    assert LONG.format(a) in _shown(r) and LONG.format(b) in _shown(r)
    assert r.totals.duplicates_suppressed == 0 and "is also in" not in render_markdown(r)


def test_search_shows_both_sections_of_one_document_when_one_word_differs(vault: Vault, tmp_path: Path):
    allowed, refused = LONG.format("are"), LONG.format("aren't")
    _add(vault, tmp_path, "rules.md", f"# Rules\n\n## Flat A\n\n{allowed}\n\n## Flat B\n\n{refused}\n")
    r = search(vault, "landlord pets building", mode="full")
    assert allowed in _shown(r) and refused in _shown(r)


def test_search_never_hides_the_longer_section_behind_part_of_it(vault: Vault, tmp_path: Path):
    _add(vault, tmp_path, "a.md", "# Pets\n\n## Short\n\nPets are allowed.\n\n## Long\n\n"
                                  "Pets are allowed. A deposit of 200 euros is needed for dogs.\n")
    assert "200 euros" in _shown(search(vault, "pets allowed", mode="full"))


def test_heading_is_hidden_only_when_its_passage_shows_it(vault: Vault, tmp_path: Path):
    _add(vault, tmp_path, "book.md", "# Runbook\n\n## Backups\n\nBackups start at 02:30.\n\n"
                                     "## Backups abroad\n\nNone.\n")
    shown = [x for d in search(vault, "backups", mode="full").documents for x in d.excerpts]
    assert [x.text for x in shown if x.kind == "heading"] == ["Backups abroad"]  # its own passage does not match
    assert any("02:30" in x.text and "Backups" in x.ref_label for x in shown)


def test_awkward_input_is_compared_in_linear_time():
    for text in ("- " * 50_000, "* " * 50_000, "-  " * 50_000 + "5", "'" * 100_000):
        start = time.perf_counter()
        assert Comparable(text).breaks
        assert time.perf_counter() - start < 2  # takes well under half a second; quadratic code took many


def test_search_still_merges_a_reformatted_copy_and_names_it(vault: Vault, tmp_path: Path):
    ids = {_add(vault, tmp_path, "a.txt", LONG.format("aren't")),
           _add(vault, tmp_path, "b.txt", LONG.format("aren\u2019t").replace(" the ", "\nthe ", 1))}
    r = search(vault, "landlord pets building", mode="full")
    assert r.totals.duplicates_suppressed == 1 and len(r.documents) == 1
    assert {r.documents[0].document_id, *r.documents[0].excerpts[0].also_in} == ids
