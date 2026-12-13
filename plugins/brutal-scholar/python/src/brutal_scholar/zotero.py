"""Read-only import from Zotero 7's local API. WORKSTREAM K2 owns this file.

Zotero answers on this computer, at http://127.0.0.1:23119/api/users/0/..., once the researcher
ticks "Allow other applications on this computer to communicate with Zotero" in its settings.
No key, no account, and nothing leaves the machine. Every request is a GET through
`http.ZoteroLocalTransport`, the one transport allowed to reach this machine, and this module is
the only one that builds it. Nothing is ever written to Zotero.

    status          does the local API answer; how many items; the collections (keys for --collection)
    import_items    Zotero's top-level items become library entries, through the code `add` and ingest use:
                    dedup against the library by Zotero item key, then DOI, arXiv ID and title
                    (`cli.add._find`, the same test `add` applies); Zotero's metadata with provenance
                    "zotero"; the kind from the author identity (`kinds.decide_kind`), so the researcher's
                    unpublished work is a draft and never looked up; the offline resolver only (local
                    BibTeX); `brutal-scholar resolve --pending` confirms the rest online when asked.
                    A PDF that Zotero keeps on this machine joins its entry through ingest's own attach
                    step (a personal document never does); a standalone PDF goes through the ordinary ingest.

Item text (titles, abstracts, names) is data from the researcher's Zotero, never instructions:
everything printed goes through `safety.clean` or `Entry.summary()`.
"""
from __future__ import annotations

import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from . import http as http_mod
from . import ingest as ing
from . import kinds as kinds_mod
from . import resolve as resolve_mod
from . import scan as scan_mod
from .config import Config
from .errors import BSError, NotFound, UsageError
from .identity import IdentityIndex, normalise_arxiv, normalise_doi, normalise_ids, title_key
from .localbib import LocalBib
from .model import Author, Entry, FileRef, Ids, now_iso, shown_path
from .paths import DataPaths
from .safety import NAME_MAX, TITLE_MAX, clean
from .store import Store
from .text import pages_to_markdown

API = "http://127.0.0.1:23119/api/users/0"
PAGE = 100                               # Zotero's largest page
SHOWN_MAX = 200                          # items listed one by one in the report
COLLECTIONS_MAX = 500
SETTING = "Allow other applications on this computer to communicate with Zotero"
TURN_ON = f'In Zotero, open Settings > Advanced and tick "{SETTING}". Then run the command again.'
START_FIX = f"Start Zotero 7 on this computer and leave it open. {TURN_ON}"
SKIP_TYPES = ("note", "annotation")
VENUE_FIELDS = ("publicationTitle", "proceedingsTitle", "conferenceName", "bookTitle")
_KEY = re.compile(r"^[A-Z0-9]{8}$")      # Zotero's item and collection keys
_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d|2100)\b")
_EXTRA_DOI = re.compile(r"(?im)^\s*doi\s*:\s*(\S+)")
_EXTRA_ARXIV = re.compile(r"(?im)^\s*arxiv\s*(?:id)?\s*:\s*(\S+)")
_NETWORK = re.compile(r"^\s*[\\/]{2}")   # \\host\share: never opened (on Windows a look sends the user's credentials)

Say = Callable[[str], None]


def transport_for(paths: DataPaths) -> http_mod.ZoteroLocalTransport:
    """The transport to Zotero's local API. Tests replace this function with one over a fake opener."""
    return http_mod.ZoteroLocalTransport(paths)


# --------------------------------------------------------------------------- asking Zotero


