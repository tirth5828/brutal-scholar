"""Ingest: folders in, entries out. WORKSTREAM G owns this file.

    walk (names only) -> rules -> skip list -> journal -> probe (the one open)
        -> verdict -> identity -> offline resolver -> kind -> online resolver (when allowed)
        -> entry + pypdf text -> journal -> index sync

Three promises hold whatever happens:

* The researcher's files are never moved, renamed or modified, and each is opened at most
  once per run, by `scan.probe_pdf`.
* A run can be killed anywhere and run again: the journal (journal.py) says which files are
  settled, the identity index turns a repeated file into the same entry, and the index
  sync at the end is idempotent.
* A personal file leaves one skip-list line (path, reason, time) in the data folder and
  nothing else.

Other workstreams' functions are called through their modules (`scan.probe_pdf`,
`kinds.decide_kind`, `resolve.resolve`), so a test can replace them where they are defined.
"""
from __future__ import annotations

import inspect
import os
import shutil
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from . import http as http_mod
from . import kinds as kinds_mod
from . import resolve as resolve_mod
from . import rules as rules_mod
from . import scan as scan_mod
from .config import Config
from .contracts import TEXT_KEY_LEN
from .errors import NotFound, UsageError
from .identity import IdentityIndex, normalise_ids
from .index import Index
from .journal import Journal, PathList, RunLock, abs_path, norm_path, read_jsonl_tolerant
from .localbib import LocalBib
from .model import KINDS, VERDICTS, Author, Candidate, Entry, FileRef, Ids, Match, Probe, now_iso
from .paths import DataPaths
from .safety import clean
from .store import Store
from .text import front, pages_to_markdown

COUNT_KEYS = ("pdf", "new", "attached", "known", "personal", "not_paper", "unsure", "unreadable",
              "skipped_by_rule", "unchanged", "opened", "did_not_finish", "superseded", "failed")
ID_KEYS = ("doi", "arxiv", "acl", "openalex", "dblp")
ANSWERS = ("paper", "not-paper", "personal")
REMEMBER = ("file", "folder", "pattern")

PARSER_DID_NOT_FINISH = "the parser did not finish on this file"
SKIP_BY_NAME = "file name looks personal"
SKIP_BY_TEXT = "page 1 reads like a personal document"       # fixed wording: no text of the file is copied
SKIP_BY_ANSWER = "marked personal by the researcher"
HUNG_AFTER_SECONDS = 30.0      # a stop this long into one file is a hang, not the researcher ending the run
PROGRESS_EVERY = 25


class _LimitReached(Exception):
    pass


def lock_file(paths: DataPaths) -> Path:
    return paths.state / "ingest.lock"


# -- small pure helpers --------------------------------------------------------------
def has_public_id(entry: Entry) -> bool:
    i = entry.ids
    return bool(i.doi or i.alt_dois or i.arxiv or i.acl or i.openalex or i.dblp)


def has_public_record(entry: Entry) -> bool:
    """A DOI, arXiv, ACL, OpenAlex or dblp ID, or a record a source confirmed."""
    return has_public_id(entry) or entry.resolve_state == "resolved"


def never_looked_up(entry: Entry) -> bool:
    """Unpublished work stays on the machine: a draft, and an own paper that is only a name match with no public ID."""
    return entry.kind == "draft" or (entry.kind == "own-paper" and not entry.kind_confirmed and not has_public_id(entry))


def online_sources(paths: DataPaths, config: Config) -> tuple[object | None, str | None]:
    """(sources, note). `resolve.default_sources` belongs to the resolver workstream; until it
    exists there is no online step. It is given `paths` and `config` when it asks for them by name."""
    fn = getattr(resolve_mod, "default_sources", None)
    if fn is None:
        return None, None
    available = {"paths": paths, "config": config}
    try:
        params = inspect.signature(fn).parameters
        named = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        kwargs = {n: available[n] for n, p in params.items() if n in available and p.kind in named}
        needed = [n for n, p in params.items() if p.default is inspect.Parameter.empty
                  and p.kind in (*named, inspect.Parameter.POSITIONAL_ONLY) and n not in kwargs]
        if needed:
            return None, (f"resolve.default_sources needs {', '.join(needed)}, which ingest cannot give it; "
                          "online lookups were skipped")
        return fn(**kwargs), None
    except Exception as exc:
        return None, f"the online sources could not be set up ({type(exc).__name__}); online lookups were skipped"


def authors_from(probe: Probe) -> list[Author]:
    """Authors from the lines near the title, when the kinds workstream's parser exists."""
    fn = getattr(kinds_mod, "parse_author_lines", None)
    lines = [ln for ln in (probe.author_lines or []) if ln and ln.strip()]
    if fn is None or not lines:
        return []
    try:
        got = fn(lines)
    except Exception:
        return []
    out: list[Author] = []
    for a in got or []:
        if isinstance(a, Author):
            out.append(a)
        elif isinstance(a, str) and a.strip():
            out.append(Author(name=a.strip()))
        elif isinstance(a, dict) and a.get("name"):
            out.append(Author(name=str(a["name"]), orcid=a.get("orcid"), openalex=a.get("openalex")))
    return out


