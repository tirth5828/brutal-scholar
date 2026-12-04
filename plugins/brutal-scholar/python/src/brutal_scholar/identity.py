"""Identity: one entry per work. WORKSTREAM A owns this file.

Lookup order: file hash, path, DOI, arXiv ID, ACL Anthology ID, OpenAlex ID,
then a fuzzy title + first-author match (fuzzy is workstream A's to build).
"""
from __future__ import annotations

import re

from .model import Ids, Match

_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)\s*", re.I)
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?$", re.I)
_ACL_DOI = re.compile(r"^10\.18653/v1/(.+)$", re.I)
_ARXIV_ID = re.compile(r"^(?:arxiv:)?(\d{4}\.\d{4,5})(v\d+)?$", re.I)


def normalise_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = _DOI_PREFIX.sub("", doi.strip()).rstrip(".,;)").lower()
    return d or None


def normalise_arxiv(arxiv: str | None) -> str | None:
    if not arxiv:
        return None
    m = _ARXIV_ID.match(arxiv.strip())
    return m.group(1) if m else arxiv.strip().lower()


def normalise_ids(ids: Ids) -> Ids:
    """Lower-case DOIs, strip versions, and move arXiv and ACL DOIs to their own keys."""
    out = Ids(doi=normalise_doi(ids.doi), alt_dois=[d for d in (normalise_doi(x) for x in ids.alt_dois) if d],
              arxiv=normalise_arxiv(ids.arxiv), acl=(ids.acl or None), openalex=ids.openalex, dblp=ids.dblp)
    if out.acl:
        out.acl = out.acl.strip().lower()
    for d in [out.doi, *out.alt_dois]:
        if not d:
            continue
        m = _ARXIV_DOI.match(d)
        if m and not out.arxiv:
            out.arxiv = m.group(1)
        m = _ACL_DOI.match(d)
        if m and not out.acl:
            out.acl = m.group(1).lower()
    if out.doi and (_ARXIV_DOI.match(out.doi)):
        out.doi = None      # an arXiv DOI is not the work's DOI
    return out


def norm_path(path: str) -> str:
    return path.replace("\\", "/").casefold()


class IdentityIndex:
    """In-memory lookup over the store's entries. Rebuilt on demand; cheap at library scale."""

    def __init__(self, store):
        self.store = store
        self.refresh()

    def refresh(self) -> None:
        self._sha1, self._path, self._doi, self._arxiv, self._acl, self._openalex = {}, {}, {}, {}, {}, {}
        for e in self.store.iter_entries():
            self.add(e)

    def add(self, e) -> None:
        if e.merged_into:
            return
        for f in e.files:
            self._sha1.setdefault(f.sha1, e.id)
            self._path.setdefault(norm_path(f.path), e.id)
        ids = e.ids
        for d in [ids.doi, *ids.alt_dois]:
            if d:
                self._doi.setdefault(d, e.id)
        if ids.arxiv:
            self._arxiv.setdefault(ids.arxiv, e.id)
        if ids.acl:
            self._acl.setdefault(ids.acl, e.id)
        if ids.openalex:
            self._openalex.setdefault(ids.openalex, e.id)

    def find(self, ids: Ids | None = None, *, sha1: str | None = None, path: str | None = None,
             title: str | None = None, first_author: str | None = None) -> Match | None:
        if sha1 and sha1 in self._sha1:
            return Match(self._sha1[sha1], "sha1")
        if path and norm_path(path) in self._path:
            return Match(self._path[norm_path(path)], "path")
        if ids is not None:
            ids = normalise_ids(ids)
            for d in [ids.doi, *ids.alt_dois]:
                if d and d in self._doi:
                    return Match(self._doi[d], "doi")
            if ids.arxiv and ids.arxiv in self._arxiv:
                return Match(self._arxiv[ids.arxiv], "arxiv")
            if ids.acl and ids.acl in self._acl:
                return Match(self._acl[ids.acl], "acl")
            if ids.openalex and ids.openalex in self._openalex:
                return Match(self._openalex[ids.openalex], "openalex")
        # Fuzzy title + first author: workstream A.
        return None
