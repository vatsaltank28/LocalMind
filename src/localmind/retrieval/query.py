"""Turning a user's words into a safe FTS5 expression, and simple time hints in questions."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

_PHRASE = re.compile(r'"([^"]+)"')
_WORD = re.compile(r"\w+", re.UNICODE)

# Words that carry no topic in questions like "What did I save about React performance?".
# They are dropped only when at least one other word remains.
_STOPWORD_TEXT = """
a about above after again all also already am an and any anything are as at be been before being below between
both but by can could did do does doing done during each else ever every everything few find for from further
get give got had has have having he her here hers him his how i if in info information into is it its itself
just know learned learnt let list me more most my myself need no nor not notes now of off on once only or other
our out over own please regarding related remember same save saved saving say says she should show so some
something stored studied study such tell than that the their them then there these they thing things this those
through to too under until up us very was we were what whatever when where which while who whom why will with
would you your yours compare comparison summarise summarize summary document documents file files today
yesterday week month year last past this ago days
"""
STOPWORDS = frozenset(_STOPWORD_TEXT.split())


def fold(text: str) -> str:
    """Lower-case and strip accents, matching FTS5's unicode61 remove_diacritics behaviour closely enough."""
    if text.isascii():
        # Exact fast path: for ASCII, casefold() is lower(), NFKD changes nothing and nothing is combining.
        # Search folds every candidate's full text, so the per-character path below dominated query time.
        return text.lower()
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def tokens(text: str) -> list[str]:
    return _WORD.findall(fold(text))


@dataclass
class ParsedQuery:
    raw: str
    terms: list[str] = field(default_factory=list)  # folded content words, de-duplicated, in order
    phrases: list[str] = field(default_factory=list)  # folded exact phrases (each a list of words joined by " ")
    dropped: list[str] = field(default_factory=list)  # stopwords removed from the query

    @property
    def empty(self) -> bool:
        return not self.terms and not self.phrases

    @property
    def all_words(self) -> list[str]:
        words = list(self.terms)
        for p in self.phrases:
            words += [w for w in p.split() if w not in words]
        return words


def parse_query(text: str, drop_stopwords: bool = True) -> ParsedQuery:
    phrases = [" ".join(tokens(p)) for p in _PHRASE.findall(text)]
    phrases = [p for p in phrases if p]
    rest = _PHRASE.sub(" ", text)
    words: list[str] = []
    for w in tokens(rest):
        if w not in words:
            words.append(w)
    dropped: list[str] = []
    if drop_stopwords:
        content = [w for w in words if w not in STOPWORDS]
        if content or phrases:
            dropped = [w for w in words if w in STOPWORDS]
            words = content
    return ParsedQuery(raw=text, terms=words, phrases=phrases, dropped=dropped)


_CURRENT = frozenset(["current", "currently", "latest", "newest", "now", "nowadays"])


def asks_for_current(question: str) -> bool:
    """True when the question asks for the present state ("current", "latest"), so the newest edition matters."""
    return not _CURRENT.isdisjoint(tokens(question))


def _quote(s: str) -> str:
    return '"' + s.replace('"', '""') + '"'


def fts_expression(q: ParsedQuery, require_all: bool) -> str:
    """Build an FTS5 MATCH string. Every word is quoted, so user text can never inject FTS syntax.

    Phrases are always required. Terms are ANDed (require_all) or ORed.
    """
    parts = [_quote(p) for p in q.phrases]
    if q.terms:
        joined = (" AND " if require_all else " OR ").join(_quote(t) for t in q.terms)
        parts.append(joined if require_all or len(q.terms) == 1 else f"({joined})")
    return " AND ".join(parts)


@dataclass
class TimeHint:
    phrase: str
    after: str  # inclusive, ISO-8601 UTC
    before: str  # exclusive


_DAYS = re.compile(r"\b(?:past|last)\s+(\d{1,3})\s+days?\b")


def time_hint(question: str, now: datetime | None = None) -> TimeHint | None:
    """Recognise a few relative periods ("last month", "this week", "past 10 days", ...).

    Used by ``ask`` to narrow evidence to documents imported in that period. Anything more complex is
    left to the calling AI, which can pass explicit ``imported_after``/``imported_before``.
    """
    q = fold(question)
    now = now or datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def iso(d: datetime) -> str:
        return d.isoformat(timespec="seconds")

    m = _DAYS.search(q)
    if m:
        return TimeHint(m.group(0), iso(today - timedelta(days=int(m.group(1)))), iso(now + timedelta(seconds=1)))
    month_start = today.replace(day=1)
    prev_month_start = (month_start - timedelta(days=1)).replace(day=1)
    week_start = today - timedelta(days=today.weekday())
    year_start = today.replace(month=1, day=1)
    table = [
        ("yesterday", today - timedelta(days=1), today),
        ("today", today, now + timedelta(seconds=1)),
        ("last week", week_start - timedelta(days=7), week_start),
        ("this week", week_start, now + timedelta(seconds=1)),
        ("last month", prev_month_start, month_start),
        ("this month", month_start, now + timedelta(seconds=1)),
        ("last year", year_start.replace(year=year_start.year - 1), year_start),
        ("this year", year_start, now + timedelta(seconds=1)),
    ]
    for phrase, after, before in table:
        if re.search(rf"\b{phrase}\b", q):
            return TimeHint(phrase, iso(after), iso(before))
    return None
