# Retrieval acceptance (private)

The acceptance test for search: the 40 queries of the bake-off, run against a
library built by the product itself from the researcher's own papers. It is not
shipped with the plugin and it is not part of the unit tests, because it needs
the real PDFs and the real embedding model.

## Files

| File | What it is |
|---|---|
| `queries.json` | The 40 bake-off queries: 30 topical, 10 known-item. Each names its target paper by key. |
| `run_private.py` | The runner. |
| `local.json` | Where your papers are. **Git-ignored; you write it.** |
| `out/last-run.json` | The last run's numbers. Git-ignored. It holds query IDs, ranks and counts, no paths. |

## Set up

Write `evals/retrieval/local.json`:

```json
{
  "roots": ["C:/path/to/a/folder/of/pdfs", "C:/another/folder"],
  "bib_files": ["C:/path/to/anthology.bib.gz"],
  "data_dir": "C:/scratch/brutal-scholar-eval-data"
}
```

- `roots`: the folders the bake-off scanned.
- `bib_files`: local BibTeX files for titles and abstracts (may be empty).
- `data_dir`: a scratch data folder. It must be **outside this repo**; the runner refuses otherwise. It is a
  normal data folder, so it can be deleted afterwards.

The embedding model must be on the machine: `brutal-scholar models status`, and `brutal-scholar models pull` if not.

## Run

From the repo root, with the project's Python:

```
python evals/retrieval/run_private.py
```

Without `local.json` it prints `skipped: no local.json` and exits 0.

| Option | Effect |
|---|---|
| `--skip-ingest` | Reuse the scratch data folder as it is (only syncs the index and scores). |
| `--threads N` | Threads for the embedding model. The bake-off used 8. |
| `-k N` | How deep to look for each target (default 100, the maximum). |
| `--config`, `--queries`, `--out` | Other paths for the three files. |

## What it does

1. Runs `brutal-scholar config init` and `brutal-scholar ingest <roots> --offline` through the command line, into
   the scratch data folder, with the real embedder. Nothing is fetched and no key is read; key-like environment
   variables are dropped by name before the command starts.
2. **Gate 1, coverage.** Every query's target must map to an entry. A miss is listed with its target key; it means
   ingest skipped the paper or did not find its identifier.
3. **Gate 2, retrieval.** The queries go through `Index.search` (vector mode, the default). It passes when
   recall@5 is at least 0.95.

It prints the entry and file counts, R@1, R@5, R@10 and MRR beside the bake-off's numbers, the same per query
type, every query whose target is not in the top 5 with its rank, and every rank that differs from the bake-off.

Exit code: 0 passed (or skipped), 1 a gate failed, 2 it could not start.

## The baseline

From the bake-off (363 papers, bge-small-en-v1.5, title + abstract plus three 1,000-character intro chunks):

| R@1 | R@5 | R@10 | MRR |
|---|---|---|---|
| 0.825 | 1.000 | 1.000 | 0.906 |

## Target keys

A query's target is one of `arxiv:<id>`, `acl:<Anthology id>`, `doi:<doi, lower case>` or
`hash:<first 16 hex digits of the PDF's SHA-1>`. `brutal_scholar.evalset.entry_id_keys` rebuilds these from an entry:
its identifiers, and for each attached file its hash and, when the file name is an ACL Anthology ID, that ID.