def _ids_conflict(have: Ids, new: Ids) -> bool:
    """Both name the work, and they name different works."""
    if have.doi and new.doi and new.doi not in [have.doi, *have.alt_dois]:
        return True
    return any(getattr(have, k) and getattr(new, k) and getattr(have, k) != getattr(new, k)
               for k in ("arxiv", "acl", "openalex"))


def _learned(found) -> bool:
    """Did a resolver add anything the kind decision could depend on?"""
    return found is not None and bool(found.state == "resolved" or found.authors or found.sources
                                      or not found.ids.is_empty())


def _id_sources(cand: Candidate, ids: Ids) -> dict[str, str]:
    """Where the arXiv and ACL IDs were read: the file's name, or the text of page 1."""
    out: dict[str, str] = {}
    if ids.arxiv:
        from_name = normalise_ids(Ids(arxiv=cand.arxiv_from_name)).arxiv
        out["arxiv"] = "file-name" if from_name == ids.arxiv else "pdf-page-1"
    if ids.acl:
        out["acl"] = "file-name" if (cand.acl_from_name or "").strip().lower() == ids.acl else "pdf-page-1"
    return out


def _guess(probe: Probe) -> str:
    """Ingest's best guess for a file the scanner was unsure about."""
    if probe.verdict == "personal":
        return "personal"
    if not probe.ids.is_empty():
        return "paper"
    why = " ".join(probe.reasons).lower()
    if "no references" in why:
        return "not-paper"          # reads like a paper's front, but cites nothing: slides, a proposal, a poster
    if "no abstract" in why:
        return "paper"              # has a reference list: a chapter, a report, an older paper
    return "unsure"


def _unlink(path: Path) -> bool:
    for attempt in range(4):
        try:
            os.unlink(path)
            return True
        except FileNotFoundError:
            return False
        except PermissionError:         # held for a moment by a scanner or an editor
            time.sleep(0.05 * (2 ** attempt))
    return False


class _FileMap:
    """Every holder of every file, by path and by hash, with whether its copy is still there.

    The identity index answers "which entry is this work"; ingest also has to know every
    entry that holds a path, to mark an old version missing and to trust the journal.
    """

    def __init__(self, store: Store):
        self.refs: dict[str, list[FileRef]] = {}
        self.by_path: dict[str, set[str]] = {}
        self.by_sha1: dict[str, set[str]] = {}
        for entry in store.iter_entries():
            self.record(entry)

    def record(self, entry: Entry) -> None:
        if entry.merged_into:
            return
        self.refs[entry.id] = list(entry.files)
        for f in entry.files:
            self.by_path.setdefault(norm_path(f.path), set()).add(entry.id)
            self.by_sha1.setdefault(f.sha1, set()).add(entry.id)

    def drop(self, entry_id: str) -> None:
        self.refs.pop(entry_id, None)

    def at(self, path: str) -> list[tuple[str, FileRef]]:
        p = norm_path(path)
        return [(eid, f) for eid in sorted(self.by_path.get(p, ())) for f in self.refs.get(eid, ())
                if norm_path(f.path) == p]

    def holds(self, path: str, size: int, mtime_ns: int) -> bool:
        return any(not f.missing and f.size == size and f.mtime_ns == mtime_ns for _, f in self.at(path))

    def current_holder(self, path: str) -> str | None:
        return next((eid for eid, f in self.at(path) if not f.missing), None)

    def with_sha1(self, sha1: str) -> list[str]:
        return sorted(eid for eid in self.by_sha1.get(sha1, ()) if eid in self.refs)


