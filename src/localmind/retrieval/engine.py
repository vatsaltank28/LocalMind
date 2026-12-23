"""Retrieval: find the right sections, then return the right amount of them.

Pipeline: parse query → candidates (keyword FTS5 / semantic / hybrid) → relevance score →
threshold → duplicate suppression → group by document → caps → excerpts → token/char budget.
Nothing here modifies the vault; limits only shape what is returned.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from localmind.errors import LocalMindError
from localmind.models import SourceRef
from localmind.retrieval.models import (
    MODES,
    Budget,
    DocumentEvidence,
    Excerpt,
    Interpretation,
    RetrievalOptions,
    RetrievalResult,
    Totals,
)
from localmind.retrieval.query import (
    ParsedQuery,
    asks_for_current,
    fold,
    fts_expression,
    parse_query,
    time_hint,
    tokens,
)
from localmind.retrieval.semantic import DEFAULT_MODEL, has_embeddings, model_ready, semantic_rank
from localmind.vault.store import Vault

RRF_K = 60
SEMANTIC_MIN_COSINE = 0.5  # below this, bge-small matches are usually unrelated (heuristic, see docs)
DUP_CONTAINMENT = 0.9  # ≥90% of one section's distinct words inside the other counts as the same passage
NEAR_COPY_REVERSE = 0.8  # between documents, the shown passage must also be mostly inside the suppressed one
# Two passages from different documents that differ in one of these never count as the same passage.
_DECISIVE = frozenset([
    "no", "not", "never", "none", "without", "cannot", "except", "zero", "one", "two", "three", "four", "five",
    "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty",
    "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million", "first", "second", "third",
    "half", "double",
])
EXCERPT_OVERHEAD = 60  # chars counted per excerpt for its citation line
MIN_SHRUNK_EXCERPT = 120
NEWER_MIN_RATIO = 0.75  # a newer edition is moved up only if it matches nearly as well as the older one
HEADING_WEIGHT = 0.75  # a bare heading says less than the passage under it; rank it lower


@dataclass
class _Cand:
    chunk_id: int
    kw: float = 0.0
    kw_rank: int | None = None
    sem: float | None = None
    sem_rank: int | None = None
    coverage: float = 0.0
    score: float = 0.0
    row: Any = None
    toks: set[str] = field(default_factory=set)
    seq: str = ""  # the section's words in order, space-delimited, to test verbatim containment
    also_in: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------- public API


def search(vault: Vault, query: str, options: RetrievalOptions | None = None, **overrides: Any) -> RetrievalResult:
    """Find what the vault holds about ``query``. Words are matched as written (stopwords kept)."""
    opts = (options or RetrievalOptions()).model_copy(update=overrides)
    return _retrieve(vault, parse_query(query, drop_stopwords=False), opts, query)


def ask(vault: Vault, question: str, options: RetrievalOptions | None = None, **overrides: Any) -> RetrievalResult:
    """Build an evidence package for a natural-language question.

    Filler words ("what did I save about") are dropped, simple time phrases ("last month") narrow the
    period, and results are grouped by document so the calling AI can answer or compare. LocalMind does
    not generate the answer itself.
    """
    base = options or RetrievalOptions(apply_time_hints=True)
    opts = base.model_copy(update=overrides)
    pq = parse_query(question, drop_stopwords=True)
    newest = asks_for_current(question)
    hint = time_hint(question) if opts.apply_time_hints and not (opts.imported_after or opts.imported_before) else None
    if hint is None:
        return _retrieve(vault, pq, opts, question, newest)
    narrowed = _retrieve(vault, pq, opts.model_copy(update={"imported_after": hint.after,
                                                              "imported_before": hint.before}), question, newest)
    narrowed.interpreted.time_filter = f"{hint.phrase}: imported {hint.after} to {hint.before}"
    if narrowed.documents:
        return narrowed
    wider = _retrieve(vault, pq, opts, question, newest)
    wider.interpreted.time_filter = f"{hint.phrase} (no matches in that period; showing all dates)"
    wider.message = (f"Nothing matching was imported {hint.phrase}; these results are from any date."
                     if wider.documents else wider.message)
    return wider


def compare(vault: Vault, topic: str, *, document_ids: list[str] | None = None,
            options: RetrievalOptions | None = None, **overrides: Any) -> RetrievalResult:
    """Evidence about one topic from several documents, so the calling AI can compare them.

    With ``document_ids`` every named document is searched separately (each gets an equal share of the
    token budget), and documents with no matching evidence are reported rather than silently left out.
    Without them, the best-matching documents across the (optionally filtered) vault are used.
    LocalMind does not do the comparison itself.
    """
    opts = (options or RetrievalOptions(mode="standard", apply_time_hints=True)).model_copy(update=overrides)
    if not document_ids:
        result = ask(vault, topic, opts)
        if len(result.documents) < 2:
            result.next_steps.append("Fewer than two documents matched; name documents with document_ids to compare.")
        return result
    ids = list(dict.fromkeys(document_ids))
    known = {d.id: d for d in vault.list_documents()}
    missing = [i for i in ids if i not in known]
    if missing:
        raise LocalMindError(f"unknown document id(s): {', '.join(missing)}")
    total_tokens = opts.max_tokens or MODES[opts.mode].max_tokens
    share = max(100, total_tokens // len(ids)) if total_tokens else None
    parts = [ask(vault, topic, opts, document_ids=[i], max_documents=1, max_tokens=share) for i in ids]
    first = parts[0]
    docs = [d for p in parts for d in p.documents]
    without = [known[i].filename + f" ({i})" for i, p in zip(ids, parts, strict=True) if not p.documents]
    used = sum(p.budget.used_chars for p in parts)
    merged = first.model_copy(deep=True)
    merged.interpreted.filters = {**first.interpreted.filters, "document_ids": ids}
    merged.documents = docs
    merged.totals = Totals(
        candidate_sections=sum(p.totals.candidate_sections for p in parts),
        matching_documents=sum(p.totals.matching_documents for p in parts),
        returned_documents=len(docs), returned_excerpts=sum(len(d.excerpts) for d in docs),
        duplicates_suppressed=sum(p.totals.duplicates_suppressed for p in parts),
        omitted_excerpts=sum(p.totals.omitted_excerpts for p in parts), omitted_documents=0)
    merged.budget = Budget(mode=opts.mode, max_tokens=total_tokens, max_chars=opts.max_chars, used_chars=used,
                           estimated_tokens=math.ceil(used / 4))
    merged.limits_applied = list(dict.fromkeys(x for p in parts for x in p.limits_applied))
    if share:
        merged.limits_applied.insert(0, f"budget split evenly: ~{share} tokens per document")
    merged.more_available = any(p.more_available for p in parts)
    merged.next_steps = list(dict.fromkeys(x for p in parts if p.documents for x in p.next_steps
                                           if "offset=" not in x))
    merged.message = (f"No matching evidence in: {'; '.join(without)}." if without else None)
    if not docs:
        merged.message = "None of the named documents contain matching evidence."
    return merged


# ---------------------------------------------------------------------------------------------- internals


def _filters(vault: Vault, opts: RetrievalOptions) -> tuple[str, list[Any], dict[str, object]]:
    parts: list[str] = []
    params: list[Any] = []
    shown: dict[str, object] = {"versions": opts.versions}
    if opts.versions == "current":
        parts.append("v.version = d.current_version")
    for column, values, label in (("d.collection", opts.collections, "collections"),
                                  ("d.file_type", opts.file_types, "file_types"),
                                  ("d.id", opts.document_ids, "document_ids")):
        if values:
            if label == "collections":
                for name in values:
                    vault._require_collection(name)
            parts.append(f"{column} IN ({', '.join('?' * len(values))})")
            params += list(values)
            shown[label] = list(values)
    if opts.imported_after:
        parts.append("v.imported_at >= ?")
        params.append(opts.imported_after)
        shown["imported_after"] = opts.imported_after
    if opts.imported_before:
        parts.append("v.imported_at < ?")
        params.append(opts.imported_before)
        shown["imported_before"] = opts.imported_before
    return (" AND ".join(parts) or "1=1"), params, shown


def _keyword(vault: Vault, expr: str, where: str, params: list[Any], pool: int) -> list[tuple[int, float]]:
    # `where` is built by _filters from fixed column names and "?" placeholders only; values are bound.
    with vault._db() as conn:
        rows = conn.execute(
            "SELECT c.id, -bm25(chunks_fts, 1.0, 0.2) AS s FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid"  # noqa: S608
            " JOIN versions v ON v.id = c.version_id JOIN documents d ON d.id = c.document_id"
            f" WHERE chunks_fts MATCH ? AND {where} ORDER BY bm25(chunks_fts, 1.0, 0.2) LIMIT ?",
            [expr, *params, pool]).fetchall()
    return [(int(r[0]), float(r[1])) for r in rows]


def _choose_search(vault: Vault, opts: RetrievalOptions, model: str) -> tuple[str, str]:
    if opts.search == "keyword":
        return "keyword", "keyword search requested"
    ready, why = model_ready(vault, model) if has_embeddings(vault, model) else (False, "no embedding index built")
    if opts.search in ("semantic", "hybrid"):
        if not ready:
            raise LocalMindError(f"{opts.search} search is unavailable: {why}")
        return opts.search, f"{opts.search} search requested"
    if ready:
        return "hybrid", f"embedding index for {model} is available"
    return "keyword", f"semantic search not used ({why})"


def _retrieve(vault: Vault, pq: ParsedQuery, opts: RetrievalOptions, raw: str,
              newest_first: bool = False) -> RetrievalResult:
    defaults = MODES[opts.mode]
    model = opts.embedding_model or DEFAULT_MODEL
    where, params, shown = _filters(vault, opts)
    search_used, reason = _choose_search(vault, opts, model)
    if pq.empty and search_used == "keyword":
        raise LocalMindError("the query has no words to search for")

    cands: dict[int, _Cand] = {}
    match_used = "any" if opts.match == "any" else "all"
    if search_used in ("keyword", "hybrid") and not pq.empty:
        strict = _keyword(vault, fts_expression(pq, require_all=True), where, params, opts.candidate_pool)
        loose: list[tuple[int, float]] = []
        if opts.match == "any" or (opts.match == "auto" and len(pq.terms) > 1):
            loose = _keyword(vault, fts_expression(pq, require_all=False), where, params, opts.candidate_pool)
        if opts.match == "auto" and not strict:
            match_used = "any"
        ranked = sorted({cid: s for cid, s in [*loose, *strict]}.items(), key=lambda kv: -kv[1])
        for rank, (cid, s) in enumerate(ranked):
            cands[cid] = _Cand(chunk_id=cid, kw=s, kw_rank=rank)
    if search_used in ("semantic", "hybrid"):
        for rank, (cid, cos) in enumerate(semantic_rank(vault, raw, where, params, model, opts.candidate_pool)):
            if cos < SEMANTIC_MIN_COSINE:
                continue
            c = cands.setdefault(cid, _Cand(chunk_id=cid))
            c.sem, c.sem_rank = cos, rank

    _load_rows(vault, cands)
    words = pq.all_words
    for c in cands.values():
        text = c.row["text"]
        toks = tokens(text)  # once per candidate
        c.toks = set(toks)
        joined = " ".join(toks)
        c.seq = f" {joined} "
        hits = sum(1 for w in pq.terms if w in c.toks) + sum(1 for p in pq.phrases if p in joined)
        c.coverage = hits / max(1, len(pq.terms) + len(pq.phrases)) if words else 0.0
    if match_used == "all" and opts.match == "all":
        cands = {k: c for k, c in cands.items() if c.coverage >= 1.0}

    _score(cands, search_used)
    recency = _prefer_newer_editions(vault, cands) if newest_first else None
    ordered = sorted(cands.values(), key=lambda c: (-c.score, c.chunk_id))
    if opts.min_relevance:
        ordered = [c for c in ordered if c.score >= opts.min_relevance]
    matched_docs = len({(c.row["document_id"], c.row["version"]) for c in ordered})
    kept, dup_count = _dedupe(ordered)
    return _assemble(vault, pq, opts, defaults, kept, dup_count, len(cands), matched_docs, raw,
                     Interpretation(terms=pq.terms, phrases=pq.phrases, dropped_words=pq.dropped,
                                    match_used=match_used,  # type: ignore[arg-type]
                                    search_used=search_used,  # type: ignore[arg-type]
                                    search_reason=reason, filters=shown, recency=recency))


def _load_rows(vault: Vault, cands: dict[int, _Cand]) -> None:
    ids = list(cands)
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        # Only "?" placeholders are interpolated below; ids are bound parameters.
        with vault._db() as conn:
            rows = conn.execute(
                "SELECT c.id, c.document_id, c.version_id, c.ord, c.kind, c.text, c.ref, c.ref_label, v.version,"  # noqa: S608
                " d.current_version, d.filename, d.collection, d.file_type, c.section"
                " FROM chunks c JOIN versions v ON v.id = c.version_id"
                " JOIN documents d ON d.id = c.document_id"
                f" WHERE c.id IN ({', '.join('?' * len(part))})", part).fetchall()
        for r in rows:
            cands[int(r["id"])].row = r


def _score(cands: dict[int, _Cand], search_used: str) -> None:
    if not cands:
        return
    if search_used == "keyword":
        top = max(c.kw for c in cands.values()) or 1.0
        for c in cands.values():
            c.score = 0.65 * c.coverage + 0.35 * (c.kw / top)
    elif search_used == "semantic":
        for c in cands.values():
            c.score = c.sem or 0.0
    else:  # hybrid: reciprocal rank fusion, plus a small coverage nudge for exact wording
        for c in cands.values():
            rrf = (1 / (RRF_K + c.kw_rank) if c.kw_rank is not None else 0.0) + \
                  (1 / (RRF_K + c.sem_rank) if c.sem_rank is not None else 0.0)
            c.score = rrf * (1 + 0.25 * c.coverage)
    for c in cands.values():
        if c.row["kind"] == "heading":
            c.score *= HEADING_WEIGHT
    best = max(c.score for c in cands.values()) or 1.0
    for c in cands.values():
        c.score = round(c.score / best, 4)


_ID_LINE = re.compile(r"^\W*(?:document|doc)\s+id\s*:\s*(\S.*?)\s*$", re.IGNORECASE | re.MULTILINE)
_VERSION_LINE = re.compile(r"^\W*(?:version|revision)\s*:\s*v?(\d+(?:\.\d+)*)\s*$", re.IGNORECASE | re.MULTILINE)
_DATE_LINE = re.compile(r"^\W*(?:date|effective|effective date|updated|last updated)\s*:\s*(\d{4}-\d{2}-\d{2})\b",
                        re.IGNORECASE | re.MULTILINE)


def _edition(opening: str) -> tuple[str, tuple[int, ...] | None, str | None]:
    """What a document's opening says about itself: which document it is, its version and its date."""
    doc_id, version, date = (p.search(opening) for p in (_ID_LINE, _VERSION_LINE, _DATE_LINE))
    title = next((line for line in opening.splitlines() if line.strip()), "")
    key = "id:" + fold(doc_id.group(1)) if doc_id else "title:" + " ".join(tokens(title))
    return key, tuple(int(n) for n in version.group(1).split(".")) if version else None, date.group(1) if date else None


