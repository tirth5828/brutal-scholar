"""The metadata resolver. WORKSTREAM C owns this file.

The chain, stopping as soon as a source confirms the work:

  1. local BibTeX            offline, always
  2. arXiv by ID             when the entry has an arXiv ID
  3. DOI                     OpenAlex, then Crossref when OpenAlex has nothing
                             (an arXiv ID is looked up at OpenAlex through its arXiv DOI, which is free)
  4. title match             OpenAlex search, then arXiv title search

Step 4 accepts a record only when the normalised titles are at least 92 alike
(rapidfuzz ratio) and, when both sides have authors, a family name is shared.

Every source call sits behind `http.may_lookup`, and step 4 also behind
`http.may_search_title`: a title is sent only for a reference or a lead (an own
paper's title never is, since no identifier confirmed it as public by then).
The resolver never raises on a network problem; it reports a state:

  resolved   a source confirmed the work
  deferred   not asked or not answered for now: offline, budget spent, rate limited,
             network down, a block page. `resolve --pending` tries again later
  skipped    the privacy gate refused (a draft, an unconfirmed own paper with no public ID,
             or an own paper whose identifiers no source knew, so only its title was left)
  failed     the sources answered and none of them has it
  local      only the local BibTeX file was read

Fields are merged with the source of each one in `Resolved.sources`.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import replace
from typing import Sequence

from .config import Config
from .http import HttpTransport, may_lookup, may_search_title
from .identity import normalise_ids
from .localbib import LocalBib
from .model import Author, Entry, Ids, OpenAccess, Probe, Resolved
from .paths import DataPaths
from .sources import ARXIV, CROSSREF, OPENALEX, Lookup, Sources, Work

LOCAL_BIB = "local-bib"
TITLE_MATCH_MIN = 92.0
MIN_WORDS_WITHOUT_AUTHORS = 3        # a short title with no author to check it against is not matched
CITATION_LEAD = 20                   # how far ahead in citations one of several same-title works must be

# Which source is believed first, per field. A venue comes from a publisher-side record
# before arXiv's free-text journal reference; an open-access link from arXiv first (a direct PDF).
_TITLE_ORDER = (LOCAL_BIB, ARXIV, OPENALEX, CROSSREF)
_VENUE_ORDER = (LOCAL_BIB, OPENALEX, CROSSREF, ARXIV)
_ABSTRACT_ORDER = (ARXIV, OPENALEX, CROSSREF, LOCAL_BIB)
_OA_ORDER = (ARXIV, OPENALEX, CROSSREF)
# Fields the researcher or the PDF step may have set that a source record does not overwrite.
_USER = "user"
PLACEHOLDER = "placeholder"          # Entry.title_source of a stand-in title such as "(unresolved) arXiv:2401.01234"
_LOCAL_TEXT = ("", "pypdf", "pdf", "docling", "arxiv-html", "arxiv-latex")


def default_sources(paths: DataPaths, config: Config) -> Sources:
    """The three clients over the real transport. Anonymous: no key is read or sent."""
    return Sources(HttpTransport(paths, config=config))


# --------------------------------------------------------------------------- matching


def norm_title(title: str | None) -> str:
    """Lower-case, accents and punctuation dropped, single spaces."""
    text = unicodedata.normalize("NFKD", title or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    return re.sub(r"\s+", " ", "".join(ch if ch.isalnum() else " " for ch in text)).strip()


def title_score(a: str | None, b: str | None) -> float:
    """0 to 100. The plain ratio on purpose: a token-set ratio calls
    "Attention Is All You Need" and "Attention Is All You Need in Speech Separation" identical."""
    from rapidfuzz import fuzz
    na, nb = norm_title(a), norm_title(b)
    return float(fuzz.ratio(na, nb)) if na and nb else 0.0


_SUFFIX = {"jr", "sr", "ii", "iii", "iv"}


def _name_tokens(name: str) -> list[str]:
    return [t for t in norm_title(name).split() if t not in _SUFFIX]


def family_name(name: str) -> str:
    """"vaswani" from "Ashish Vaswani" or from "Vaswani, Ashish"."""
    if "," in name:
        tokens = _name_tokens(name.split(",", 1)[0])
        return tokens[-1] if tokens else ""
    tokens = _name_tokens(name)
    return tokens[-1] if tokens else ""


def authors_overlap(a: Sequence[Author], b: Sequence[Author]) -> bool | None:
    """Do the two author lists share a family name? None when either list is empty.

    A family name of one side is looked for among all name parts of the other,
    so "Kaiming He" and "He, Kaiming" still meet when a source swaps the order.
    """
    if not a or not b:
        return None
    fam_a = {family_name(x.name) for x in a} - {""}
    fam_b = {family_name(x.name) for x in b} - {""}
    all_a = {t for x in a for t in _name_tokens(x.name) if len(t) > 1}
    all_b = {t for x in b for t in _name_tokens(x.name) if len(t) > 1}
    return bool((fam_a & all_b) or (fam_b & all_a))


def _in_hints(work: Work, hints: Sequence[str]) -> bool:
    """Is one of the record's family names among the words printed near the PDF's title?"""
    text = norm_title(" ".join(hints))
    words = set(text.split())
    for family in (family_name(a.name) for a in work.authors):
        # A long name may be glued to a footnote mark ("vaswani1"); a short one ("he", "li") must stand alone.
        if family in words or (len(family) >= 5 and family in text):
            return True
    return False


def _published(work: Work) -> bool:
    doi = work.ids.doi or ""
    return bool(doi) and not doi.startswith("10.48550/")


def _cited(work: Work) -> int:
    n = work.extra.get("cited_by_count")
    return n if isinstance(n, int) else 0


def match_title(title: str, authors: Sequence[Author], candidates: Sequence[Work],
                hints: Sequence[str] = ()) -> tuple[Work | None, str]:
    """The candidate that is this work, or None, and a sentence saying why.

    `hints` are raw lines near the title on the PDF's first page (Probe.author_lines);
    they stand in for authors when the entry has none yet.
    """
    scored = sorted(((title_score(title, w.title), w) for w in candidates), key=lambda p: -p[0])
    close = [(s, w) for s, w in scored if s >= TITLE_MATCH_MIN]
    if not close:
        best = f" (closest {scored[0][0]:.0f})" if scored else ""
        return None, f"no title is at least {TITLE_MATCH_MIN:.0f} alike{best}"
    evidence = True
    if authors:
        kept = [(s, w) for s, w in close if authors_overlap(authors, w.authors) is not False]
        if not kept:
            return None, "a title matches but its authors are different people"
    elif hints:
        kept = [(s, w) for s, w in close if _in_hints(w, hints)]
        if not kept:
            return None, "a title matches but none of its authors is named on the first page"
    else:
        evidence = False
        if len(norm_title(title).split()) < MIN_WORDS_WITHOUT_AUTHORS:
            return None, "the title is too short to match without an author to check"
        kept = close
    # Group the candidates into works: a preprint and its published version share authors.
    groups: list[list[tuple[float, Work]]] = []
    for s, w in kept:
        for g in groups:
            if authors_overlap(g[0][1].authors, w.authors) is not False:
                g.append((s, w))
                break
        else:
            groups.append([(s, w)])
    groups.sort(key=lambda g: (-max(s for s, _ in g), -max(_cited(w) for _, w in g)))
    note = ""
    top = max(s for s, _ in groups[0])
    rivals = [g for g in groups if max(s for s, _ in g) >= top - 1.0]     # equally good titles
    if len(rivals) > 1 and not evidence:
        rivals.sort(key=lambda g: -max(_cited(w) for _, w in g))
        first, second = (max(_cited(w) for _, w in g) for g in rivals[:2])
        if first < 100 or first < CITATION_LEAD * max(second, 1):
            return None, f"{len(rivals)} different works share this title and there is no author to tell them apart"
        note = f"; {len(rivals)} works share the title, the far most cited was taken"
        groups = rivals
    group = sorted(groups[0], key=lambda p: (-p[0], not _published(p[1]), -_cited(p[1])))
    score, best = group[0]
    arxiv_id = best.ids.arxiv or next((w.ids.arxiv for _, w in group[1:] if w.ids.arxiv), None)
    if arxiv_id != best.ids.arxiv:               # the same work's preprint record holds the arXiv ID
        best = replace(best, ids=replace(best.ids, arxiv=arxiv_id))
    return best, f"matched by title ({score:.0f}) at {best.source}{note}"


# --------------------------------------------------------------------------- merging


def _from_resolved(r: Resolved, source: str) -> Work:
    return Work(source=source, title=r.title or "", authors=list(r.authors), year=r.year, venue=r.venue,
                abstract=r.abstract, ids=r.ids, oa=r.oa)


def _same_person(a: Author, b: Author) -> bool:
    ta, tb = _name_tokens(a.name), _name_tokens(b.name)
    if not ta or not tb:
        return False
    if ta == tb or sorted(ta) == sorted(tb):
        return True
    # "A. Vaswani" and "Ashish Vaswani": same family name, first names agree on the initial.
    return family_name(a.name) == family_name(b.name) and ta[0][:1] == tb[0][:1]


class _Fold:
    """Collects one record per source and picks each field from the most trusted one that has it."""

    def __init__(self):
        self.works: list[Work] = []

    def add(self, work: Work) -> None:
        self.works.append(work)

    @property
    def online(self) -> bool:
        return any(w.source != LOCAL_BIB for w in self.works)

    def _pick(self, order: Sequence[str], has) -> Work | None:
        for source in order:
            for w in self.works:
                if w.source == source and has(w):
                    return w
        return None

    def ids(self) -> Ids:
        out = Ids()
        for w in sorted(self.works, key=lambda w: not _published(w)):     # a publisher DOI first
            for key in ("doi", "arxiv", "acl", "openalex", "dblp"):
                value = getattr(w.ids, key)
                if not value:
                    continue
                if not getattr(out, key):
                    setattr(out, key, value)
                elif key == "doi" and value != out.doi and value not in out.alt_dois:
                    out.alt_dois.append(value)
            for d in w.ids.alt_dois:
                if d != out.doi and d not in out.alt_dois:
                    out.alt_dois.append(d)
        return normalise_ids(out)

    def build(self, state: str, note: str) -> Resolved:
        r = Resolved(state=state, note=note)       # type: ignore[arg-type]
        if not self.works:
            return r
        w = self._pick(_TITLE_ORDER, lambda w: w.title)
        if w:
            r.title, r.sources["title"] = w.title, w.source
        w = self._pick(_TITLE_ORDER, lambda w: w.authors)
        if w:
            r.authors = [Author(name=a.name, orcid=a.orcid, openalex=a.openalex) for a in w.authors]
            r.sources["authors"] = w.source
            for other in self.works:               # another source may know the ORCID or OpenAlex ID
                if other is w:
                    continue
                for mine in r.authors:
                    twin = next((o for o in other.authors if _same_person(mine, o)), None)
                    if twin and ((twin.orcid and not mine.orcid) or (twin.openalex and not mine.openalex)):
                        mine.orcid, mine.openalex = mine.orcid or twin.orcid, mine.openalex or twin.openalex
                        r.sources["author_ids"] = other.source
        w = self._pick(_VENUE_ORDER, lambda w: w.venue)
        if w:
            r.venue, r.sources["venue"] = ("arXiv" if "arxiv" in w.venue.lower() else w.venue), w.source
            if w.year:                             # the year belongs with the venue that published it
                r.year, r.sources["year"] = w.year, w.source
        elif any(x.source == ARXIV for x in self.works):
            r.venue, r.sources["venue"] = "arXiv", ARXIV
        if not r.year:
            w = self._pick(_VENUE_ORDER, lambda w: w.year)
            if w:
                r.year, r.sources["year"] = w.year, w.source
        w = self._pick(_ABSTRACT_ORDER, lambda w: w.abstract)
        if w:
            r.abstract, r.sources["abstract"] = w.abstract, w.source
        w = self._pick(_OA_ORDER, lambda w: w.oa is not None and w.oa.is_oa) or \
            self._pick(_OA_ORDER, lambda w: w.oa is not None)
        if w:
            r.oa, r.sources["oa"] = OpenAccess(is_oa=w.oa.is_oa, license=w.oa.license, url=w.oa.url), w.source
        r.ids = self.ids()
        for key in ("doi", "arxiv", "acl", "openalex", "dblp"):
            value = getattr(r.ids, key)
            if value:
                owner = next((x.source for x in self.works if getattr(normalise_ids(x.ids), key) == value), None)
                if owner:
                    r.sources[f"ids.{key}"] = owner
        return r


# --------------------------------------------------------------------------- the chain


def resolve(entry: Entry, *, sources: Sources | None = None, config: Config, offline: bool = False,
            localbib: LocalBib | None = None, hints: Sequence[str] = ()) -> Resolved:
    """Find the entry's metadata. See the module docstring for the chain and the states.

    `hints`: raw author lines from the PDF's first page (Probe.author_lines), used to
    check a title match while the entry has no authors yet.
    """
    localbib = localbib if localbib is not None else LocalBib(config.bib_files)
    fold = _Fold()
    base = localbib.lookup(entry.ids)
    if base is not None:
        fold.add(_from_resolved(base, LOCAL_BIB))

    if offline or config.offline:
        return fold.build("local", "local BibTeX only (offline)") if base is not None else \
            Resolved(state="deferred", note="offline: no source was asked")
    if not may_lookup(entry, config):
        return fold.build("skipped", "lookups are not allowed for this entry")
    if sources is None:
        return fold.build("deferred", "no source was given")

    ids = normalise_ids(Ids(doi=entry.ids.doi or (base.ids.doi if base else None), alt_dois=list(entry.ids.alt_dois),
                            arxiv=entry.ids.arxiv or (base.ids.arxiv if base else None),
                            acl=entry.ids.acl or (base.ids.acl if base else None),
                            openalex=entry.ids.openalex, dblp=entry.ids.dblp))
    waiting: list[str] = []          # sources that could not answer for now
    notes: list[str] = []

    def take(lookup: Lookup, what: str) -> bool:
        if lookup.ok:
            fold.add(lookup.work)
            return True
        if lookup.status == "deferred":
            waiting.append(f"{lookup.source}: {lookup.reason}")
        elif lookup.status == "error":
            notes.append(f"{what}: {lookup.reason}")
        return False

    def by_doi() -> bool:
        """OpenAlex by DOI (an arXiv ID goes as its arXiv DOI), then Crossref for a publisher DOI."""
        known = fold.ids()
        doi = ids.doi or known.doi or (f"10.18653/v1/{ids.acl}" if ids.acl else None)
        arxiv_id = ids.arxiv or known.arxiv
        if not doi and not arxiv_id:
            if ids.openalex:
                return take(sources.openalex.by_id(ids.openalex), "OpenAlex ID")
            return False
        if take(sources.openalex.by_doi(doi or f"10.48550/arxiv.{arxiv_id}"), "DOI at OpenAlex"):
            return True
        if doi and take(sources.crossref.by_doi(doi), "DOI at Crossref"):
            waiting[:] = [w for w in waiting if not w.startswith(OPENALEX)]   # Crossref answered instead
            return True
        return False

    # 2. arXiv by ID.
    found_arxiv = bool(ids.arxiv) and take(sources.arxiv.by_id(ids.arxiv), "arXiv ID")
    # 3. DOI. After arXiv answered this only adds to the record, so its failure defers nothing.
    held = list(waiting)
    found_doi = by_doi()
    if found_arxiv and not found_doi:
        waiting[:] = held

    # 4. Title match, only when no identifier led anywhere and nothing is merely waiting.
    #    A title search sends the title itself, so it has its own gate (http.may_search_title):
    #    a reference or a lead, or a work an identifier lookup above has confirmed as public.
    title_refused = False
    if not fold.online and not waiting:
        own_title = "" if entry.title_source == PLACEHOLDER else entry.title      # a stand-in title is not a title
        title = (base.title if base and base.title else own_title) or ""
        authors = (base.authors if base and base.authors else entry.authors) or []
        if not may_search_title(entry, config, confirmed_by_id=fold.online):
            title_refused = True
        elif len(norm_title(title)) < 8:
            notes.append("no title to search with")
        else:
            for search, name in ((sources.openalex.search, OPENALEX), (sources.arxiv.search_title, ARXIV)):
                lookup = search(title)
                if lookup.status == "deferred":
                    waiting.append(f"{lookup.source}: {lookup.reason}")
                    break
                if lookup.status == "error":
                    notes.append(f"title at {name}: {lookup.reason}")
                    continue
                match, why = match_title(title, authors, lookup.works, hints)
                notes.append(why if match else f"{name}: {why}")
                if match:
                    fold.add(match)
                    if name == ARXIV:              # free at OpenAlex: its ID, the venue, author IDs
                        held = list(waiting)
                        if not by_doi():
                            waiting[:] = held
                    break

    if fold.online:
        shown = fold.build("resolved", "; ".join(notes))
        if entry.title and entry.title_source != PLACEHOLDER and shown.title \
                and shown.sources.get("title") != LOCAL_BIB and title_score(entry.title, shown.title) < 60:
            shown.note = (shown.note + "; " if shown.note else "") + "the source's title differs from the one on file"
        return shown
    if waiting:
        return fold.build("deferred", "; ".join(waiting))
    if title_refused:
        notes.append("no identifier confirmed a public record, and this entry's title is not sent to a source")
        return fold.build("skipped", "; ".join(notes))
    return fold.build("failed", "; ".join(notes) or "no source has this work")


def resolve_probe(probe: Probe, *, sources: Sources | None = None, config: Config, offline: bool = False,
                  localbib: LocalBib | None = None, kind: str = "reference",
                  kind_confirmed: bool = True) -> Resolved:
    """Resolve a freshly scanned PDF before it has an entry.

    Both gates apply: the file must be a paper (never an unsure or personal file),
    and the kind it is about to get must be one that may be looked up (never a
    draft). The lines printed near the title check a title match.
    """
    if probe.verdict != "paper":
        return Resolved(state="skipped", note="only a file judged to be a paper is looked up")
    entry = Entry(kind=kind, kind_confirmed=kind_confirmed, ids=normalise_ids(probe.ids),      # type: ignore[arg-type]
                  title=probe.title, title_source=probe.title_source)
    return resolve(entry, sources=sources, config=config, offline=offline, localbib=localbib,
                   hints=probe.author_lines)


# --------------------------------------------------------------------------- applying


def apply_resolved(entry: Entry, r: Resolved) -> Entry:
    """Fold what the resolver learned into the entry, recording where each field came from.

    A field the researcher set by hand (provenance "user") is never overwritten.
    A placeholder title (title_source "placeholder", given to a paper added by its
    ID while offline) is always replaced by the first real title.
    An abstract cut from the PDF is replaced by a source's; one from a source is kept.
    A resolved entry is never set back to a weaker state.
    """
    def source_of(name: str, default: str = "") -> str:
        return r.sources.get(name, default)

    def locked(name: str) -> bool:
        return entry.provenance.get(name) == _USER

    if r.title and (not locked("title") or entry.title_source == PLACEHOLDER):
        was_placeholder = entry.title_source == PLACEHOLDER
        entry.title = r.title
        entry.title_source = source_of("title", "" if was_placeholder else entry.title_source)
        if was_placeholder and not source_of("title"):
            entry.provenance.pop("title", None)
        if source_of("title"):
            entry.provenance["title"] = source_of("title")
    if r.authors and not locked("authors"):
        entry.authors = r.authors
        for name in ("authors", "author_ids"):
            if source_of(name):
                entry.provenance[name] = source_of(name)
    if r.venue and not locked("venue"):
        entry.venue = r.venue
        if source_of("venue"):
            entry.provenance["venue"] = source_of("venue")
    if r.year and not locked("year"):
        entry.year = r.year
        if source_of("year"):
            entry.provenance["year"] = source_of("year")
    if r.abstract and not locked("abstract") and \
            (not entry.abstract or entry.provenance.get("abstract", "") in _LOCAL_TEXT):
        entry.abstract = r.abstract
        if source_of("abstract"):
            entry.provenance["abstract"] = source_of("abstract")
    if r.oa and not locked("oa"):
        entry.oa = r.oa
        if source_of("oa"):
            entry.provenance["oa"] = source_of("oa")
    entry.ids = normalise_ids(entry.ids)
    for k in ("doi", "arxiv", "acl", "openalex", "dblp"):
        v = getattr(r.ids, k)
        if not v:
            continue
        if not getattr(entry.ids, k):
            setattr(entry.ids, k, v)
            if source_of(f"ids.{k}"):
                entry.provenance[f"ids.{k}"] = source_of(f"ids.{k}")
        elif k == "doi" and v != entry.ids.doi and v not in entry.ids.alt_dois:
            entry.ids.alt_dois.append(v)
    for d in r.ids.alt_dois:
        if d != entry.ids.doi and d not in entry.ids.alt_dois:
            entry.ids.alt_dois.append(d)
    entry.ids = normalise_ids(entry.ids)
    if r.state == "resolved" or (entry.resolve_state != "resolved" and
                                 (r.state != "local" or entry.resolve_state == "local")):
        entry.resolve_state = r.state
    return entry
