# LocalMind command reference (for agents)

Every command accepts `--format text|markdown|json` (`-f`). Agents should use `markdown` or `json`.

**Exit codes:**
- `0` ok
- `1` error (the message is on stderr; with `-f json` it is `{"error", "hint"}` on stdout)
- `2` usage error, or confirmation required

**Global options go before the command:**
- `localmind --home <folder> <command>` uses another vault.
- `-q` hides progress.

## Retrieval

| CLI | MCP tool | Use |
|---|---|---|
| `localmind ask "<question>"` | `localmind_ask` | Natural question → evidence grouped by document |
| `localmind search "<words>"` | `localmind_search` | Exact words; `'"a phrase"'` for an exact phrase |
| `localmind compare "<topic>" --doc <id> --doc <id>` | `localmind_compare` | Same topic across documents (budget split evenly) |
| `localmind library [<id>] [--text] [--version N]` | `localmind_list_documents`, `localmind_get_document` | List documents, or one document's versions and full text |
| `localmind collections` | `localmind_list_collections` | Collection names and counts |
| `localmind status` | `localmind_status` | Vault location, counts, OCR and semantic availability |

**Options for `ask` and `search`** (`compare` takes `--doc`, `--collection`, `--mode`, `--search`,
`--max-tokens`):

| Option | Values | Notes |
|---|---|---|
| `--mode`, `-m` | `compact` (default), `standard`, `detailed`, `full` | More excerpts and longer windows; `detailed`/`full` add the nearest heading |
| `--collection`, `-c` | name, repeatable | Search only these collections |
| `--type`, `-t` | `pdf`, `docx`, `pptx`, `xlsx`, `md`, `txt`, `csv`, `json`, `image`, repeatable | Only these file types |
| `--doc`, `-d` | document id, repeatable | Only these documents |
| `--search` | `auto` (default), `keyword`, `semantic`, `hybrid` | `auto` uses hybrid when an embedding index exists |
| `--match` | `auto` (default), `all`, `any` | `any` widens to documents containing some of the words |
| `--max-tokens` | integer ≥ 50 | Estimated budget (characters ÷ 4; not an exact count) |
| `--max-results` | integer ≥ 1 | Most excerpts in total |
| `--min-relevance` | 0–1 | Drop weaker excerpts |
| `--offset` | integer ≥ 0 | Skip documents, for paging |
| `--all-versions` | flag | Include earlier versions (marked as older) |
| `--no-time` | flag (`ask` only) | Don't treat "last month" and similar as date filters |

## JSON result fields (from `-f json`)

- `documents[]`: `document_id`, `filename`, `collection`, `version`, `is_current_version`, `file_type`,
  `relevance`, `excerpts[]`.
- `excerpts[]`: `text` (verbatim), `ref_label` (cite this), `ref` (structured: `kind`, `page`, `slide`,
  `sheet`, `cell_range`, `line_start`/`line_end`, `heading_path`), `relevance` (0–1, relative to the
  best match), `truncated`, `context`, `also_in` (other documents with this passage or part of it).
- `interpreted`: `terms`, `phrases`, `dropped_words`, `search_used`, `search_reason`, `match_used`,
  `filters`, `time_filter`.
- `totals`: matching, returned and omitted counts, plus `duplicates_suppressed`.
- `budget`: `estimated_tokens` (an estimate).
- `more_available`, `limits_applied[]`, `next_steps[]`, `message` (set when nothing matched), `notice`.

## Adding and managing

| CLI | MCP tool |
|---|---|
| `localmind init` | `localmind_init` |
| `localmind extract <paths…> [--recursive] [-c <collection>] [--reprocess]` | `localmind_extract` |
| `localmind collections create <name> [-d "<description>"]` | `localmind_create_collection` |
| `localmind index [--download]` | `localmind_build_semantic_index` (`allow_download`) |
| `localmind backup [--out <file>]` | `localmind_backup` |
| `localmind restore <archive> --target <new folder>` | `localmind_restore_backup` |
| `localmind export markdown\|json [--out <folder>]` | `localmind_export` |
| `localmind delete <id>`, then `localmind delete <id> --confirm <token>` | `localmind_plan_delete`, then `localmind_delete_document` |

Collection names use lowercase letters, digits, `-` and `_`.

The extract summary reports each file as `created`, `new_version`, `unchanged` (a duplicate by
SHA-256) or `failed`. Unsupported files inside folders are skipped and counted.