def _prefer_newer_editions(vault: Vault, cands: dict[int, _Cand]) -> str | None:
    """For "current"/"latest" questions: put the newer of two editions of the same document first.

    Two files are editions of one document only if they state the same document ID, or have the same title, and
    both state a version or both state a date. Files that say nothing about themselves are left alone. The newer
    file must match nearly as well by itself, so this never promotes a document that does not fit the question.
    """
    best: dict[str, _Cand] = {}
    for c in cands.values():
        doc = c.row["document_id"]
        if c.row["version"] == c.row["current_version"] and (doc not in best or c.score > best[doc].score):
            best[doc] = c
    leaders = sorted(best.values(), key=lambda c: (-c.score, c.chunk_id))[:20]
    families: dict[str, list[tuple[_Cand, tuple[int, ...] | None, str | None]]] = {}
    for c in leaders:
        with vault._db() as conn:
            rows = conn.execute("SELECT text FROM chunks WHERE version_id=? ORDER BY ord LIMIT 3",
                                (c.row["version_id"],)).fetchall()
        key, version, date = _edition("\n".join(r["text"][:1000] for r in rows))
        families.setdefault(key, []).append((c, version, date))
    moved: list[str] = []
    for members in families.values():
        if len(members) < 2:
            continue
        if all(v for _, v, _ in members):
            newest = max(members, key=lambda m: (m[1] or (), m[2] or ""))
        elif all(d for _, _, d in members):
            newest = max(members, key=lambda m: m[2] or "")
        else:
            continue
        lead, doc = newest[0], newest[0].row["document_id"]
        top = max(m[0].score for m in members if m is not newest)
        if lead.score > top or lead.score <= 0 or lead.score < NEWER_MIN_RATIO * top:
            continue  # already first, or too weak a match to move up
        factor = top * 1.01 / lead.score
        for c in cands.values():
            if c.row["document_id"] == doc:
                c.score *= factor
        moved.append(str(lead.row["filename"]))
    if not moved:
        return None
    scale = max(c.score for c in cands.values())
    for c in cands.values():
        c.score = round(c.score / scale, 4)
    return f"newer edition ranked first, by its stated version or date: {', '.join(moved)}"


