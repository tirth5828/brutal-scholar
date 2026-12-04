"""Frozen contracts. CONTRACT FILE: owned by the lead; do not edit in a workstream.

If a workstream needs a change here, it reports the need; it does not edit.
The signatures below are the seams between workstreams. Behind them, each
workstream owns its module and may add private helpers freely.

  scan.py      iter_candidates(roots, rules) -> Iterator[Candidate]   # names and stat only
               probe_pdf(path, candidate=None) -> Probe               # THE ONLY place a PDF is opened
               effective_verdict(probe, rules, candidate=None) -> (verdict, reason)   # applies the learned rules
               load_rules(path) -> dict ; census(roots, rules) -> dict ; in_latex_project(pdf_path) -> bool
  store.py     Store(paths): get, iter_entries, create, update, attach_file, merge,
               write_text, text_for, best_text
  kinds.py     decide_kind(authors, *, has_public_record, identity, is_latex_project) -> (Kind, confirmed)
               name_matches(name, identity) -> bool ; parse_author_lines(lines, identity=None) -> list[Author]
  safety.py    clean(text, limit) ; CONTENT_NOTICE          # all document text leaving the command
  identity.py  normalise_ids(ids) -> Ids ; IdentityIndex(store).find(...) -> Match | None
  text.py      pages_to_markdown(pages) -> str ; split_pages(md) -> list[str]
               front(md) -> Front ; chunk(md, size) -> list[Chunk]
  http.py      HttpTransport ; may_lookup(entry_or_probe, config) -> bool
               may_search_title(entry, config, confirmed_by_id=False) -> bool   # a title is sent only for references and leads
  resolve.py   resolve(entry, *, sources, config, offline, localbib, hints) -> Resolved   # never raises on network failure
               default_sources(paths, config) -> Sources ; resolve_probe(probe, ...) ; apply_resolved(entry, r)
               Provenance "user" marks a field the researcher edited by hand; the resolver never overwrites it.
  arxiv_html.py  fetch_arxiv_markdown(arxiv_id, version, transport) -> str | None ; html_to_markdown(html) -> str
  localbib.py  LocalBib(paths).lookup(ids) -> Resolved | None            # offline, first resolver step
  index.py     index_rows(entry, text_md) -> list[Row]                   # pure; the frozen recipe
               Index(paths, store, embedder): sync, status, search, drop
  embed.py     get_embedder() -> Embedder
  ingest.py    ingest(paths, roots, *, offline, config, progress) -> dict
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

# Names the tool only. A project URL in every request from every install is the owner's call
# (asked 2026-12-04); until then nothing here identifies a person or an account.
USER_AGENT = "brutal-scholar/{version}"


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
