"""Frozen contracts. CONTRACT FILE: owned by the lead; do not edit in a workstream.

If a workstream needs a change here, it reports the need; it does not edit.
The signatures below are the seams between modules. Behind them, each module
may add private helpers freely.

  scan.py      iter_candidates(roots, rules) -> Iterator[Candidate]   # names and stat only; applies the skip rules
               probe_pdf(path, candidate=None) -> Probe               # THE ONLY place a PDF is opened
               effective_verdict(probe, rules, candidate=None) -> (verdict, reason)   # applies the learned rules
               load_rules(path) -> dict ; Rules.of(rules) ; census(roots, rules) -> dict
               in_latex_project(pdf_path) -> bool
  rules.py     load_rules(paths) / save_rules(paths, rules) ; add_rule / remove_rule ; skips, says_paper,
               says_not_paper, wants_reconsider ; pattern_for(name)
               The one rules file is <data>/state/rules.json. Keys: skip_folders, skip_name_patterns,
               treat_as_paper, treat_as_not_paper, skip_producers, reconsider (and schema). scan.Rules
               compiles every key; rules.py answers through it. Unknown keys are kept on rewrite.
  journal.py   Journal(path): begin_run, start, probed, done, stop, forget, end_run, compact   # the scan journal
               PathList(file)   # the quarantine and the skip list: one line per path
               RunLock(file)    # one ingest at a time (paths.ingest_lock)
  store.py     Store(paths): get, get_raw, iter_entries(include_merged=False), entry_dir, create, update,
               attach_file, detach_file(id, sha1_or_path), merge(keep_id, drop_id), delete(id, force=False),
               set_field, set_status, set_kind, add_project, remove_project, add_note,
               write_text, text_for, best_text
               A hand edit (set_*) writes provenance "user" for the field it changes.
  kinds.py     decide_kind(authors, *, has_public_record, identity, is_latex_project) -> (Kind, confirmed)
               name_matches(name, identity) -> bool ; parse_author_lines(lines, identity=None) -> list[Author]
  safety.py    clean(text, limit) ; CONTENT_NOTICE          # all document text leaving the command
  model.py     Entry.summary() / Entry.view()                # everything printed for an agent; every field cleaned
               shown_path(path)                              # a file path for printing: spaces kept, nothing invisible
  identity.py  normalise_ids(ids) -> Ids
               IdentityIndex(store): find(ids, *, sha1, path, title, first_author) -> Match | None ; add(entry),
               remove(entry_id), refresh()   # after a merge: remove the dropped id, add the kept entry again
  text.py      pages_to_markdown(pages) -> str ; split_pages(md) -> list[str]
               front(md) -> Front ; chunk(md, size) -> list[Chunk]
  http.py      HttpTransport ; may_lookup(entry_or_probe, config) -> bool
               may_search_title(entry, config, confirmed_by_id=False) -> bool   # a title is sent only for references and leads
  resolve.py   resolve(entry, *, sources, config, offline, localbib, hints) -> Resolved   # never raises on network failure
               default_sources(paths, config) -> Sources ; resolve_probe(probe, ...) ; apply_resolved(entry, r)
               Provenance "user" marks a field the researcher edited by hand; the resolver never overwrites it.
               title_source "placeholder" marks a stand-in title: always replaced, never sent to a source.
  arxiv_html.py  fetch_arxiv_markdown(arxiv_id, version, transport) -> str | None ; html_to_markdown(html) -> str
  localbib.py  LocalBib(paths).lookup(ids) -> Resolved | None            # offline, first resolver step
  index.py     index_rows(entry, text_md) -> list[Row]                   # pure; the frozen recipe
               Index(paths, store, embedder): sync(progress=None, dry_run=False) -> SyncReport, status,
               search, similar(ref, k, filters), drop, purge_deleted(entry_ids=())
               BSError code MODEL_MISSING when the embedding model is not on the machine.
  embed.py     get_embedder(threads=None, configured_threads=None) -> Embedder
               Threads: --threads, else BRUTAL_SCHOLAR_EMBED_THREADS, else Config.embed_threads.
  ingest.py    ingest(paths, roots, *, offline, config, progress, sync_index, limit, rescan, deep_text, prefill) -> dict
               status, list_quarantine, list_skipped, forget_skipped, answer_quarantine
  fsutil.py    read_text, write_text_atomic, read_json, write_json_atomic, append_jsonl, read_jsonl,
               remove(path), remove_tree(path), create_exclusive(path, text) -> bool
  paths.py     DataPaths: a property for each file and folder of the data folder (rules, scan_journal,
               quarantine, skip_list, ingest_lock, library_map, entries_cache, ...).
"""
from __future__ import annotations

from typing import Protocol, Sequence, runtime_checkable

import numpy as np

# --- the retrieval recipe (from the 2026-12-01 bake-off; changing any of it changes RECIPE) ---
# Document text  = title + ". " + abstract          (abstract shorter than 200 chars gets intro[:1500] appended)
# Chunk texts    = intro cut in 1,000-char slices, at most 3, slices of 200 chars or fewer dropped
# Paper score    = the best cosine similarity over its tier 0 and tier 1 rows
# Measured: title+abstract alone R@5 0.925; with the chunks R@5 1.0, MRR 0.906.
RECIPE = "ta+intro3x1000/v1"
ABSTRACT_MAX = 2500
INTRO_MAX = 2500
ABSTRACT_MIN_FOR_STANDALONE = 200
INTRO_FALLBACK_CHARS = 1500
CHUNK_SIZE = 1000
CHUNK_MAX = 3
CHUNK_MIN_CHARS = 200          # a slice must be LONGER than this to be kept

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
EMBED_DIM = 384
EMBED_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
EMBED_DOC_PREFIX = ""

TIER_FRONT, TIER_INTRO, TIER_FULLTEXT = 0, 1, 2

# Text files are named text/<sha1[:12]>.<parser>.md. Best first:
PARSER_PREFERENCE = ("arxiv-latex", "arxiv-html", "docling", "pypdf")
TEXT_KEY_LEN = 12

PAGE_MARK = "<!-- page {n} -->"          # written before each page's text; n is 1-based

# Paper-or-not thresholds (bake-off scan_papers.py)
MIN_PAGES, MAX_PAGES = 4, 120
MIN_PAGE1_CHARS = 200

# Names the tool and its public page, as the paper sources ask of automated clients
# (decided 2026-12-13, switched on with the public release). No person, email or account.
USER_AGENT = "brutal-scholar/{version} (+https://github.com/tirth5828/brutal-scholar)"


@runtime_checkable
class Embedder(Protocol):
    """Turns text into L2-normalised float32 vectors of EMBED_DIM."""
    fingerprint: str                       # model + library version + dim + prefixes

    def docs(self, texts: Sequence[str]) -> np.ndarray: ...
    def queries(self, texts: Sequence[str]) -> np.ndarray: ...


class Response(Protocol):
    status: int
    headers: dict
    body: bytes
    url: str
    from_cache: bool


class Transport(Protocol):
    """The one way out to the network. Paces per host across processes, retries,
    caches, logs every request to the outbound log, and never reads the environment."""

    def get(self, url: str, *, accept: str = "application/json", purpose: str = "") -> Response: ...

    def budget_left(self, host: str) -> int:
        """Searches left today for a host with a daily budget (OpenAlex); a large number otherwise."""
        ...
