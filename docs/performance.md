# Performance

Measured with `tools/benchmark.py` (standard library only, fixed seed, generated test data in a temporary
folder; your own vault is never touched). Numbers below are from **one Windows 11 machine** (CPython 3.13,
AMD Family 25, 16 cores) and are given to show scale and relative change, not as guarantees. Run-to-run
noise on that machine was about ±20% for import and up to ±40% for backup, so only back-to-back
comparisons on the same data are treated as evidence. Raw results are in `benchmarks/`.

```
python tools/benchmark.py --sizes 100,1000 --out results.json   # --large adds the large-file run
```

Generated datasets are byte-identical across runs with the same seed (DOCX/XLSX/PDF timestamps are fixed).

## Phase 8.4 changes and their measured effect

| Change | Evidence | Result |
|---|---|---|
| Batch import writes each collection manifest once, at the end (was after every file: quadratic) | 1,000 docs, old and new alternated twice | First import 80–89 s → 50–60 s (about 35% faster) |
| Document listing in one SQL query (was one per document) | statement-count tests | constant number of queries |
| Keyword search: accent folding skips per-character work for ASCII text; candidate text tokenised once | 1,000 docs, same vault, alternated | warm median 291–387 ms → 74–82 ms; identical results |
| Restore resolves the staging folder once and creates each folder once (every member is still checked) | same 1,000-doc archive, 3 alternating runs | 12.6–15.1 s → 9.7–13.5 s (about 20%); identical restored files |

## Scale: 10,000 documents (after the manifest fix, before the search and restore changes)

| | 10,000 docs (64 MB of mixed files) |
|---|---|
| First import | 595 s (16.8 docs/s, about the same throughput as at 1,000 docs) |
| Re-import, all duplicates | 21.9 s |
| Keyword search, warm median / p95 | 499 / 651 ms |
| Backup / export / restore | 87 s / 19 s / 102 s |
| Vault size | 222 MB (database 91 MB) |

**The speed-up over the old implementation at 10,000 documents was not measured** (the old-code run was not
completed). The improvement is measured at 1,000 documents only; at 10,000 the new code's throughput is shown
to stay about level.

## Large files (extraction, one file per fresh process)

| File | Process peak memory | Time |
|---|---|---|
| Text, 50 MB | 257 MB | 0.9 s |
| Text, 200 MB (the size limit) | 918 MB | 4.5 s |
| PDF, 500 pages | 83 MB | 77 s |

Text extraction uses about 4.4× the file size in memory. PDF memory stays flat, but takes about 0.15 s per
page, nearly all in heading detection; changing that is deferred because it affects extracted structure.
Semantic search was not benchmarked (it needs the embedding model downloaded).