class _Run:
    """One locked pass over the data folder's ingest state. Every command here goes through it."""

    def __init__(self, paths: DataPaths, config: Config | None, *, offline: bool = True,
                 progress: Callable[[str], None] | None = None, limit: int | None = None):
        self.paths = paths
        self.config = config or Config()
        self.offline = bool(offline or self.config.offline)
        self.say = progress or (lambda _msg: None)
        self.limit = limit
        self.counts = {k: 0 for k in COUNT_KEYS}
        self.notes: list[str] = []
        self.lock = RunLock(lock_file(paths))
        self._seen: set[str] = set()
        self._sources: object | None = None
        self._sources_asked = False
        self._listings: dict[str, set[str]] = {}
        self._ident: IdentityIndex | None = None
        self._files: _FileMap | None = None

    def __enter__(self) -> "_Run":
        self.paths.ensure()
        self.lock.acquire()
        try:
            self.rules = rules_mod.load_rules(self.paths)
            self.journal = Journal(self.paths.scan_journal)
            self.quarantine = PathList(self.paths.quarantine)
            self.skipped = PathList(self.paths.skip_list)
            self.store = Store(self.paths)
            self.localbib = LocalBib(self.config.bib_files)
        except BaseException:
            self.lock.release()
            raise
        return self

    def __exit__(self, *exc) -> None:
        self.lock.release()

    @property
    def ident(self) -> IdentityIndex:
        if self._ident is None:
            self._ident = IdentityIndex(self.store)
        return self._ident

    @property
    def files(self) -> _FileMap:
        if self._files is None:
            self._files = _FileMap(self.store)
        return self._files

    def _reload_library(self) -> None:
        self.store = Store(self.paths)
        self._ident = self._files = None

    def note(self, message: str) -> None:
        if message not in self.notes:
            self.notes.append(message)

    def report(self) -> dict:
        out = dict(self.counts)
        out["quarantine"] = len(self.quarantine)
        out["skip_list"] = len(self.skipped)
        if self.notes:
            out["notes"] = list(self.notes)
        return out

    # -- one file ------------------------------------------------------------------
    def handle(self, cand: Candidate, *, answer: str | None = None) -> dict:
        """Take one file from candidate to settled. `answer="paper"` is the researcher saying so."""
        c, path = self.counts, cand.path
        key = norm_path(path)
        if key in self._seen:
            return {"path": path, "verdict": None, "outcome": "seen", "entry": None}
        self._seen.add(key)
        c["pdf"] += 1
        forced = answer == "paper"
        if not forced:
            if rules_mod.skips(self.rules, path):
                c["skipped_by_rule"] += 1
                return {"path": path, "verdict": None, "outcome": "skipped-by-rule", "entry": None}
            if path in self.skipped:                       # never opened again until it is forgotten
                c["personal"] += 1
                return {"path": path, "verdict": "personal", "outcome": "personal", "entry": None}
            if cand.name_verdict == "personal" and not self._look_anyway(path):
                self.skipped.add({"path": path, "reason": SKIP_BY_NAME, "at": now_iso()})
                c["personal"] += 1
                return {"path": path, "verdict": "personal", "outcome": "personal", "entry": None}
            settled = self._settled(cand)
            if settled is not None:
                c["unchanged"] += 1
                return settled
        if self.limit is not None and c["opened"] >= self.limit:
            c["pdf"] -= 1
            self._seen.discard(key)
            raise _LimitReached()

        probe, failed = self._open(cand)
        size, mtime = (probe.size, probe.mtime_ns) if probe.sha1 else (cand.size, cand.mtime_ns)
        verdict = self._judge(probe, path, forced)
        if probe.sha1:
            self._supersede(path, probe.sha1)              # an older version at this path is gone now
        entry, outcome = None, verdict
        if verdict == "paper":
            try:
                entry, outcome = self._paper(probe, cand)
            except Exception as exc:                       # one paper that cannot be stored must not stop the run
                c["failed"] += 1
                self.note(f"some papers could not be stored ({type(exc).__name__}); they are tried again next run")
                self.say(f"could not store {path}: {type(exc).__name__}")
                return {"path": path, "verdict": "paper", "outcome": "failed", "entry": None,
                        "reasons": [f"it could not be stored: {type(exc).__name__}"]}
            c[outcome] += 1
            self.quarantine.remove(path)
        elif verdict == "personal":
            self.skipped.add({"path": path, "reason": SKIP_BY_TEXT, "at": now_iso()})
            self.quarantine.remove(path)
            c["personal"] += 1
        elif verdict == "unsure":
            personal = probe.verdict == "personal"
            self.quarantine.add({"path": path, "sha1": probe.sha1 or None, "size": size, "mtime_ns": mtime,
                                 "pages": probe.n_pages or None, "guess": _guess(probe),
                                 "reasons": [SKIP_BY_TEXT] if personal else [clean(r, 200) for r in probe.reasons][:6],
                                 "at": now_iso()}, replace=True)
            c["unsure"] += 1
        elif verdict == "not-paper":
            self.quarantine.remove(path)
            c["not_paper"] += 1
        else:
            c["unreadable"] += 1
        if verdict == "unreadable" and not probe.sha1 and not failed:
            self.journal.forget(path)                      # locked or unreachable right now: tried again next run
        else:
            self.journal.done(path, size, mtime, verdict, entry=entry.id if entry else None,
                              sha1=None if verdict == "personal" else probe.sha1)
        if c["opened"] % PROGRESS_EVERY == 0:
            self.say(f"{c['pdf']} PDFs seen, {c['opened']} read: {c['new']} new, {c['attached']} attached, "
                     f"{c['unsure']} unsure, {c['personal']} personal")
        return {"path": path, "verdict": verdict, "outcome": outcome, "entry": entry.id if entry else None,
                "reasons": [clean(r, 200) for r in probe.reasons][:6]}

    def _look_anyway(self, path: str) -> bool:
        return rules_mod.wants_reconsider(self.rules, path) or rules_mod.says_paper(self.rules, path) == "file"

    def _settled(self, cand: Candidate) -> dict | None:
        """The outcome of a file that need not be opened, or None when it must be."""
        c, path = self.counts, cand.path
        rec = self.journal.get(path)
        out = {"path": path, "entry": None}
        if rec is None:
            if not self.files.holds(path, cand.size, cand.mtime_ns):
                return None
            eid = self.files.current_holder(path)          # the journal was lost; the library remembers the file
            self.journal.done(path, cand.size, cand.mtime_ns, "paper", entry=eid)
            c["known"] += 1
            return {**out, "verdict": "paper", "outcome": "known", "entry": eid}
        if not Journal.same_file(rec, cand.size, cand.mtime_ns):
            return None                                    # a changed file is read again
        if Journal.unfinished(rec):
            return self._did_not_finish(cand)
        if rec.get("ev") != "done":
            return None                                    # stopped by hand, or killed after the parser came back
        verdict, sha1 = rec.get("verdict"), rec.get("sha1")
        says_paper = rules_mod.says_paper(self.rules, path, sha1)
        if verdict == "paper":
            if not self.files.holds(path, cand.size, cand.mtime_ns):
                return None                                # the entry was removed or edited by hand
            c["known"] += 1
            return {**out, "verdict": "paper", "outcome": "known", "entry": self.files.current_holder(path)}
        if verdict == "crashed":
            self.quarantine.add(self._crash_item(cand))    # only if a hand edit dropped the line
            c["unsure"] += 1
            return {**out, "verdict": "unsure", "outcome": "unsure"}
        if verdict == "unsure":
            if says_paper or rules_mod.says_not_paper(self.rules, path, sha1) or path not in self.quarantine:
                return None
            c["unsure"] += 1
            return {**out, "verdict": "unsure", "outcome": "unsure"}
        if verdict == "not-paper":
            if says_paper == "file":
                return None                                # the researcher has since named this file a paper
            c["not_paper"] += 1
            return {**out, "verdict": "not-paper", "outcome": "not-paper"}
        if verdict == "unreadable":
            c["unreadable"] += 1
            return {**out, "verdict": "unreadable", "outcome": "unreadable"}
        return None

    @staticmethod
    def _crash_item(cand: Candidate) -> dict:
        return {"path": cand.path, "sha1": None, "size": cand.size, "mtime_ns": cand.mtime_ns, "pages": None,
                "guess": "unsure", "reasons": [PARSER_DID_NOT_FINISH], "at": now_iso()}

    def _did_not_finish(self, cand: Candidate) -> dict:
        """The last run opened this file and never came back. It is not opened again automatically."""
        self.quarantine.add(self._crash_item(cand), replace=True)
        self.journal.done(cand.path, cand.size, cand.mtime_ns, "crashed")
        self.counts["unsure"] += 1
        self.counts["did_not_finish"] += 1
        return {"path": cand.path, "verdict": "unsure", "outcome": "did-not-finish", "entry": None}

    def _open(self, cand: Candidate) -> tuple[Probe, bool]:
        """The one open of the file, with the journal line written first."""
        path = cand.path
        self.journal.start(path, cand.size, cand.mtime_ns)
        t0 = time.monotonic()
        failed = False
        try:
            probe = scan_mod.probe_pdf(path, cand)
        except KeyboardInterrupt:
            if time.monotonic() - t0 < HUNG_AFTER_SECONDS:
                self.journal.stop(path, cand.size, cand.mtime_ns)      # the run was stopped; this file is not blamed
            raise
        except Exception as exc:
            failed = True
            probe = Probe(path=path, sha1="", size=cand.size, mtime_ns=cand.mtime_ns, n_pages=0,
                          verdict="unreadable", reasons=[f"the parser failed on it: {type(exc).__name__}"])
        self.counts["opened"] += 1
        self.journal.probed(path, cand.size, cand.mtime_ns, probe.verdict)
        return probe, failed

    def _judge(self, probe: Probe, path: str, forced: bool) -> str:
        """The scanner's verdict, corrected by what the researcher has said."""
        verdict = probe.verdict if probe.verdict in VERDICTS else "unsure"
        if verdict == "unreadable":
            return verdict
        paper = "file" if forced else rules_mod.says_paper(self.rules, path, probe.sha1)
        not_paper = rules_mod.says_not_paper(self.rules, path, probe.sha1)
        if paper == "file":
            return "paper"                                 # the researcher named this very file
        if not_paper == "file" and verdict != "personal":
            return "not-paper"
        if verdict == "unsure" and paper:
            return "paper"                                 # a folder or pattern rule settles what was unsure
        if verdict == "unsure" and not_paper:
            return "not-paper"
        if verdict == "personal" and rules_mod.wants_reconsider(self.rules, path):
            return "unsure"                                # taken off the skip list: ask, do not decide
        return verdict

    def _supersede(self, path: str, sha1: str) -> None:
        """The bytes at `path` are now `sha1`: any other version recorded at that path is gone."""
        p = norm_path(path)
        for eid in sorted({eid for eid, f in self.files.at(path) if f.sha1 != sha1 and not f.missing}):
            try:
                entry = self.store.get(eid)
            except NotFound:
                continue
            changed = False
            for f in entry.files:
                if norm_path(f.path) == p and f.sha1 != sha1 and not f.missing:
                    f.missing = changed = True
            if changed:
                self.store.update(entry)
                self.files.record(entry)
                self.counts["superseded"] += 1

    # -- a paper -------------------------------------------------------------------
    def _live(self, entry_id: str) -> Entry:
        entry = self.store.get(entry_id)
        for _ in range(5):                                 # follow redirect tombstones left by a merge
            if not entry.merged_into:
                break
            entry = self.store.get(entry.merged_into)
        return entry

    def _paper(self, probe: Probe, cand: Candidate) -> tuple[Entry, str]:
        path = cand.path
        ids = normalise_ids(probe.ids)
        title, title_source = (probe.title or "").strip(), probe.title_source or "pdf"
        if not title and (probe.meta_title or "").strip():
            title, title_source = probe.meta_title.strip(), "pdf-metadata"
        if not title:                                      # a file the researcher confirmed, with no title found
            title, title_source = os.path.splitext(os.path.basename(path))[0], "file-name"
        authors = authors_from(probe)
        fref = FileRef(path=path, sha1=probe.sha1, size=probe.size or cand.size, mtime_ns=probe.mtime_ns or cand.mtime_ns,
                       pages=probe.n_pages or None, arxiv_version=probe.arxiv_version)
        md = pages_to_markdown(probe.pages) if probe.pages else ""
        id_source = _id_sources(cand, ids)
        first = authors[0].name if authors else None
        fuzzy_title = title if title_source != "file-name" else None

        match = self.ident.find(ids, sha1=probe.sha1, path=path, title=fuzzy_title, first_author=first)
        if match and match.by == "path":
            holder = self.files.current_holder(path) or match.entry_id
            try:
                conflict = _ids_conflict(self._live(holder).ids, ids)
            except NotFound:
                conflict = True
            # A path that now holds a different work (a reused download name) is matched as that work.
            match = self.ident.find(ids, title=fuzzy_title, first_author=first) if conflict else Match(holder, "path")
        if match:
            return self._attach(match.entry_id, fref, probe, md, ids, title, title_source, id_source)

        entry = Entry(kind="reference", kind_confirmed=True, ids=ids, title=title, title_source=title_source,
                      authors=authors, files=[fref])
        prov = entry.provenance
        prov["title"] = title_source
        if authors:
            prov["authors"] = "pdf-author-lines"
        for k in ID_KEYS:
            if getattr(ids, k):
                prov[k] = id_source.get(k, "pdf-page-1")
        self._carry_flags(entry, probe, replace=True)
        # The kind is decided from local signals first, so that a draft reaches no resolver at all,
        # not even the offline one. It is decided again whenever a resolver adds to the record.
        self._decide_kind(entry, path)
        if entry.kind != "draft" and _learned(self._resolve(entry, online=False)):
            self._decide_kind(entry, path)
        if never_looked_up(entry):
            entry.resolve_state = "skipped"
        elif self._may_go_online(entry) and _learned(self._resolve(entry, online=True)):
            self._decide_kind(entry, path)                 # the confirmed record may carry the researcher's author ID
        # The resolver may have named the work: it can be one the library already has.
        again = self.ident.find(entry.ids, title=entry.title if entry.title_source != "file-name" else None,
                                first_author=entry.authors[0].name if entry.authors else None)
        if again:
            return self._attach(again.entry_id, fref, probe, md, entry.ids, entry.title, entry.title_source, id_source)
        if not entry.abstract and md:
            abstract = front(md).abstract
            if abstract:
                entry.abstract, prov["abstract"] = abstract, "pypdf"
        entry = self.store.create(entry)
        if md:
            self.store.write_text(entry.id, probe.sha1[:TEXT_KEY_LEN], "pypdf", md)
        self.ident.add(entry)
        self.files.record(entry)
        return entry, "new"

    def _attach(self, entry_id: str, fref: FileRef, probe: Probe, md: str, ids: Ids, title: str,
                title_source: str, id_source: dict) -> tuple[Entry, str]:
        """A copy, a new version, or a file already recorded: it joins the entry, it never makes a second one."""
        entry = self._live(entry_id)
        p = norm_path(fref.path)
        same = next((f for f in entry.files if f.sha1 == fref.sha1 and norm_path(f.path) == p), None)
        earlier = same or next((f for f in reversed(entry.files) if norm_path(f.path) == p), None)
        if earlier is not None:
            fref.origin = earlier.origin
        if same is not None:
            fref.read, fref.cited = same.read, same.cited
        dirty = False
        for k in ID_KEYS:                                  # an ID the entry lacked; never an overwrite
            v = getattr(ids, k)
            if v and not getattr(entry.ids, k):
                setattr(entry.ids, k, v)
                entry.provenance[k] = id_source.get(k, "pdf-page-1")
                dirty = True
        if not entry.title.strip() and title and title_source != "file-name":
            entry.title, entry.title_source, entry.provenance["title"] = title, title_source, title_source
            dirty = True
        if not entry.abstract and md:
            abstract = front(md).abstract
            if abstract:
                entry.abstract, entry.provenance["abstract"] = abstract, "pypdf"
                dirty = True
        if entry.kind == "lead":                           # the researcher has the PDF: a lead they saved
            entry.kind, entry.kind_confirmed, entry.provenance["kind"] = "reference", True, "file-in-library"
            dirty = True
        dirty = self._carry_flags(entry, probe, replace=earlier is not None) or dirty
        if dirty:
            self.store.update(entry)
        entry = self.store.attach_file(entry.id, fref)
        if md:
            self.store.write_text(entry.id, probe.sha1[:TEXT_KEY_LEN], "pypdf", md)
        self.ident.add(entry)
        self.files.record(entry)
        return entry, ("known" if same is not None else "attached")

    @staticmethod
    def _carry_flags(entry: Entry, probe: Probe, *, replace: bool) -> bool:
        """The scanner's flags (invisible text, line numbers) ride in the provenance, for the reviewer to warn on."""
        new = {clean(f, 40) for f in (probe.flags or []) if f}
        old = set(filter(None, (entry.provenance.get("flags") or "").split(",")))
        want = new if replace else (old | new)
        if want == old:
            return False
        if want:
            entry.provenance["flags"] = ",".join(sorted(want))
        else:
            entry.provenance.pop("flags", None)
        return True

    def _resolve(self, entry: Entry, *, online: bool):
        try:
            if online:
                if not self._sources_asked:
                    self._sources_asked = True
                    self._sources, why = online_sources(self.paths, self.config)
                    if why:
                        self.note(why)
                if self._sources is None:
                    return None                            # no source clients yet: resolve_state stays as it is
                found = resolve_mod.resolve(entry, sources=self._sources, config=self.config, offline=False,
                                            localbib=self.localbib)
            else:
                found = resolve_mod.resolve(entry, config=self.config, offline=True, localbib=self.localbib)
            resolve_mod.apply_resolved(entry, found)
            return found
        except Exception as exc:                           # one bad record must not stop a thousand-file run
            self.note(f"the {'online' if online else 'offline'} resolver failed on some entries ({type(exc).__name__})")
            return None

    def _may_go_online(self, entry: Entry) -> bool:
        return not self.offline and not never_looked_up(entry) and bool(http_mod.may_lookup(entry, self.config))

    def _decide_kind(self, entry: Entry, path: str) -> None:
        try:
            kind, confirmed = kinds_mod.decide_kind(entry.authors, has_public_record=has_public_record(entry),
                                                    identity=self.config.author,
                                                    is_latex_project=self._latex_project(path))
        except Exception as exc:
            self.note(f"the kind could not be decided for some entries ({type(exc).__name__}); they are references")
            return
        if kind not in KINDS:
            return
        entry.kind, entry.kind_confirmed = kind, bool(confirmed)
        entry.provenance["kind"] = "author-identity" if kind in ("own-paper", "draft") else "default"

    def _latex_project(self, path: str) -> bool:
        """The PDF sits beside its own LaTeX build files (main.pdf next to main.tex). Names only: nothing is opened."""
        folder, name = os.path.split(path)
        if folder not in self._listings:
            try:
                self._listings[folder] = {n.casefold() for n in os.listdir(folder)}
            except OSError:
                self._listings[folder] = set()
        stem = os.path.splitext(name)[0].casefold()
        return any(stem + ext in self._listings[folder] for ext in (".tex", ".aux", ".fls", ".synctex.gz", ".fdb_latexmk"))

    # -- rescan --------------------------------------------------------------------
    def revisit(self) -> dict:
        """Look at every file the library knows: gone -> missing, back -> restored, changed -> read again."""
        out = {"files_checked": 0, "files_missing": 0, "files_restored": 0, "files_changed": 0}
        changed: dict[str, Candidate] = {}
        for entry in list(self.store.iter_entries()):
            if entry.merged_into:
                continue
            newest = {norm_path(f.path): f for f in entry.files}     # an older version at the same path stays missing
            dirty = False
            for f in entry.files:
                if newest[norm_path(f.path)] is not f:
                    continue
                out["files_checked"] += 1
                try:
                    st = os.stat(f.path)
                except (FileNotFoundError, NotADirectoryError):
                    if not f.missing:
                        f.missing = dirty = True
                        out["files_missing"] += 1
                    continue
                except OSError:                            # locked or unreachable: nothing can be said about it
                    continue
                if st.st_size == f.size and st.st_mtime_ns == f.mtime_ns:
                    if f.missing:
                        f.missing, dirty = False, True
                        out["files_restored"] += 1
                    continue
                changed.setdefault(norm_path(f.path), Candidate(path=f.path, name=os.path.basename(f.path),
                                                                 size=st.st_size, mtime_ns=st.st_mtime_ns))
            if dirty:                                      # the entry is kept: only the flag changes
                self.store.update(entry)
                self.files.record(entry)
        for cand in changed.values():
            out["files_changed"] += 1
            self.handle(cand)
        return out

    # -- quarantine answers ----------------------------------------------------------
    def learn(self, items: list[dict], as_kind: str, remember: str, pattern: str | None) -> list[dict]:
        """Turn an answer into rules. Returns the rules added."""
        r, added = self.rules, []
        before = {k: list(r.get(k) or []) for k in rules_mod.KEYS}

        def put(key: str, value: str) -> None:
            if rules_mod.add_rule(r, key, value):
                added.append({"rule": key, "value": value})

        if remember == "pattern":
            globs = ([rules_mod.check_pattern(pattern)] if pattern
                     else sorted({rules_mod.pattern_for(os.path.basename(it["path"])) for it in items}))
            for g in globs:
                put("treat_as_paper" if as_kind == "paper" else "skip_name_patterns", g)
        elif remember == "folder":
            folders = sorted({it["path"].replace("\\", "/").rsplit("/", 1)[0] for it in items})
            if as_kind != "paper":                         # "skip this folder" must not hide papers
                fix = "Use --remember pattern or --remember file for this answer."
                roots = {norm_path(abs_path(x)) for x in self.config.paper_folders}
                for f in folders:
                    if norm_path(f) in roots:
                        raise UsageError(f"{f} is one of your paper folders: skipping it would hide every paper in it.", fix)
                    held = sum(1 for refs in self.files.refs.values() for fr in refs
                               if not fr.missing and norm_path(fr.path).startswith(norm_path(f) + "/"))
                    if held:
                        raise UsageError(f"{held} of the library's papers are in {f}: skipping the folder would "
                                         "hide new papers there.", fix)
            for f in folders:
                put("treat_as_paper" if as_kind == "paper" else "skip_folders", f)
        else:
            for it in items:
                if as_kind in ("paper", "not-paper"):
                    key = "treat_as_paper" if as_kind == "paper" else "treat_as_not_paper"
                    put(key, it["path"])
                    if it.get("sha1"):
                        put(key, it["sha1"])
        for it in items:                                   # the new answer replaces an older one about the same file
            other = "treat_as_not_paper" if as_kind == "paper" else "treat_as_paper"
            for value in filter(None, (it["path"], it.get("sha1"))):
                rules_mod.remove_rule(r, other, value)
            if as_kind != "paper":
                rules_mod.remove_rule(r, "reconsider", it["path"])
        if any(before[k] != (r.get(k) or []) for k in rules_mod.KEYS):
            rules_mod.save_rules(self.paths, r)
        return added

    def covered(self, item: dict, as_kind: str) -> bool:
        """Does a folder or pattern rule now settle this quarantine item too?"""
        if as_kind == "paper":
            return bool(rules_mod.says_paper(self.rules, item["path"], item.get("sha1")))
        return bool(rules_mod.skips(self.rules, item["path"]))

    def apply_answer(self, item: dict, as_kind: str) -> dict:
        path = item["path"]
        out = {"path": path, "as": as_kind}
        try:
            st = os.stat(path)
        except OSError:
            st = None
        if as_kind == "paper":
            if st is None:
                self.quarantine.remove(path)
                self.journal.forget(path)
                return {**out, "ingested": False, "why": "the file is no longer there"}
            res = self.handle(Candidate(path=path, name=os.path.basename(path), size=st.st_size,
                                        mtime_ns=st.st_mtime_ns), answer="paper")
            if res.get("entry"):
                return {**out, "ingested": True, "outcome": res["outcome"],
                        "entry": self.store.get(res["entry"]).summary()}
            return {**out, "ingested": False, "why": "; ".join(res.get("reasons") or []) or "the file could not be read"}
        size = item.get("size") if item.get("size") is not None else (st.st_size if st else 0)
        mtime = item.get("mtime_ns") if item.get("mtime_ns") is not None else (st.st_mtime_ns if st else 0)
        self.quarantine.remove(path)
        if as_kind == "personal":
            self.skipped.add({"path": path, "reason": SKIP_BY_ANSWER, "at": now_iso()})
            out["removed"] = self.purge(path, item.get("sha1"))
            self.journal.done(path, size, mtime, "personal")
        else:
            self.journal.done(path, size, mtime, "not-paper", sha1=item.get("sha1"))
        return out

    def purge(self, path: str, sha1: str | None) -> dict:
        """Take every trace of a personal file's text out of the library (the index follows at the next sync)."""
        p = norm_path(path)
        out = {"entries_removed": 0, "files_detached": 0, "texts_removed": 0}
        holders = {eid for eid, _ in self.files.at(path)} | set(self.files.with_sha1(sha1) if sha1 else ())
        for eid in sorted(holders):
            try:
                entry = self.store.get(eid)
            except NotFound:
                continue
            gone = [f for f in entry.files if norm_path(f.path) == p or (sha1 and f.sha1 == sha1)]
            if not gone:
                continue
            keep = [f for f in entry.files if not any(f is g for g in gone)]
            folder = self.paths.entry_dir(entry.slug)
            if not keep and not (entry.body.strip() or entry.projects or entry.ideas):
                for _ in range(3):                         # the entry was nothing but this file
                    shutil.rmtree(folder, ignore_errors=True)
                    if not folder.exists():
                        break
                    time.sleep(0.1)
                if (folder / "entry.md").exists():
                    self.note(f"could not remove {folder}; delete it by hand")
                else:
                    out["entries_removed"] += 1
                    continue
            kept_keys = {f.sha1[:TEXT_KEY_LEN] for f in keep}
            for text_key in {f.sha1[:TEXT_KEY_LEN] for f in gone} - kept_keys:
                for t in (folder / "text").glob(f"{text_key}.*.md"):
                    out["texts_removed"] += int(_unlink(t))
            entry.files = keep
            if not keep and entry.provenance.get("abstract") == "pypdf":
                entry.abstract = None
                entry.provenance.pop("abstract", None)
            self.store.update(entry)
            out["files_detached"] += len(gone)
        if out["entries_removed"] or out["files_detached"]:
            self._reload_library()
        return out


