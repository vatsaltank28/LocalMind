# Retrieval and output modes

LocalMind answers "what information do I already have about this topic?" without running any AI
model. It returns **evidence**: verbatim excerpts with their exact source references. The calling AI
writes the answer.

```python
from localmind.vault import Vault
from localmind.retrieval import ask, search, render_markdown

with Vault() as vault:
    result = ask(vault, "What did I save about React performance?")   # compact by default
    print(render_markdown(result))                                      # citation-first text for an agent
    result.documents[0].excerpts[0].ref_label                           # e.g. "p. 12", "slide 4", "Budget!A2:C9"
```

- **`search(vault, query, ...)`** matches your words as written. `"double quotes"` mean an exact phrase.
- **`ask(vault, question, ...)`** is for natural questions:
  - It drops filler words ("what did I save about").
  - With `apply_time_hints` (on by default) it narrows by simple time phrases: today, yesterday, this
    or last week, month or year, past N days. If nothing matches in that period, it says so and shows
    results from any date.

## What every result contains

Each document entry has:
- `document_id`, `filename`, `collection`, `version`, `is_current_version`, `file_type`
- `relevance`, and `matched_sections` (how many sections matched before limits)

Each excerpt has:
- `text`, which is **verbatim** stored text; a window is marked with `…` and `truncated=true`
- `ref` and `ref_label`: the page, slide, cell range, line range or heading path
- `relevance` (0–1, relative to the best match in this result) and `coverage` (the share of query words present in the stored section)
- `matched_terms` and `missing_terms`: query words present or absent from the full stored section, even when the returned text window is truncated
- `ocr_confidence` (optional): Tesseract's mean word confidence (0–100) for OCR sections; this is a recognition heuristic, not a probability that the text is correct
- `similarity` (the absolute cosine, semantic search only)
- `start` and `end` within the stored section
- `context` (the nearest heading, in detailed and full modes)
- `also_in` (other documents containing this passage, or whole sentences of it, apart from formatting)

The result also carries:
- `interpreted.recency`: set when a newer edition was moved ahead of an older one (see below)
- `interpreted`: which words were searched, which were dropped, the match and search modes used and why, and the filters
- `totals`: candidates, matching documents, returned, duplicates suppressed, omitted
- `budget`: mode, limits, characters used, `estimated_tokens`, and how tokens were estimated
- `limits_applied`, `more_available` and `next_steps`, which say exactly how to get more

References are rendered only from what was stored at extraction time. A test checks that every excerpt is
a substring of its stored section, under the same reference.

## Output modes

| Mode | Documents | Excerpts per document | Total excerpts | Excerpt size | Token budget (estimated) | Context |
|---|---|---|---|---|---|---|
| `compact` (default) | 5 | 2 | 8 | ~320 chars | ~900 | no |
| `standard` | 8 | 3 | 16 | ~900 chars | ~2,500 | no |
| `detailed` | 12 | 6 | 40 | ~2,400 chars | ~7,000 | nearest heading |
| `full` | all | all | all | whole section | unlimited | nearest heading |

Every limit can be overridden: `max_documents`, `max_chunks_per_document`, `max_results`, `max_tokens`,
`max_chars`, `min_relevance`, and `offset` to page through documents.

**Budgets shape only what is returned. Stored knowledge is never shortened.** When the budget is reached:
- the most relevant excerpts are kept,
- an excerpt may be shortened to fit (and marked `truncated`),
- `more_available` is set, and
- `next_steps` says how to see more.

**Tokens are estimated** as characters ÷ 4. LocalMind doesn't know which model will read the output, so it
never claims an exact count.

## How ranking works

1. **Query handling.**
   - Words are lower-cased and accent-folded, and each is quoted, so FTS5 syntax in a query has no effect.
   - Phrases are always required.
   - With `match="auto"` (default), sections containing *all* words are gathered first, plus sections with
     *some* words. `match="all"` or `match="any"` forces one behaviour.
2. **Keyword score** = 0.65 × coverage + 0.35 × BM25 (normalised). Full-coverage sections outrank
   partial ones.
3. **Headings** are weighted × 0.75, because a bare heading says less than the passage under it.
4. **Newer editions** (`ask` only). When the question contains "current", "currently", "latest", "newest",
   "now" or "nowadays", the newest edition of a document is moved ahead of older ones.
   - Two files count as editions of one document only if their opening states the same `Document ID:`, or they
     have the same title, and both state a `Version:` or both state an ISO `Date:` (or `Effective:`, `Updated:`).
   - The newer file must score at least 75% of the older one by itself. The older one is still listed.
   - The version and date are what the file says about itself. LocalMind does not verify them.
