"""add <DOI | arXiv ID or URL | ACL Anthology ID or URL | title> [--as reference|lead] [--project NAME].

WORKSTREAM G owns this file. One paper, named in one sentence, becomes one entry. What the
researcher typed is never lost: a title no source could confirm yet is still added, with
`resolve_state: deferred`, and looked up later (`brutal-scholar resolve --pending`).

A paper added by its ID while offline has no title yet. It gets a visible stand-in,
"(unresolved) arXiv:2401.01234", with `title_source: placeholder`; the resolver replaces
it with the real title and never sends it to a source.
"""
import re
import unicodedata

_NEW = r"\d{4}\.\d{4,5}"
_OLD = r"[a-z][a-z\-]+(?:\.[a-z]{2})?/\d{7}"
_ARXIV_URL = re.compile(rf"^(?:https?://)?(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html|format)/({_NEW}|{_OLD})"
                        r"(?:v\d+)?(?:\.pdf)?/?(?:[?#].*)?$", re.I)
_ARXIV_ID = re.compile(rf"^(?:arxiv:\s*)?({_NEW}|{_OLD})(?:v\d+)?$", re.I)
_ACL_URL = re.compile(r"^(?:https?://)?(?:www\.)?aclanthology\.org/([a-z0-9][a-z0-9.\-]*?)(?:\.pdf)?/?$", re.I)
_ACL_ID = re.compile(r"^(\d{4}\.[a-z0-9\-]+\.\d+|[a-z]\d{2}-\d{4})$", re.I)
_OPENALEX = re.compile(r"^(?:https?://(?:api\.)?openalex\.org/(?:works/)?)?(w\d{5,})$", re.I)
_DOI = re.compile(r"(10\.\d{4,9}/[^\s\"<>]+)", re.I)

FUZZY_SAME_MIN = 0.95          # the same bar ingest uses: a weaker title match is named, never merged
_ID_LABEL = {"arxiv": "arXiv", "doi": "doi", "acl": "ACL", "openalex": "OpenAlex", "dblp": "dblp"}


def detect(text: str):
    """What was given: ("arxiv" | "acl" | "openalex" | "doi" | "title", Ids or None, title)."""
    from ..model import Ids
    t = text.strip().strip("<>\"'").strip()
    m = _ARXIV_URL.match(t) or _ARXIV_ID.match(t)
    if m:
        return "arxiv", Ids(arxiv=m.group(1)), ""
    m = _ACL_URL.match(t) or _ACL_ID.match(t)
    if m:
        return "acl", Ids(acl=m.group(1).lower()), ""
    m = _OPENALEX.match(t)
    if m:
        return "openalex", Ids(openalex=m.group(1).upper()), ""
    if t.lower().startswith("doi:") or not re.search(r"\s", t):     # a DOI, with or without a URL around it
        m = _DOI.search(t)
        if m:
            return "doi", Ids(doi=m.group(1)), ""
    return "title", None, " ".join(t.split())


def placeholder_title(ids) -> str:
    """The stand-in title of a paper known only by an ID: "(unresolved) arXiv:2401.01234"."""
    for key in ("arxiv", "doi", "acl", "openalex", "dblp"):
        value = getattr(ids, key)
        if value:
            return f"(unresolved) {_ID_LABEL[key]}:{value}"
    return ""


def _title_key(title: str) -> str:
    s = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode("ascii").lower()
    return " ".join(re.findall(r"[a-z0-9]+", s))


def _conflict(have, new) -> bool:
    if have.doi and new.doi and new.doi not in [have.doi, *have.alt_dois]:
        return True
    return any(getattr(have, k) and getattr(new, k) and getattr(have, k) != getattr(new, k)
               for k in ("arxiv", "acl", "openalex"))


def _find(ident, store, ids, title):
    """(the entry the library already has for this ID or title, an entry it may duplicate)."""
    from ..model import Match
    if not ids.is_empty():
        m = ident.find(ids)
        if m:
            return m, None
    if not title:
        return None, None
    m = ident.find(None, title=title)             # identity.py's careful title match
    if m is None:
        want = _title_key(title)                  # a short title is never matched by likeness, only when it is the same
        if len(want) >= 8:
            m = next((Match(e.id, "title") for e in store.iter_entries() if _title_key(e.title) == want), None)
    if m is None:
        return None, None
    if _conflict(store.get(m.entry_id).ids, ids):
        return None, None                         # the same title, but the IDs say it is another work
    if m.by == "fuzzy" and m.score < FUZZY_SAME_MIN:
        return None, m.entry_id                   # alike, not alike enough to call it the same paper
    return m, None


def register(sub, common):
    p = sub.add_parser("add", parents=[common], help="add one paper by DOI, arXiv ID or title",
                       description="Add one paper to the library by DOI, arXiv ID or link, ACL Anthology ID or link, "
                                   "or title. A paper already in the library is returned, not duplicated.")
    p.add_argument("what", nargs="+", help="a DOI, an arXiv ID or link, or a title")
    p.add_argument("--as", dest="as_kind", choices=("reference", "lead"), default="reference",
                   help="reference (default): a paper the researcher saved; lead: one the system found for them")
    p.add_argument("--project", help="link the entry to this project")
    p.add_argument("--offline", action="store_true", help="never contact a source")
    p.add_argument("--no-index", action="store_true", help="skip the index sync")