# -- the commands ---------------------------------------------------------------------
def ingest(paths: DataPaths, roots: list[Path], *, offline: bool = True, config: Config | None = None,
           progress: Callable[[str], None] | None = None, sync_index: bool = True,
           limit: int | None = None, rescan: bool = False) -> dict:
    """Scan the roots and bring every paper into the library. Safe to kill and run again.

    `limit` bounds how many files are opened (a first run on a big folder); `rescan`
    first revisits every file the library already knows.
    """
    t0 = time.time()
    roots = [Path(abs_path(r)) for r in roots]
    with _Run(paths, config, offline=offline, progress=progress, limit=limit) as run:
        resumed = run.journal.begin_run()
        complete, revisited = True, {}
        try:
            if rescan:
                revisited = run.revisit()
            for cand in scan_mod.iter_candidates(roots, run.rules):
                run.handle(cand)
        except _LimitReached:
            complete = False
        report = run.report()
        report.update(revisited)
        report.update(resumed=resumed, complete=complete)
        if sync_index:
            run.say("building the search index")
            report["index"] = asdict(Index(paths, run.store).sync())
        run.journal.end_run(complete=complete)
        report["seconds"] = round(time.time() - t0, 2)
    return report


def status(paths: DataPaths) -> dict:
    """Counts from the journal, the quarantine and the skip list. Nothing is scanned or changed."""
    journal = Journal(paths.scan_journal, readonly=True)
    quarantine = {norm_path(r["path"]) for r in read_jsonl_tolerant(paths.quarantine)[0] if r.get("path")}
    skipped = {norm_path(r["path"]) for r in read_jsonl_tolerant(paths.skip_list)[0] if r.get("path")}
    rules = rules_mod.load_rules(paths)
    return {"journal": journal.summary(), "quarantine": len(quarantine), "skip_list": len(skipped),
            "rules": {k: len(rules.get(k) or []) for k in rules_mod.KEYS},
            "running": RunLock(lock_file(paths)).busy()}