5. **Duplicate suppression.** A passage is suppressed only when a better-ranked one repeats it: the same words,
   numbers and symbols in the same order, either as the whole passage or as whole sentences of it. There is no
   similarity threshold, so passages that differ in one word ("does" / "doesn't", "once" / "twice") are both kept.
   - **Ignored as formatting:** spacing and line breaks, common Markdown marks, bullets, quotation marks,
     hyphens, and punctuation such as commas and full stops. These marks still count in the cases LocalMind
     recognises as meaningful, such as `-5`, `1.5`, `(500)`, `6'` and `C#`. Letter case always counts.
   - **Known limits:** a difference made only by an ignored mark is not seen ("Stop, Tomas" / "Stop Tomas").
     Sentences are found by their punctuation, so an abbreviation can look like a sentence end. A repeated
     sentence can mean something else in its new surroundings. Reworded copies are not detected and are all shown.
   - **PDF tables:** a table and the text of its own page are treated as repeats when the page text has every
     item of the table, in any order. Only the better-ranked one is returned, so if that is the table, other
     text on the page may be left out. Read the whole document when that matters.
   - **Headings:** a heading is left out when a passage under it is shown, because the passage's reference already
     includes it, or when the text of the same PDF page has it.
   - Other documents that repeat a passage are named in `also_in`, except when only a heading matched.
6. **Grouping.** Sections are grouped per document (and per version). Documents are ordered by their
   best section.

**Markdown output is shorter than JSON.** To save tokens, `render_markdown` leaves out what can be inferred:
`matched_terms`; `coverage` when every query word is present; an excerpt's `relevance` when it equals the
document's; and the collection when it is `default`. JSON has every field.

## Filters and versions

- `collections=[...]` returns only those collections, so search one collection and nothing else leaks in.
- `file_types=["pdf", "docx", ...]` and `document_ids=[...]` narrow further.
- `imported_after`, `imported_before` take ISO-8601 dates (inclusive and exclusive).
- `versions="current"` is the default. `versions="all"` also searches earlier versions; their results
  are marked `is_current_version=false`.

## Semantic and hybrid search (optional)

```bash
pip install "localmind-vault[semantic] @ git+https://github.com/vatsaltank28/LocalMind"
```

```python
from localmind.retrieval import index_embeddings
index_embeddings(vault, allow_download=True)   # first time only: downloads the model (~67 MB)
index_embeddings(vault)                        # later: embeds only new sections, fully offline
```

- **Backend:** FastEmbed (Apache-2.0) running `BAAI/bge-small-en-v1.5` (MIT) through ONNX Runtime on the CPU.
  **No external embedding API.**
- **Embeddings** are stored in the vault (`embeddings` table, float32, normalised).
- **Downloads:** the model downloads only when you pass `allow_download=True`. Every other call loads it
  with `local_files_only=True`, so retrieval never uses the network (this is tested with sockets blocked).
- **Model location:** `<vault>/models/` by default, or `$LOCALMIND_MODELS_DIR`. It is not included in backups.
- **Search modes:**
  - `search="keyword"` uses FTS5 only, and always works.
  - `search="semantic"` uses embedding similarity only.
  - `search="hybrid"` combines both rankings with reciprocal rank fusion (k = 60), plus a small boost for
    exact wording.
  - `search="auto"` (default) uses hybrid when an index exists and the model is available locally, and
    otherwise keyword search. The reason is reported in `interpreted.search_reason`.
- **Re-indexing:** documents imported after indexing are found by the keyword half of hybrid search right
  away. Run `index_embeddings` again to include them semantically.

**Limitations:**
- Sections are embedded from their first ~2,000 characters.
- Results below cosine 0.5 are dropped. This is a heuristic for bge-small and is not tuned per corpus.
- On very small or mixed vaults, bge-small gives related and unrelated passages similar absolute
  similarity (about 0.6 in our demo). Use `similarity`, hybrid search, or a `collections` filter to stay precise.
- The default model is English-only.

## Known limitations

- **Chinese/Japanese** text without spaces isn't split into words by the FTS5 `unicode61` tokenizer, so
  keyword search over it is weak. Semantic search with a multilingual model is the planned path.
- **Stopwords** are English only. They are dropped only in `ask`, never in `search`.
- **Time phrases** are a small fixed list. Anything else should be passed as explicit dates by the calling AI.