def run(args, ctx):
    from .. import http as http_mod
    from .. import kinds as kinds_mod
    from .. import resolve as resolve_mod
    from ..config import load_config
    from ..errors import UsageError
    from ..identity import IdentityIndex, normalise_ids
    from ..ingest import ID_KEYS, has_public_record, online_sources, sync_index
    from ..localbib import LocalBib
    from ..model import Entry, Ids, now_iso
    from ..safety import clean
    from ..store import Store

    given = " ".join(args.what).strip()
    what, ids, title = detect(given)
    if what == "title" and not title:
        raise UsageError("Nothing to add.", "Give a DOI, an arXiv ID or link, or a title.")
    paths = ctx.paths().ensure()
    cfg = load_config(paths)
    store = Store(paths)
    ident = IdentityIndex(store)
    ids = normalise_ids(ids) if ids is not None else Ids()
    if what != "title" and ids.is_empty():
        raise UsageError(f"{clean(given, 120)!r} does not hold a usable ID.", "Check the DOI or arXiv ID, or give the title.")
    if ids.arxiv and not ids.doi and what == "doi":
        what = "arxiv"                      # an arXiv DOI names the preprint: it is filed under its arXiv ID

    def sync(out: dict) -> dict:
        if not args.no_index:
            out["index"], warnings = sync_index(paths, store, ctx.progress)
            for w in warnings:
                ctx.warn(w)
        return out

    def existing(match) -> dict:
        entry = store.get(match.entry_id)
        changed = promoted = False
        for k in ID_KEYS:                   # an ID the entry lacked; never an overwrite
            if getattr(ids, k) and not getattr(entry.ids, k):
                setattr(entry.ids, k, getattr(ids, k))
                entry.provenance[f"ids.{k}"] = "user"
                changed = True
        if entry.kind == "lead" and args.as_kind == "reference":
            entry.kind, entry.kind_confirmed, entry.provenance["kind"] = "reference", True, "user"
            changed = promoted = True       # the researcher saved a lead: it is a reference now
        if args.project and args.project not in entry.projects:
            entry.projects.append(args.project)
            entry.provenance["projects"] = "user"
            changed = True
        if changed:
            entry.touched = now_iso()
            entry = store.update(entry)
        out = {"added": False, "already_in_library": True, "matched_by": match.by, "promoted_from_lead": promoted,
               "given": {"as": what, "value": clean(given, 300)}, "entry": entry.view()}
        return sync(out) if changed else out

    match, twin = _find(ident, store, ids, title)
    if match:
        return existing(match)

    entry = Entry(kind=args.as_kind, kind_confirmed=True, ids=ids, title=title, title_source="given" if title else "")
    prov = entry.provenance
    prov["added-from"] = f"{what}: {given}"
    if title:
        # Not provenance "user": the researcher named the paper, they did not correct its title,
        # so the source's exact title replaces the typed one when the paper is resolved.
        prov["title"] = "given"
    else:
        entry.title, entry.title_source = placeholder_title(ids), resolve_mod.PLACEHOLDER
        prov["title"] = resolve_mod.PLACEHOLDER
    for k in ID_KEYS:
        if getattr(ids, k):
            prov[f"ids.{k}"] = "user"
    prov["kind"] = "user"

    offline = args.offline or cfg.offline
    localbib = LocalBib(cfg.bib_files)
    resolve_mod.apply_resolved(entry, resolve_mod.resolve(entry, config=cfg, offline=True, localbib=localbib))
    looked_up = False
    if not offline and http_mod.may_lookup(entry, cfg):
        sources, why = online_sources(paths, cfg)
        if why:
            ctx.warn(why)
        if sources is not None:
            found = resolve_mod.resolve(entry, sources=sources, config=cfg, offline=False, localbib=localbib)
            resolve_mod.apply_resolved(entry, found)
            looked_up = True
    if not looked_up:
        entry.resolve_state = "deferred"    # the lookup is owed: `brutal-scholar resolve --pending` does it later

    # The resolver may have named the work: it can be one the library already has.
    real_title = "" if entry.title_source == resolve_mod.PLACEHOLDER else entry.title
    match, later_twin = _find(ident, store, entry.ids, real_title)
    if match:
        ids = entry.ids
        return existing(match)
    twin = twin or later_twin
    if twin:
        prov["possible_duplicate_of"] = twin
        ctx.warn(f"The library has an entry with a very similar title ({twin}). This one was added on its own; "
                 "compare the two.")

    if args.as_kind == "reference" and entry.authors:
        kind, confirmed = kinds_mod.decide_kind(entry.authors, has_public_record=has_public_record(entry),
                                                identity=cfg.author)
        if kind == "own-paper":             # the researcher added one of their own papers
            entry.kind, entry.kind_confirmed, prov["kind"] = kind, bool(confirmed), "author-identity"
    if args.project:
        entry.projects.append(args.project)
    if entry.kind != "lead":
        entry.touched = now_iso()
    entry = store.create(entry)
    return sync({"added": True, "already_in_library": False, "given": {"as": what, "value": clean(given, 300)},
                 "entry": entry.view()})
