# Worked requests

Each example shows what the user said, the commands to run, and what to look for in the result.

## "What did I save about TCP congestion control?"

```bash
localmind ask "What did I save about TCP congestion control?" --format markdown
```

Answer from the excerpts, citing each with `(filename, ref)`. If the header shows `Limits applied`
and the question needs more, rerun with `--mode standard`.

## "Find exactly where I wrote 'slow start threshold'"

```bash
localmind search '"slow start threshold"' --format markdown
```

Quoted words must appear together, in that order. Nothing found means the exact phrase isn't in the
vault. Say so, and offer to search the words without quotes.

## "Compare how my two database notes explain transactions"

```bash
localmind library --format json
localmind compare "transactions" --doc 1a2b3c4d5e6f7a8b --doc 9f8e7d6c5b4a3f2e --format markdown
```

Take the two IDs from `library` (the IDs above are placeholders). `compare` reports any named document
with no matching evidence. Say that it is missing; don't fill the gap yourself. Present each document's
position with citations, then your comparison, labelled as your interpretation.

## "Compare the database concepts I studied last month"

```bash
localmind compare "database concepts" --format markdown
```

`compare` without `--doc` gathers the best-matching documents and applies "last month" as an import-date
filter. If fewer than two documents match, say so and offer to name documents.

## "What's on slide 12 of my lecture 7 deck?"

```bash
localmind library --format json
localmind library 1a2b3c4d5e6f7a8b --text
```

Find the deck's ID, read its text, and look for the `slide 12` reference. Quote that slide.

## "Only search my college notes"

```bash
localmind collections
localmind ask "normalization" --collection college --format markdown
```

## "Did anything in my PDFs mention indemnity?"

```bash
localmind search "indemnity" --type pdf --mode standard --format markdown
```

## "Add everything in my Semester 2 folder"

```bash
localmind extract "D:\College\Semester 2" --recursive --collection college --format json
```

Report the counts (`created`, `new_version`, `unchanged`, `failed`, `skipped_unsupported`) and any
`warnings` on partial files. Create the collection first if it doesn't exist:
`localmind collections create college`.

## "I updated my notes; what did the old version say?"

```bash
localmind search "retention policy" --all-versions --format markdown
```

Results from earlier versions are marked `(older version)`. Cite the version, for example "v1".

## "Delete the duplicate report"

```bash
localmind delete 1a2b3c4d5e6f7a8b
```

This prints a plan and a token and exits with code 2. Nothing has been deleted at this point. Show the
user the plan, wait for their explicit yes, and only then run:

```bash
localmind delete 1a2b3c4d5e6f7a8b --confirm 0123456789abcdef
```

## Nothing found

```bash
localmind ask "kubernetes autoscaling" --format markdown
localmind ask "kubernetes autoscaling" --match any --format markdown
```

If both return "No stored information matches", tell the user the vault has nothing on it. Offer to
add a file, or to answer from general knowledge, clearly marked as not from their files.