def _listing(file: Path) -> list[dict]:
    seen: dict[str, dict] = {}
    for rec in read_jsonl_tolerant(file)[0]:
        if rec.get("path"):
            seen[norm_path(rec["path"])] = rec
    return list(seen.values())


def list_quarantine(paths: DataPaths, limit: int | None = None) -> dict:
    """The files waiting for an answer. Paths are the researcher's own; every other string is cleaned."""
    items = _listing(paths.quarantine)
    shown = items if not limit or limit < 0 else items[:limit]
    return {"total": len(items),
            "items": [{"index": i, "path": it["path"], "guess": clean(it.get("guess"), 20) or "unsure",
                       "reasons": [clean(r, 200) for r in (it.get("reasons") or [])][:6],
                       "pages": it.get("pages"), "at": it.get("at")} for i, it in enumerate(shown, start=1)]}


def list_skipped(paths: DataPaths, limit: int | None = None) -> dict:
    items = _listing(paths.skip_list)
    shown = items if not limit or limit < 0 else items[:limit]
    return {"total": len(items), "skipped": [{"path": it["path"], "reason": clean(it.get("reason"), 200),
                                              "at": it.get("at")} for it in shown]}


def forget_skipped(paths: DataPaths, targets: list[str], *, config: Config | None = None) -> dict:
    """Take files off the skip list so the next ingest looks at them again."""
    with _Run(paths, config) as run:
        forgotten, absent = [], []
        for target in targets:
            item = run.skipped.remove(abs_path(target))
            if item is None:
                absent.append(abs_path(target))
                continue
            rules_mod.add_rule(run.rules, "reconsider", item["path"])
            run.journal.forget(item["path"])
            forgotten.append(item["path"])
        if forgotten:
            rules_mod.save_rules(paths, run.rules)
        return {"forgotten": forgotten, "not_on_the_skip_list": absent, "skip_list": len(run.skipped)}