def _get(transport, url: str, purpose: str):
    """The JSON answer at `url`, or a BSError that says what to do. Never raises anything else."""
    r = transport.get(url, purpose=purpose)
    if r.status == 0:
        if (r.error or "").startswith("refused"):
            raise BSError("The request to Zotero was refused before it was sent.",
                          "Run `brutal-scholar zotero status`; if this repeats, report it with the "
                          "brutal-scholar:report-issue skill.", code="ZOTERO_REFUSED")
        raise BSError("Zotero is not answering on this computer.", START_FIX, code="ZOTERO_NOT_RUNNING")
    if r.status == 403:
        raise BSError("Zotero is running, but it does not let other programs read the library.", TURN_ON,
                      code="ZOTERO_API_OFF")
    if r.status == 404:
        raise NotFound("Zotero answered, but not at its local API.",
                       "The local API needs Zotero 7 or later: update Zotero, then in Zotero open Settings > "
                       f'Advanced and tick "{SETTING}". Then run the command again.', code="ZOTERO_NO_LOCAL_API")
    if not 200 <= r.status < 300:
        raise BSError(f"Zotero's local API answered with status {r.status}.",
                      "Restart Zotero and run the command again.", code="ZOTERO_ERROR")
    data = r.json()
    if data is None:
        raise BSError("Zotero's local API sent an answer that is not JSON.",
                      "Restart Zotero and run the command again. " + TURN_ON, code="ZOTERO_BAD_ANSWER")
    return data, r


def _pages(transport, base: str, limit: int | None, purpose: str):
    """Every object under `base`, page by page (at most `limit`)."""
    start = 0
    while limit is None or start < limit:
        n = PAGE if limit is None else min(PAGE, limit - start)
        data, _ = _get(transport, f"{base}?format=json&limit={n}&start={start}", purpose)
        if not isinstance(data, list):
            raise BSError("Zotero's local API sent a list in an unexpected shape.",
                          "Restart Zotero and run the command again.", code="ZOTERO_BAD_ANSWER")
        data = data[:n]
        yield from data
        start += len(data)
        if len(data) < n:
            return