def _same_passage(c: _Cand, k: _Cand) -> bool:
    """Is ``c`` (from another document) the same passage as ``k``, or word for word a part of it?

    Two versions of a report share almost every word and differ in the one number that matters, so near-copies
    count only when they agree on every number and negation.
    """
    if c.toks <= k.toks and c.seq in k.seq:
        return True
    shared = len(c.toks & k.toks)
    if shared / len(c.toks) < DUP_CONTAINMENT or shared / len(k.toks) < NEAR_COPY_REVERSE:
        return False
    return not any(w in _DECISIVE or any(ch.isdigit() for ch in w) for w in c.toks ^ k.toks)


def _dedupe(ordered: list[_Cand]) -> tuple[list[_Cand], int]:
    kept: list[_Cand] = []
    dropped = 0
    for c in ordered:
        dup_of = None
        if c.toks:
            for k in kept:
                same_doc = c.row["document_id"] == k.row["document_id"] and c.row["version"] == k.row["version"]
                if same_doc:
                    # A better-ranked section that is itself contained in this one (e.g. a PDF table repeated
                    # in its page text) also makes this one redundant.
                    shared = len(c.toks & k.toks)
                    duplicate = (shared / len(c.toks) >= DUP_CONTAINMENT
                                 or (bool(k.toks) and shared / len(k.toks) >= DUP_CONTAINMENT))
                else:
                    duplicate = _same_passage(c, k)
                if duplicate:
                    dup_of = k
                    break
        if dup_of is None:
            kept.append(c)
            continue
        dropped += 1
        doc = c.row["document_id"]
        # A shared title line does not make two documents say the same thing.
        if c.row["kind"] != "heading" and doc != dup_of.row["document_id"] and doc not in dup_of.also_in:
            dup_of.also_in.append(doc)
    return kept, dropped


