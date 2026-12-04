"""The data model. CONTRACT FILE: owned by the lead; do not edit in a workstream.

Vocabulary follows GLOSSARY.md: a library holds entries; an entry is exactly one
kind (own paper, draft, reference, lead). Plain files are the source of truth
(ADR 0002), so every dataclass here round-trips through plain dicts.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any, Literal

SCHEMA = 1

Kind = Literal["own-paper", "draft", "reference", "lead"]
KINDS: tuple[str, ...] = ("own-paper", "draft", "reference", "lead")

Verdict = Literal["paper", "not-paper", "personal", "unsure", "unreadable"]
VERDICTS: tuple[str, ...] = ("paper", "not-paper", "personal", "unsure", "unreadable")

ReadingStatus = Literal["unread", "skimmed", "read", "studied"]
READING_STATUSES: tuple[str, ...] = ("unread", "skimmed", "read", "studied")

# local: only local signals so far. resolved: a source confirmed the metadata.
# deferred: lookup postponed (budget, offline). skipped: lookup not allowed (draft, unsure).
ResolveState = Literal["local", "resolved", "deferred", "failed", "skipped"]

Origin = Literal["user", "fetched"]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _from_dict(cls, data: dict | None):
    """Build a dataclass from a dict, ignoring unknown keys (forward compatible)."""
    if data is None:
        return None
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names})


@dataclass
class Ids:
    """External identifiers of one work. All values are normalised (see identity.py)."""
    doi: str | None = None            # lower-case, no URL prefix
    alt_dois: list[str] = field(default_factory=list)   # e.g. the preprint's DOI once published
    arxiv: str | None = None          # versionless, e.g. "1706.03762"
    acl: str | None = None            # ACL Anthology id, e.g. "2024.acl-long.12"
    openalex: str | None = None       # e.g. "W2963403868"
    dblp: str | None = None

    def is_empty(self) -> bool:
        return not (self.doi or self.alt_dois or self.arxiv or self.acl or self.openalex or self.dblp)


@dataclass
class Author:
    name: str
    orcid: str | None = None
    openalex: str | None = None


@dataclass
class OpenAccess:
    is_oa: bool | None = None
    license: str | None = None
    url: str | None = None


@dataclass
class FileRef:
    """One copy of a paper on disk. The researcher's own files are never moved."""
    path: str                         # absolute, forward slashes
    sha1: str                         # full hex digest of the file's bytes
    size: int = 0
    mtime_ns: int = 0
    pages: int | None = None
    arxiv_version: str | None = None  # e.g. "v3", from the PDF's arXiv stamp or file name
    origin: Origin = "user"           # "fetched" files live under the data folder's papers/
    missing: bool = False
    read: bool = False
    cited: bool = False


