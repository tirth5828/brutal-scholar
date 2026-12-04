"""Local BibTeX: the resolver's first step, fully offline. WORKSTREAM C owns this file.

A researcher often has a .bib (or the ACL Anthology's anthology.bib.gz) next to
their PDFs. It is better metadata than the largest font on page 1, and reading
it sends nothing anywhere. Matching is by ACL Anthology ID (the `url` field),
then DOI, then arXiv `eprint`.
"""
from __future__ import annotations

import gzip
import re
from pathlib import Path

from .identity import normalise_arxiv, normalise_doi
from .model import Author, Ids, Resolved

_FIELD = r'\b{name}\s*=\s*(?:"(.*?)"|\{{(.*?)\}})\s*,?\s*\n'
_URL_ACL = re.compile(r'url\s*=\s*["{]https://aclanthology\.org/([^/"}]+)/?["}]')


def clean_tex(s: str) -> str:
    s = re.sub(r"[{}]", "", s)
    s = s.replace("\\&", "&").replace("--", "-")
    return re.sub(r"\s+", " ", s).strip()


def _field(block: str, name: str) -> str | None:
    m = re.search(_FIELD.format(name=name), block, re.S)
    if not m:
        return None
    return clean_tex(m.group(1) if m.group(1) is not None else m.group(2))


class LocalBib:
    """Lazily parsed lookup over the configured BibTeX files."""

    def __init__(self, bib_files: list[str]):
        self.bib_files = [str(b) for b in bib_files]
        self._acl: dict[str, str] | None = None
        self._doi: dict[str, str] = {}
        self._arxiv: dict[str, str] = {}

    def _load(self) -> None:
        if self._acl is not None:
            return
        self._acl = {}
        for bib in self.bib_files:
            p = Path(bib)
            if not p.is_file():
                continue
            opener = gzip.open if p.name.endswith(".gz") else open
            with opener(p, "rt", encoding="utf-8", errors="replace") as fh:
                data = fh.read()
            for block in data.split("\n@"):
                m = _URL_ACL.search(block)
                if m:
                    self._acl.setdefault(m.group(1).lower(), block)
                doi = normalise_doi(_field(block, "doi"))
                if doi:
                    self._doi.setdefault(doi, block)
                eprint = normalise_arxiv(_field(block, "eprint"))
                if eprint:
                    self._arxiv.setdefault(eprint, block)

    def lookup(self, ids: Ids) -> Resolved | None:
        if not self.bib_files:
            return None
        self._load()
        block = None
        if ids.acl:
            block = self._acl.get(ids.acl.lower())
        if block is None and ids.doi:
            block = self._doi.get(normalise_doi(ids.doi) or "")
        if block is None and ids.arxiv:
            block = self._arxiv.get(ids.arxiv)
        if block is None:
            return None
        title = _field(block, "title")
        if not title:
            return None
        authors = [Author(name=clean_tex(" ".join(reversed([p.strip() for p in a.split(",", 1)]))))
                   for a in re.split(r"\s+and\s+", _field(block, "author") or "") if a.strip()]
        year = _field(block, "year")
        venue = _field(block, "booktitle") or _field(block, "journal")
        fields = {"title": "local-bib"}
        if authors:
            fields["authors"] = "local-bib"
        if venue:
            fields["venue"] = "local-bib"
        return Resolved(state="local", ids=Ids(doi=normalise_doi(_field(block, "doi"))), title=title, authors=authors,
                        venue=venue, year=int(year) if year and year.isdigit() else None, sources=fields)