def _select(items: list[dict], refs: list[str], everything: bool) -> list[dict]:
    if not refs:
        if everything:
            return list(items)
        raise UsageError("Say which file: an index from `quarantine list`, a file path, a folder, or --all.",
                         "Run `brutal-scholar quarantine list` to see the items.")
    chosen: dict[str, dict] = {}
    for ref in refs:
        ref = str(ref).strip()
        if ref.isdigit():
            if not 1 <= int(ref) <= len(items):
                raise NotFound(f"There is no quarantine item {ref}; the list has {len(items)}.",
                               "Run `brutal-scholar quarantine list`.")
            found = [items[int(ref) - 1]]
        else:
            p = norm_path(abs_path(ref))
            found = ([it for it in items if norm_path(it["path"]) == p]
                     or [it for it in items if norm_path(it["path"]).startswith(p + "/")])
            if not found:
                raise NotFound("That path is not in the quarantine, and no quarantined file is under it.",
                               "Run `brutal-scholar quarantine list`.")
        for it in found:
            chosen[norm_path(it["path"])] = it
    return list(chosen.values())


def answer_quarantine(paths: DataPaths, refs: list[str], *, as_kind: str, remember: str | None = None,
                      pattern: str | None = None, everything: bool = False, offline: bool = True,
                      config: Config | None = None, progress: Callable[[str], None] | None = None,
                      sync_index: bool = True) -> dict:
    """Record the researcher's answer for quarantined files, learn a rule from it, and act on it now."""
    if as_kind not in ANSWERS:
        raise UsageError(f"Unknown answer {as_kind!r}.", "Use --as paper, not-paper or personal.")
    remember = remember or ("pattern" if pattern else "file")
    if remember not in REMEMBER:
        raise UsageError(f"Unknown --remember {remember!r}.", "Use file, folder or pattern.")
    if pattern and remember != "pattern":
        raise UsageError("--pattern only goes with --remember pattern.", "Drop one of the two.")
    with _Run(paths, config, offline=offline, progress=progress) as run:
        chosen = _select(run.quarantine.values(), refs, everything)
        added = run.learn(chosen, as_kind, remember, pattern)
        if remember != "file":                             # the rule settles its other files in the same breath
            keys = {norm_path(it["path"]) for it in chosen}
            chosen += [it for it in run.quarantine.values() if norm_path(it["path"]) not in keys and run.covered(it, as_kind)]
        results = [run.apply_answer(item, as_kind) for item in chosen]
        run.journal.compact()
        report = {"answered": len(results), "as": as_kind, "remember": remember, "rules_added": added,
                  "items": results, "remaining": len(run.quarantine)}
        if run.notes:
            report["notes"] = list(run.notes)
        touched = any(r.get("ingested") or any((r.get("removed") or {}).values()) for r in results)
        if sync_index and touched:
            report["index"] = asdict(Index(paths, run.store).sync())
    return report
