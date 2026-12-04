"""The metadata resolver. WORKSTREAM C owns this file.

Order: local BibTeX (offline), then arXiv by ID, then DOI (OpenAlex or Crossref),
then a title match. It never raises on a network failure: it reports a state.
Phase 0 has only the offline step.
"""
from __future__ import annotations

from .config import Config
from .http import may_lookup
from .localbib import LocalBib
from .model import Entry, Resolved


def resolve(entry: Entry, *, sources=None, config: Config, offline: bool = False,
            localbib: LocalBib | None = None) -> Resolved:
    localbib = localbib or LocalBib(config.bib_files)
    found = localbib.lookup(entry.ids)
    if found is not None:
        return found
    if offline or sources is None:
        return Resolved(state="deferred" if not offline else "local", note="no source consulted")
    if not may_lookup(entry, config):
        return Resolved(state="skipped", note="lookups are not allowed for this entry")
    return Resolved(state="deferred", note="online resolution is not built yet")


def apply_resolved(entry: Entry, r: Resolved) -> Entry:
    """Fold what the resolver learned into the entry, recording where each field came from."""
    from .identity import normalise_ids
    if r.title:
        entry.title, entry.title_source = r.title, r.sources.get("title", entry.title_source)
    if r.authors:
        entry.authors = r.authors
    if r.venue:
        entry.venue = r.venue
    if r.year:
        entry.year = r.year
    if r.abstract and not entry.abstract:
        entry.abstract = r.abstract
    if r.oa:
        entry.oa = r.oa
    for k in ("doi", "arxiv", "acl", "openalex", "dblp"):
        v = getattr(r.ids, k)
        if v and not getattr(entry.ids, k):
            setattr(entry.ids, k, v)
    entry.ids = normalise_ids(entry.ids)
    entry.provenance.update(r.sources)
    if r.state != "local" or entry.resolve_state == "local":
        entry.resolve_state = r.state
    return entry