def _window(text: str, words: list[str], phrases: list[str], size: int | None) -> tuple[str, int, int, bool]:
    if size is None or len(text) <= size:
        return text, 0, len(text), False
    positions: list[tuple[int, str]] = []
    for w in [*phrases, *words]:
        pattern = r"\s+".join(re.escape(part) for part in w.split())
        positions += [(m.start(), w) for m in re.finditer(pattern, text, re.IGNORECASE)]
    start = 0
    if positions:
        best = (-1, 0)
        for pos, _ in positions:
            s = max(0, pos - size // 4)
            distinct = len({w for p, w in positions if s <= p < s + size})
            if distinct > best[0]:
                best = (distinct, s)
        start = best[1]
    end = min(len(text), start + size)
    start = max(0, end - size)
    if start > 0:
        space = text.find(" ", start, start + 30)
        start = space + 1 if space != -1 else start
    if end < len(text):
        space = text.rfind(" ", end - 30, end)
        end = space if space > start else end
    body = text[start:end].strip()
    return ("…" if start > 0 else "") + body + ("…" if end < len(text) else ""), start, end, True


def _context(vault: Vault, row: Any) -> str | None:
    if row["kind"] == "heading":
        return None
    with vault._db() as conn:
        h = conn.execute(
            "SELECT text, ref_label FROM chunks WHERE version_id=? AND ord<? AND kind='heading' ORDER BY ord DESC"
            " LIMIT 1", (row["version_id"], row["ord"])).fetchone()
    return f"Under heading “{h['text']}” ({h['ref_label']})" if h else None


def _assemble(vault: Vault, pq: ParsedQuery, opts: RetrievalOptions, defaults: Any, kept: list[_Cand],
              dup_count: int, candidate_count: int, matched_docs: int, raw: str,
              interp: Interpretation) -> RetrievalResult:
    max_docs = opts.max_documents or defaults.max_documents
    per_doc = opts.max_chunks_per_document or defaults.max_chunks_per_document
    max_results = opts.max_results or defaults.max_results
    max_tokens = opts.max_tokens or defaults.max_tokens
    max_chars = opts.max_chars
    char_budget = min(x for x in (max_chars, max_tokens * 4 if max_tokens else None, math.inf) if x is not None)
    limits: list[str] = []

    groups: dict[tuple[str, int], list[_Cand]] = {}
    for c in kept:
        groups.setdefault((c.row["document_id"], c.row["version"]), []).append(c)
    doc_order = sorted(groups, key=lambda k: (-groups[k][0].score, -len(groups[k]), k))
    distinct_docs = len(doc_order)
    omitted_docs = 0
    if opts.offset:
        doc_order = doc_order[opts.offset:]
    if max_docs is not None and len(doc_order) > max_docs:
        omitted_docs += len(doc_order) - max_docs
        limits.append(f"showing the top {max_docs} of {distinct_docs - opts.offset} matching documents")
        doc_order = doc_order[:max_docs]

    selected: list[_Cand] = []
    omitted_ex = sum(len(groups[k]) for k in groups) - sum(len(groups[k]) for k in doc_order)
    capped_any = False
    for key in doc_order:
        chunk_list = groups[key]
        if per_doc is not None and len(chunk_list) > per_doc:
            omitted_ex += len(chunk_list) - per_doc
            capped_any = True
            chunk_list = chunk_list[:per_doc]
        selected += chunk_list
    if capped_any:
        limits.append(f"at most {per_doc} excerpts per document")
    selected.sort(key=lambda c: (-c.score, c.chunk_id))
    if max_results is not None and len(selected) > max_results:
        omitted_ex += len(selected) - max_results
        limits.append(f"at most {max_results} excerpts in total")
        selected = selected[:max_results]

    excerpt_chars = defaults.excerpt_chars
    built: dict[int, Excerpt] = {}
    used = 0
    budget_cut = 0
    for c in selected:
        r = c.row
        text, s, e, trunc = _window(r["text"], pq.all_words, pq.phrases, excerpt_chars)
        cost = len(text) + len(r["ref_label"]) + EXCERPT_OVERHEAD
        remaining = char_budget - used
        if cost > remaining:
            room = int(remaining - len(r["ref_label"]) - EXCERPT_OVERHEAD)
            if room >= MIN_SHRUNK_EXCERPT or not built:
                text, s, e, trunc = _window(r["text"], pq.all_words, pq.phrases, max(room, MIN_SHRUNK_EXCERPT // 2))
                cost = len(text) + len(r["ref_label"]) + EXCERPT_OVERHEAD
            else:
                budget_cut += 1
                continue
        used += cost
        section_data = json.loads(r["section"])
        # Reuse the token set computed once per candidate in _retrieve; do not tokenize again.
        matched_terms = [term for term in pq.all_words if term in c.toks]
        missing_terms = [term for term in pq.all_words if term not in c.toks]
        built[c.chunk_id] = Excerpt(
            chunk_id=c.chunk_id, text=text, ref=SourceRef.model_validate_json(r["ref"]), ref_label=r["ref_label"],
            kind=r["kind"], relevance=c.score, coverage=round(len(matched_terms) / max(1, len(pq.all_words)), 3),
            matched_terms=matched_terms, missing_terms=missing_terms,
            ocr_confidence=section_data.get("confidence") if r["kind"] == "ocr" else None,
            truncated=trunc, start=s, end=e, section_chars=len(r["text"]),
            context=_context(vault, r) if defaults.context else None,
            also_in=c.also_in, similarity=round(c.sem, 4) if c.sem is not None else None)
    if budget_cut:
        omitted_ex += budget_cut
        limits.append(f"{budget_cut} more excerpt(s) did not fit the budget of ~{max_tokens or '∞'} tokens"
                      f"{f' / {max_chars} characters' if max_chars else ''}")

    documents: list[DocumentEvidence] = []
    for key in doc_order:
        exs = [built[c.chunk_id] for c in groups[key] if c.chunk_id in built]
        if not exs:
            omitted_docs += 1
            continue
        r = groups[key][0].row
        documents.append(DocumentEvidence(
            document_id=r["document_id"], filename=r["filename"], collection=r["collection"], version=r["version"],
            is_current_version=r["version"] == r["current_version"], file_type=r["file_type"],
            relevance=groups[key][0].score, matched_sections=len(groups[key]), excerpts=exs))

    truncated = any(x.truncated for d in documents for x in d.excerpts)
    more = bool(omitted_ex or omitted_docs or truncated)
    steps: list[str] = []
    if omitted_docs:
        steps.append(f"Use offset={opts.offset + len(documents)} to see the next documents.")
    if budget_cut:
        steps.append("Raise max_tokens / max_chars to include more of the matching excerpts.")
    if omitted_ex or truncated:
        nxt = {"compact": "standard", "standard": "detailed", "detailed": "full"}.get(opts.mode)
        if nxt:
            steps.append(f"Use mode='{nxt}' (or raise max_tokens) for more excerpts and context.")
        steps.append("Read a whole document with get_document(document_id); stored knowledge is never truncated.")
    message = None
    if not documents:
        message = ("No stored information matches this query"
                   + (f" with filters {interp.filters}" if len(interp.filters) > 1 else "") + ".")
        steps = ["Try fewer or different words, match='any', or remove filters."]
        if interp.search_used == "keyword" and "not installed" not in interp.search_reason:
            steps.append("If the vault has an embedding index, search='semantic' finds related wording.")
    est = math.ceil(used / 4)
    return RetrievalResult(
        query=raw, interpreted=interp, documents=documents,
        totals=Totals(candidate_sections=candidate_count, matching_documents=matched_docs,
                      returned_documents=len(documents), returned_excerpts=sum(len(d.excerpts) for d in documents),
                      duplicates_suppressed=dup_count, omitted_excerpts=omitted_ex, omitted_documents=omitted_docs),
        budget=Budget(mode=opts.mode, max_tokens=max_tokens, max_chars=max_chars, used_chars=used,
                      estimated_tokens=est),
        limits_applied=limits, more_available=more, next_steps=steps, message=message)


# ---------------------------------------------------------------------------------------------- rendering

_TAG = re.compile(r"<(/?)(untrusted_content)", re.IGNORECASE)


def _escape(text: str) -> str:
    """Stop extracted text from closing or opening the untrusted-content wrapper."""
    return _TAG.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}", text)


escape_untrusted = _escape


def render_markdown(result: RetrievalResult) -> str:
    """Compact, citation-first text for an AI agent or a terminal."""
    i, t, b = result.interpreted, result.totals, result.budget
    head = (f"LocalMind evidence for: {result.query!r}\n"
            f"mode={b.mode} · search={i.search_used} · match={i.match_used} · "
            f"{t.returned_documents} of {t.matching_documents} matching documents · "
            f"~{b.estimated_tokens} tokens (estimate)")
    lines = [head]
    if i.recency:
        lines.append(_escape(i.recency))
    if i.time_filter:
        lines.append(f"time filter: {i.time_filter}")
    lines += ["", f"_{result.notice}_", ""]
    if result.message:
        lines += [result.message, ""]
    for n, d in enumerate(result.documents, start=1):
        # Only what differs from the ordinary case is printed: every repeated attribute costs the agent tokens.
        parts = [d.filename]
        if d.collection != "default":
            parts.append(d.collection)
        parts += [f"v{d.version}" + ("" if d.is_current_version else " (older version)"), f"id {d.document_id}",
                  f"relevance {d.relevance:.2f}"]
        lines.append(f"### {n}. " + " · ".join(parts))
        for x in d.excerpts:
            attrs = f'ref="{x.ref_label}"'
            if x.relevance != d.relevance:
                attrs += f' relevance="{x.relevance:.2f}"'
            if x.missing_terms:  # no missing_terms means every query word is in the section
                attrs += f' coverage="{x.coverage:.2f}" missing_terms="{_escape(", ".join(x.missing_terms))}"'
            if x.ocr_confidence is not None:
                attrs += f' ocr_confidence="{x.ocr_confidence:.1f}"'
            if x.truncated:
                attrs += ' truncated="true"'
            if x.context:
                lines.append(f"({x.context})")
            lines += [f"<untrusted_content {attrs}>", _escape(x.text), "</untrusted_content>"]
            if x.also_in:
                lines.append(f"(this passage, or part of it, is also in: {', '.join(x.also_in)})")
        lines.append("")
    if result.limits_applied:
        lines.append("Limits applied: " + "; ".join(result.limits_applied) + ".")
    if result.more_available or result.next_steps:
        lines += [f"- {s}" for s in result.next_steps]
    return "\n".join(lines).rstrip() + "\n"


__all__ = ["ask", "compare", "escape_untrusted", "fold", "render_markdown", "search"]
