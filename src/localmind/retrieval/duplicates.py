"""Deciding whether one passage repeats another, so that showing it again would add nothing.

Hiding a passage that is merely similar can hide the one word that matters ("does" / "doesn't", "once" / "twice", a
name, a sign). No list of important words is ever complete, so nothing here judges importance: two passages match
only if their words, numbers and symbols are the same, in the same order. The only differences ignored are the
formatting ones listed below. When in doubt both passages are kept, which costs a few tokens but loses no evidence.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from functools import cached_property

# Typographic variants of one character, and characters that are invisible in print.
_VARIANTS = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2212": "-", "\u2013": "-",
                           "\u2014": "-", "\u2011": "-", "\u2010": "-",
                           "\u00ad": None, "\u200b": None, "\u2060": None, "\ufeff": None})
_ITEM = re.compile(
    r"(?P<word>[^\W_]*\d[^\W_]*(?:[.,:/-][^\W_]*\d[^\W_]*)*"  # numbers, dates, times, codes: 1,850 or 2026-03-14
    r"|[^\W_]+(?:['_][^\W_]+)*)"  # words, keeping doesn't in one piece
    r"|(?P<symbol>\S)")
_RUN = re.compile(r"[^\W_]+")
_NEXT = re.compile(r"\s*(\S)")
_IGNORED = frozenset(".,;:!\"'*_`#|()[]{}\u2022\u00b7\u2026-")  # punctuation and Markdown marks, except as below
_SENTENCE_END = re.compile(r"[.!?\u2026][\"')\]*_`]*(?=\s|$)|[\u3002\uff01\uff1f]")


class Comparable:
    """A passage prepared for comparison. The exact form is built only when a comparison needs it."""

    def __init__(self, text: str) -> None:
        self._text = text if text.isascii() else unicodedata.normalize("NFC", text).translate(_VARIANTS)
        # Letters and digits only. Passages with equal items have equal runs, so this rules out most pairs cheaply.
        self.runs = f" {' '.join(_RUN.findall(self._text))} "

    @cached_property
    def _exact(self) -> tuple[str, frozenset[int]]:
        return _exact(self._text)

    @property
    def seq(self) -> str:
        """Every item in order, each with a space on both sides."""
        return self._exact[0]

    @property
    def breaks(self) -> frozenset[int]:
        """Positions in ``seq`` where a sentence starts or ends."""
        return self._exact[1]


def _matters(text: str, at: int, starts_line: bool) -> bool:
    """Does the normally ignored mark at ``at`` carry meaning here?"""
    mark, before, after = text[at], text[at - 1:at], text[at + 1:at + 2]
    if mark == "-":  # a minus sign or a range, not a hyphen or a bullet
        following = None if starts_line else _NEXT.match(text, at + 1)
        value = following[1] if following else after
        return not before.isalnum() and (value.isdigit() or value == "." or unicodedata.category(value or " ") == "Sc")
    if mark == ".":  # .5 or .NET
        return after.isdigit() or (after.isalnum() and not before.isalnum())
    if mark == "(":  # (500) can mean minus 500
        return after.isdigit() or unicodedata.category(after or " ") == "Sc"
    if mark in "'\"":  # feet, inches, minutes
        return before.isdigit()
    if mark == "#":  # C#
        return before.isalnum()
    if mark == "*":  # 5 * 3, but not a bullet
        return before.isspace() and after.isspace() and not starts_line
    return mark == "!" and after == "="


def _exact(text: str) -> tuple[str, frozenset[int]]:
    ends = [m.end() for m in _SENTENCE_END.finditer(text)]
    parts: list[str] = []
    breaks = {0}
    size = passed = previous = 0
    for m in _ITEM.finditer(text):
        starts_line = previous == 0 or "\n" in text[previous:m.start()]  # only spaces lie between two items
        previous = m.end()
        if m["symbol"] in _IGNORED and not _matters(text, m.start(), starts_line):
            continue
        while passed < len(ends) and ends[passed] <= m.start():
            breaks.add(size)
            passed += 1
        parts.append(m[0])
        size += len(m[0]) + 1
    breaks.add(size)
    return f" {' '.join(parts)} " if parts else "", frozenset(breaks)


def contains(shown: Comparable, other: Comparable) -> bool:
    """Is ``other`` repeated in ``shown``, as all of it or as whole sentences of it?

    Part of a sentence is not enough: "smoking is permitted" also occurs in "no smoking is permitted".
    """
    if other.runs.strip() and other.runs not in shown.runs:
        return False
    at = shown.seq.find(other.seq) if other.seq else -1
    while at >= 0:
        if at in shown.breaks and at + len(other.seq) - 1 in shown.breaks:
            return True
        at = shown.seq.find(other.seq, at + 1)
    return False


def has_run(page: Comparable, heading: Comparable) -> bool:
    """Does the text of a PDF page include the words of a heading read from that same page, in a row?"""
    return bool(heading.seq) and heading.seq in page.seq


def has_all_items(page: Comparable, table: Comparable) -> bool:
    """Does the text of a PDF page include every item of a table read from that same page, in any order?"""
    return bool(table.seq) and Counter(table.seq.split()) <= Counter(page.seq.split())