@dataclass
class Entry:
    id: str = ""                      # stable and opaque, e.g. "e-3fa9c1d2b7"; assigned by Store.create
    slug: str = ""                    # readable folder name; may change on merge
    schema: int = SCHEMA
    kind: Kind = "reference"
    kind_confirmed: bool = False      # False while a name-only author match awaits the researcher
    ids: Ids = field(default_factory=Ids)
    title: str = ""
    title_source: str = ""            # "pdf-largest-font" | "pdf-metadata" | "local-bib" | a source name
    authors: list[Author] = field(default_factory=list)
    venue: str | None = None
    year: int | None = None
    abstract: str | None = None
    oa: OpenAccess | None = None
    status: ReadingStatus = "unread"
    projects: list[str] = field(default_factory=list)
    ideas: list[str] = field(default_factory=list)      # opaque idea IDs only (ADR 0003)
    files: list[FileRef] = field(default_factory=list)
    provenance: dict[str, str] = field(default_factory=dict)   # field name -> where it came from
    resolve_state: ResolveState = "local"
    merged_into: str | None = None    # set on a redirect tombstone left by Store.merge
    created: str = ""
    updated: str = ""
    touched: str = ""                 # last time the researcher used the entry (drives lead archiving)
    body: str = ""                    # the researcher's notes; not part of the front matter

    # -- plain-dict round trip -------------------------------------------------
    def to_front_matter(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("body", None)
        if d.get("oa") is None:
            d.pop("oa")
        if d.get("merged_into") is None:
            d.pop("merged_into")
        return d

    @classmethod
    def from_front_matter(cls, meta: dict[str, Any], body: str = "") -> "Entry":
        meta = dict(meta or {})
        names = {f.name for f in fields(cls)}
        kw = {k: v for k, v in meta.items() if k in names}
        kw["ids"] = _from_dict(Ids, kw.get("ids")) or Ids()
        kw["authors"] = [_from_dict(Author, a) if isinstance(a, dict) else Author(name=str(a))
                         for a in (kw.get("authors") or [])]
        kw["files"] = [_from_dict(FileRef, f) for f in (kw.get("files") or [])]
        kw["oa"] = _from_dict(OpenAccess, kw.get("oa"))
        kw["body"] = body
        return cls(**kw)

    def view(self, body_limit: int = 4000) -> dict[str, Any]:
        """The full entry for an agent: every document-derived field cleaned and capped.

        RULE: anything the command prints for an agent comes from `summary()` or
        `view()`, never from `to_front_matter()` (that one is for writing files).
        """
        from .safety import NAME_MAX, TITLE_MAX, clean
        d = self.summary()
        d.update({
            "title_source": self.title_source, "kind_confirmed": self.kind_confirmed,
            "abstract": clean(self.abstract, 2500) or None,
            "oa": asdict(self.oa) if self.oa else None,
            "ideas": list(self.ideas), "resolve_state": self.resolve_state,
            "files": [{"path": f.path, "sha1": f.sha1, "pages": f.pages, "arxiv_version": f.arxiv_version,
                       "origin": f.origin, "missing": f.missing, "read": f.read, "cited": f.cited}
                      for f in self.files],
            "provenance": {clean(k, 40): clean(v, NAME_MAX) for k, v in self.provenance.items()},
            "created": self.created, "updated": self.updated,
            "notes": clean(self.body, body_limit),
        })
        return d

    def summary(self) -> dict[str, Any]:
        """A compact view sized for an agent's context."""
        from .safety import NAME_MAX, TITLE_MAX, clean
        return {
            "id": self.id, "slug": self.slug, "kind": self.kind, "title": clean(self.title, TITLE_MAX),
            "authors": [clean(a.name, NAME_MAX) for a in self.authors][:6],
            "venue": clean(self.venue, NAME_MAX) or None, "year": self.year,
            "ids": {k: v for k, v in asdict(self.ids).items() if v},
            "status": self.status, "projects": self.projects, "files": len(self.files),
        }


@dataclass
class Candidate:
    """A file found by the folder walk. Built from the name and stat only: nothing is opened."""
    path: str
    name: str
    size: int
    mtime_ns: int
    name_verdict: Verdict | None = None    # "personal" when the name alone says so; "paper" when a rule accepts the path
    arxiv_from_name: str | None = None
    arxiv_version_from_name: str | None = None
    acl_from_name: str | None = None


@dataclass
class Probe:
    """What the single open of a PDF found. Produced only by scan.probe_pdf."""
    path: str
    sha1: str
    size: int
    mtime_ns: int
    n_pages: int
    verdict: Verdict
    reasons: list[str] = field(default_factory=list)
    ids: Ids = field(default_factory=Ids)
    arxiv_version: str | None = None
    title: str = ""
    title_source: str = ""
    meta_title: str = ""
    author_lines: list[str] = field(default_factory=list)   # raw lines near the title; may be empty
    pages: list[str] | None = None    # page texts; None unless the verdict is paper or unsure
    flags: list[str] = field(default_factory=list)          # "tiny-text", "line-numbers", "no-text-layer"
    producer: str = ""                # the PDF's Producer and Creator fields, for the skip_producers rule
    creator: str = ""


@dataclass
class Front:
    """The front of a paper as retrieval text: abstract and the start of the introduction."""
    abstract: str = ""
    intro: str = ""


@dataclass
class Chunk:
    text: str
    ord: int
    page: int | None = None
    section: str | None = None


@dataclass
class TextRef:
    path: str
    key: str                          # sha1[:12] of the file the text came from
    parser: str                       # "pypdf" | "arxiv-html" | "arxiv-latex" | "docling"
    markdown: str


@dataclass
class Row:
    """One row of the index. Built by index.index_rows from plain files only."""
    row_id: str                       # "<entry_id>:<tier>:<ord>"
    entry_id: str
    tier: int                         # 0 title+abstract, 1 first-section chunk, 2 later full text
    ord: int
    text: str
    kind: str = "reference"
    year: int = 0
    venue: str = ""
    projects_s: str = ""              # "|p1|p2|" so one LIKE filters by project
    page: int = 0
    section: str = ""


@dataclass
class Hit:
    entry_id: str
    score: float                      # cosine similarity (vector) or the full-text score (exact)
    tier: int
    text: str
    mode: str = "vector"


@dataclass
class Match:
    entry_id: str
    by: str                           # "sha1" | "path" | "doi" | "arxiv" | "acl" | "openalex" | "fuzzy"
    score: float = 1.0


@dataclass
class Resolved:
    """What the resolver learned. It never raises on a network failure."""
    state: ResolveState = "local"
    ids: Ids = field(default_factory=Ids)
    title: str | None = None
    authors: list[Author] = field(default_factory=list)
    venue: str | None = None
    year: int | None = None
    abstract: str | None = None
    oa: OpenAccess | None = None
    sources: dict[str, str] = field(default_factory=dict)    # field name -> source name
    note: str = ""


@dataclass
class SyncReport:
    added: int = 0
    removed: int = 0
    unchanged: int = 0
    rows: int = 0
    rebuilt: bool = False
    seconds: float = 0.0