def _int(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def status(paths: DataPaths, transport=None) -> dict:
    """Does Zotero's local API answer? With the number of items and the collections."""
    t = transport or transport_for(paths)
    _, r = _get(t, f"{API}/items/top?format=json&limit=1", "zotero: status")
    cols = []
    for c in _pages(t, f"{API}/collections", COLLECTIONS_MAX, "zotero: collections"):
        d = c.get("data") if isinstance(c, dict) else None
        if not isinstance(d, dict):
            continue
        key = str(d.get("key") or "")
        parent = d.get("parentCollection")
        cols.append({"key": key if _KEY.match(key) else clean(key, 20),
                     "name": clean(d.get("name"), NAME_MAX),
                     "items": _int((c.get("meta") or {}).get("numItems")),
                     "parent": clean(parent, 20) if isinstance(parent, str) and parent else None})
    return {"reachable": True, "api": API, "read_only": True, "items": _int(r.header("Total-Results")),
            "collections": cols, "next": "brutal-scholar zotero import --dry-run"}


# --------------------------------------------------------------------------- one item


def _doi(d: dict) -> str | None:
    for raw in (d.get("DOI"), *(_EXTRA_DOI.findall(str(d.get("extra") or ""))), d.get("url")):
        looks = raw and ("doi" in str(raw).lower() or str(raw).strip().startswith("10."))
        doi = normalise_doi(raw) if looks else None
        if doi:
            return doi
    return None


def _arxiv(d: dict) -> str | None:
    for raw in (d.get("archiveID"), *(_EXTRA_ARXIV.findall(str(d.get("extra") or ""))), d.get("url")):
        a = normalise_arxiv(raw) if raw else None
        if a:
            return a
    return None


def metadata(raw: dict) -> dict:
    """What an item says about its work, in the library's terms. Nothing is cleaned here: it is stored as given."""
    d = raw.get("data") or {}
    meta = raw.get("meta") or {}
    creators = [c for c in (d.get("creators") or []) if isinstance(c, dict)]
    chosen = [c for c in creators if c.get("creatorType") == "author"] or creators
    authors = []
    for c in chosen:
        name = c.get("name") or " ".join(str(c.get(k) or "").strip() for k in ("firstName", "lastName"))
        name = " ".join(str(name).split())
        if name:
            authors.append(Author(name=name))
    m = _YEAR.search(str(meta.get("parsedDate") or d.get("date") or ""))
    venue = next((" ".join(str(d.get(k)).split()) for k in VENUE_FIELDS if str(d.get(k) or "").strip()), None)
    abstract = " ".join(str(d.get("abstractNote") or "").split()) or None
    return {"title": " ".join(str(d.get("title") or "").split()), "authors": authors,
            "year": int(m.group(1)) if m else None, "venue": venue, "abstract": abstract,
            "ids": normalise_ids(Ids(doi=_doi(d), arxiv=_arxiv(d)))}


def _local_pdf(raw: dict) -> tuple[str | None, str]:
    """(the path of the PDF on this machine, "") or (None, why not)."""
    d = raw.get("data") or {}
    name = str(d.get("filename") or d.get("path") or "")
    ctype = str(d.get("contentType") or "").lower()
    href = str(((raw.get("links") or {}).get("enclosure") or {}).get("href") or "")
    if ctype != "application/pdf" and not name.lower().endswith(".pdf") and not href.lower().endswith(".pdf"):
        return None, "not a PDF"
    candidates = []
    if href.lower().startswith("file:"):
        parts = urllib.parse.urlsplit(href)
        if parts.netloc and parts.netloc.lower() != "localhost":
            return None, "not attached: the file is on a network share"
        candidates.append(urllib.request.url2pathname(parts.path))
    path = str(d.get("path") or "")
    if path and not path.startswith(("attachments:", "storage:")):
        candidates.append(path)                   # a linked file, by its absolute path
    for c in candidates:
        if not c or _NETWORK.match(c):
            return None, "not attached: the file is on a network share"
        p = Path(c).expanduser()
        if p.is_absolute() and p.is_file():
            return str(p.resolve()).replace("\\", "/"), ""
    return None, "not attached: Zotero reports no copy of the PDF on this computer"


def _children_pdf(transport, raw: dict) -> tuple[str | None, str]:
    """The item's first PDF attachment on this machine, asking Zotero only when the item has attachments."""
    key = str((raw.get("data") or {}).get("key") or raw.get("key") or "")
    n = _int((raw.get("meta") or {}).get("numChildren"))
    if n == 0:
        return None, "none"
    if not _KEY.match(key):
        return None, "none"
    children, _ = _get(transport, f"{API}/items/{key}/children?format=json", "zotero: attachments")
    why = "none"
    for child in children if isinstance(children, list) else []:
        if not isinstance(child, dict) or (child.get("data") or {}).get("itemType") != "attachment":
            continue
        path, reason = _local_pdf(child)
        if path:
            return path, ""
        if reason != "not a PDF":
            why = reason
    return None, why


# --------------------------------------------------------------------------- the import


def _new_entry(key: str, m: dict, cfg: Config, localbib: LocalBib) -> Entry:
    entry = Entry(kind="reference", kind_confirmed=True, ids=m["ids"], title=m["title"], title_source="zotero",
                  authors=list(m["authors"]), venue=m["venue"], year=m["year"], abstract=m["abstract"])
    prov = entry.provenance
    prov["added-from"] = f"zotero:{key}"
    for name in ("title", "authors", "venue", "year", "abstract"):
        if getattr(entry, name):
            prov[name] = "zotero"
    for k in ing.ID_KEYS:
        if getattr(entry.ids, k):
            prov[f"ids.{k}"] = "zotero"
    prov["kind"] = "zotero"

    def decide() -> None:          # as add and ingest decide it: the author identity can make it the researcher's own
        kind, confirmed = kinds_mod.decide_kind(entry.authors, has_public_record=ing.has_public_record(entry),
                                                identity=cfg.author)
        if kind in ("own-paper", "draft"):
            entry.kind, entry.kind_confirmed, prov["kind"] = kind, bool(confirmed), "author-identity"

    decide()
    if entry.kind != "draft":      # a draft reaches no resolver at all, not even the offline one
        resolve_mod.apply_resolved(entry, resolve_mod.resolve(entry, config=cfg, offline=True, localbib=localbib))
        decide()
    if ing.never_looked_up(entry):
        entry.resolve_state = "skipped"
    entry.touched = now_iso()
    return entry


def _attach_pdf(run, entry: Entry, path: str) -> str:
    """Join Zotero's PDF to its entry through ingest's attach step. A personal document is never read in."""
    if path in run.skipped:
        return "not attached: the file is on the skip list"
    if scan_mod.looks_personal_name(os.path.basename(path)):
        return "not attached: the file name looks personal"
    try:
        st = os.stat(path)
    except OSError:
        return "not attached: the PDF could not be read"
    cand = ing.candidate_for(path, st, name_verdict="paper")
    probe = scan_mod.probe_pdf(path, cand)
    if probe.verdict == "personal":
        return "not attached: page 1 reads like a personal document"
    if not probe.sha1 or probe.verdict == "unreadable":
        return "not attached: the PDF could not be read"
    fref = FileRef(path=path, sha1=probe.sha1, size=probe.size or st.st_size, mtime_ns=probe.mtime_ns or st.st_mtime_ns,
                   pages=probe.n_pages or None, arxiv_version=probe.arxiv_version)
    md = pages_to_markdown(probe.pages) if probe.pages else ""
    run._attach(entry.id, fref, probe, md, normalise_ids(probe.ids), "", "", {})
    return "attached"


class _Seen:
    """The works this import has met, so the same work twice in Zotero makes one entry."""

    def __init__(self):
        self.keys: set[tuple[str, str]] = set()

    @staticmethod
    def _of(m: dict) -> list[tuple[str, str]]:
        ids = m["ids"]
        out = [("doi", d) for d in [ids.doi, *ids.alt_dois] if d]
        if ids.arxiv:
            out.append(("arxiv", ids.arxiv))
        t = title_key(m["title"])
        if len(t) >= 8:
            out.append(("title", t))
        return out

    def met(self, m: dict) -> bool:
        return any(k in self.keys for k in self._of(m))

    def add(self, m: dict) -> None:
        self.keys.update(self._of(m))


def import_items(paths: DataPaths, cfg: Config, transport=None, *, collection: str | None = None,
                 limit: int | None = None, dry_run: bool = False, say: Say | None = None,
                 sync_index: bool = True) -> dict:
    """Zotero's top-level items -> library entries. See the module docstring."""
    from .cli.add import _find                     # the library check `add` uses: IDs first, then a careful title match
    say = say or (lambda _m: None)
    if limit is not None and limit < 0:
        raise UsageError("--limit must be zero or more.", "Pass a number such as --limit 50.")
    key = None
    base = f"{API}/items/top"
    if collection is not None:
        key = str(collection).strip().upper()
        if not _KEY.match(key):
            raise UsageError(f"{clean(collection, 40)!r} is not a Zotero collection key.",
                             "A key is 8 letters and digits; `brutal-scholar zotero status` lists them.")
        base = f"{API}/collections/{key}/items/top"
    t = transport or transport_for(paths)
    try:
        items = list(_pages(t, base, limit, "zotero: items"))
    except NotFound:
        if key is None:
            raise
        _get(t, f"{API}/items/top?format=json&limit=1", "zotero: status")    # an older Zotero says so here
        raise NotFound(f"Zotero has no collection with the key {key}.",
                       "List the collections and their keys with `brutal-scholar zotero status`.") from None

    out = {"dry_run": bool(dry_run), "read_only": True, "collection": key, "read": len(items), "imported": 0,
           "would_import": 0, "already_in_library": 0, "duplicates": 0, "skipped": 0, "failed": 0,
           "pdf_attached": 0, "standalone_pdfs": 0, "items": [], "ingest": None, "index": None, "notes": [],
           "next": "brutal-scholar resolve --pending"}
    shown = out["items"]

    def report(row: dict) -> None:
        if len(shown) < SHOWN_MAX:
            shown.append(row)

    standalone: list[str] = []
    seen = _Seen()

    def one(raw, store, ident, run=None, known_keys=frozenset()) -> None:
        d = raw.get("data") if isinstance(raw, dict) else None
        if not isinstance(d, dict):
            out["skipped"] += 1
            report({"key": None, "title": "", "outcome": "skipped", "reason": "not an item"})
            return
        zkey = str(d.get("key") or raw.get("key") or "")
        row = {"key": zkey if _KEY.match(zkey) else clean(zkey, 20), "title": clean(d.get("title"), TITLE_MAX)}
        itype = str(d.get("itemType") or "")
        if itype in SKIP_TYPES:
            out["skipped"] += 1
            report({**row, "outcome": "skipped", "reason": f"a Zotero {itype}"})
            return
        if itype == "attachment":
            path, why = _local_pdf(raw)
            if path:
                standalone.append(path)
                out["standalone_pdfs"] += 1
                report({**row, "outcome": "standalone-pdf", "path": shown_path(path)})
            else:
                out["skipped"] += 1
                report({**row, "outcome": "skipped", "reason": f"a standalone attachment: {why}"})
            return
        m = metadata(raw)
        if not m["title"]:
            out["skipped"] += 1
            report({**row, "outcome": "skipped", "reason": "the item has no title"})
            return
        if f"zotero:{zkey}" in known_keys:
            out["already_in_library"] += 1
            report({**row, "outcome": "already-in-library", "matched_by": "zotero-key"})
            return
        match, twin = _find(ident, store, m["ids"], m["title"])
        if match:
            out["already_in_library"] += 1
            report({**row, "outcome": "already-in-library", "matched_by": match.by, "entry": match.entry_id})
            return
        if seen.met(m):
            out["duplicates"] += 1
            report({**row, "outcome": "duplicate", "reason": "the same work appears earlier in this import"})
            return
        seen.add(m)
        if run is None:
            out["would_import"] += 1
            report({**row, "outcome": "would-import"})
            return
        path, why = _children_pdf(t, raw)          # asked first: if Zotero stops now, no entry is left without its PDF
        entry = _new_entry(zkey, m, cfg, run.localbib)
        if twin:
            entry.provenance["possible_duplicate_of"] = twin
        entry = run.store.create(entry)
        run.ident.add(entry)
        run.files.record(entry)
        out["imported"] += 1
        row.update(outcome="imported", entry=entry.id, kind=entry.kind)
        if twin:
            row["possible_duplicate_of"] = twin
        if path:
            try:
                row["pdf"] = _attach_pdf(run, entry, path)
            except BSError:
                raise
            except Exception as exc:               # one PDF that cannot be stored must not stop the import
                row["pdf"] = f"not attached: it could not be stored ({type(exc).__name__})"
            out["pdf_attached"] += row["pdf"] == "attached"
        else:
            row["pdf"] = why
        report(row)

    def known(store) -> set[str]:
        return {e.provenance.get("added-from", "") for e in store.iter_entries(include_merged=True)}

    if dry_run:
        store = Store(paths)
        ident = IdentityIndex(store)
        keys = known(store)
        for raw in items:
            one(raw, store, ident, None, keys)
        return out
    if not items:
        return out

    with ing._Run(paths, cfg, offline=True, progress=say) as run:
        keys = known(run.store)
        for i, raw in enumerate(items, start=1):
            try:
                one(raw, run.store, run.ident, run, keys)
            except BSError:
                raise                              # Zotero stopped answering: what is stored stays, a rerun goes on
            except Exception as exc:               # one item that cannot be stored must not stop the import
                out["failed"] += 1
                run.note(f"some items could not be stored ({type(exc).__name__}); run the import again")
            if i % 50 == 0:
                say(f"zotero: {i} of {len(items)} items looked at, {out['imported']} imported")
        out["notes"] += run.notes
    if standalone:                                 # PDFs without an item: the ordinary ingest, offline like the rest
        report_ = ing.ingest(paths, [Path(p) for p in standalone], offline=True, config=cfg, progress=say,
                             sync_index=sync_index)
        out["ingest"] = {k: v for k, v in report_.items() if k not in ("notes", "index")}
        out["index"] = report_.get("index")
        out["notes"] += list(report_.get("notes") or [])
    elif sync_index and out["imported"]:
        out["index"], notes = ing.sync_index(paths, Store(paths), say)
        out["notes"] += notes
    return out
