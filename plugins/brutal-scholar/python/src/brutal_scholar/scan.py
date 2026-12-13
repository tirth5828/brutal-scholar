"""The folder scanner. WORKSTREAM B owns this file.

Local signals only: nothing here touches the network.

    iter_candidates(roots, rules)   walk folders; names and stat only; opens nothing
    probe_pdf(path, candidate)      THE ONLY place in the package that opens a PDF; one open per file
    small_caps_title(...)           the whole title of a page that sets it in small capitals
    effective_verdict(probe, rules) the probe's verdict after the researcher's rules
    in_latex_project(pdf_path)      is the PDF in a folder with .tex and .bib files? (names only)
    census(roots, rules)            names, counts and paths for the setup skill; opens nothing
    load_rules(path) / Rules        the researcher's scan rules (see below)

THE PAPER RULE IS FROZEN. `probe_pdf(...).verdict == "paper"` holds exactly when
the 2026-12-01 bake-off (scan_papers.py) would have written a record for the
file: 4 to 120 pages; page 1 has at least 200 characters of text; page 1 does
not match PERSONAL_TEXT; a references heading on some page after page 2; and an
abstract on pages 1-2, or an arXiv/ACL ID in the file name, or an arXiv stamp on
page 1. The IDs and the title are extracted the same way (plus: the PDF's
metadata title replaces a largest-font title shorter than 15 characters). The
retrieval numbers the product promises were measured on the corpus this rule
selected, so the rule is not to be "improved". tests/scan/test_bakeoff_golden.py
compares it with a copy of the bake-off's code. Rules, flags and reasons live
around the rule and never change `Probe.verdict`.

Two repairs sit on top of the bake-off's title and never touch the verdict: a
title set in small capitals (ICLR style), of which the largest-font rule keeps only
the full-size capitals, is read whole (`small_caps_title`, title_source
"pdf-small-caps"); and a template's or a venue's boilerplate ("A template for the
arxiv style" in the metadata, "Preprint. Under review.") is never a title, nor an
author line (`is_boilerplate_title`). Any other page gets the bake-off's title as before.

THE RULES FILE (`<data>/state/rules.json`, `DataPaths.rules`). A JSON object;
every key is optional; unknown keys are kept by whoever writes the file and
ignored here:

    {
      "schema": 1,
      "skip_folders": ["C:/Users/me/Papers/old-scans", "slides"],
      "skip_name_patterns": ["*_poster.pdf", "homework*", "*/teaching/*.pdf"],
      "treat_as_paper": ["C:/Users/me/Papers/offer_curves.pdf", "3fa9c1d2b7e4..."],
      "treat_as_not_paper": ["C:/Users/me/Papers/handout.pdf", "9b1c0d7e55aa..."],
      "skip_producers": ["PowerPoint", "Canva"],
      "reconsider": ["C:/Users/me/Papers/cover_letter_generation.pdf"]
    }

* skip_folders: an item with a slash, a backslash or a drive letter is a folder
  PATH, to be given in full (that folder and everything under it is skipped; a
  root inside it yields nothing). Any other item is a folder NAME, skipped at
  every depth. Both are compared without regard to case. This adds to SKIP_DIRS
  and to the skipping of folders whose name starts with a dot. Links and
  junctions to folders are never followed.
* skip_name_patterns: globs (fnmatch: `*`, `?`, `[abc]`), compared without
  regard to case. A pattern with a slash is matched against the whole path
  (forward slashes); any other pattern against the file name.
* treat_as_paper: files the researcher accepted. An item of 12 to 40 hex digits
  is a sha1 (or its first digits); any other item is a file path. A path match
  is known before the file is opened: `iter_candidates` yields the file with
  `name_verdict="paper"`, even when its name looks personal or matches a skip
  pattern. A sha1 match is known only after the probe: `effective_verdict`
  applies it. (A file inside a skipped folder is still not reached.)
  Ingest (rules.py) reads two more shapes in this list, which the scanner
  ignores: a folder path and a file-name glob. They settle files the scanner
  was unsure about and nothing else.
* treat_as_not_paper: files the researcher said are not papers, by path or sha1
  like treat_as_paper. Applied by `effective_verdict` after treat_as_paper (a
  file in both lists is a paper); a personal verdict is never changed by it.
* skip_producers: text compared, without regard to case, with the PDF's
  Producer and Creator metadata; an item matches when it is contained in either
  (or, when it has `*` or `?`, when it matches as a glob). Applied by
  `effective_verdict`, because the producer is only known once the file is open.
* reconsider: file paths the researcher took off the skip list. Their name no
  longer marks them personal (`iter_candidates` yields them with no
  name_verdict), so the file is opened and judged by its content.

`rules.py` is the reader and writer of this file for ingest and agrees with this
module on every key.

Each list item is a string, or an object carrying the value under one of these
keys, so a rule can record when and why it was made:
skip_folders `path` | `name`; skip_name_patterns `pattern`; treat_as_paper and
treat_as_not_paper `path` | `sha1`; skip_producers `producer`; reconsider `path`.
"""
from __future__ import annotations

import bisect
import fnmatch
import hashlib
import io
import logging
import math
import os
import re
import stat as stat_mod
import time
import warnings
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator

from .contracts import MAX_PAGES, MIN_PAGE1_CHARS, MIN_PAGES
from .errors import BSError
from .fsutil import read_json
from .model import Candidate, Ids, Probe

# ---------------------------------------------------------------------------
# Ported verbatim from the bake-off. Do not edit: the paper rule depends on them.
# ---------------------------------------------------------------------------
SKIP_DIRS = {"figures", "figure", "figs", "results", "poster", "posters", "resume",
             "resumes", "tailored", "brain", ".git", "node_modules", "__pycache__"}

# Tokens in a file name that suggest a personal document. Matched as whole tokens.
PERSONAL_TOKENS = {
    "resume", "résumé", "cv", "curriculum", "cover", "letter", "offer", "invoice",
    "receipt", "bill", "statement", "bank", "tax", "w2", "1040", "i20", "i-20",
    "ds160", "visa", "passport", "license", "licence", "aadhar", "aadhaar", "pan",
    "ssn", "ticket", "boarding", "itinerary", "booking", "reservation", "hotel",
    "flight", "insurance", "lease", "rent", "transcript", "marksheet",
    "certificate", "payslip", "salary", "contract", "agreement", "loan", "medical",
    "prescription", "admission", "sop", "recommendation", "lor", "signed", "scan",
    "scanned", "payment", "refund", "tuition", "fee", "fees", "ead", "opt", "i983",
    "i-983", "irs", "ssa", "utility", "grades", "gpa", "id", "card",
}

PERSONAL_TEXT = re.compile(
    r"curriculum vitae|\bresume\b|work experience|professional experience|"
    r"dear (sir|madam|hiring|admissions|committee|mr|ms|dr)|sincerely,|"
    r"\binvoice\b|passport|account number|statement period|boarding pass|"
    r"itinerary|date of birth|social security|offer letter|pay stub|"
    r"tuition|bill to|amount due",
    re.I,
)

ARXIV_STAMP = re.compile(r"arXiv:(\d{4}\.\d{4,5})(v\d+)?", re.I)
ACL_ID = re.compile(r"^(\d{4}\.[a-z0-9\-]+\.\d+)$", re.I)
DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
REFS = re.compile(r"(?:^|\n)\s*(?:\d+\.?\s*|[IVX]+\.?\s*)?(?:References|REFERENCES|Bibliography|"
                  r"BIBLIOGRAPHY|R\s?E\s?F\s?E\s?R\s?E\s?N\s?C\s?E\s?S|Literature Cited)\b")
ABS_START = re.compile(r"\bA\s?B\s?S\s?T\s?R\s?A\s?C\s?T\b|\bAbstract\b", re.I)
_ARXIV_NAME = re.compile(r"(?:arxiv[_\-. ]?)?(\d{4}\.\d{4,5})(v\d+)?(?![\d.])", re.I)


def name_tokens(name: str) -> set[str]:
    stem = os.path.splitext(name)[0].lower()
    return set(t for t in re.split(r"[^a-z0-9é\-]+|[\-_]", stem) if t)


def looks_personal_name(name: str) -> bool:
    return bool(name_tokens(name) & PERSONAL_TOKENS)


def arxiv_from_name(name: str) -> tuple[str | None, str | None]:
    m = _ARXIV_NAME.match(os.path.splitext(name)[0])
    return (m.group(1), m.group(2)) if m else (None, None)


def acl_from_name(name: str) -> str | None:
    """The ACL Anthology ID in a file name, lower-cased (the bake-off kept the name's case)."""
    m = ACL_ID.match(os.path.splitext(name)[0])
    return m.group(1).lower() if m else None


# ---------------------------------------------------------------------------
# Flags and thresholds that are NOT part of the paper rule
# ---------------------------------------------------------------------------
FLAG_TINY_TEXT = "tiny-text"            # text under TINY_PT on page 1 or 2: hidden from a human reader
FLAG_LINE_NUMBERS = "line-numbers"      # margin line numbers, typical of a review draft
FLAG_NO_TEXT_LAYER = "no-text-layer"    # a scan: the first pages carry no text
TINY_PT = 2.0
TINY_MIN_LETTERS = 16                   # fewer tiny letters than this is a stray mark, not a message
AUTHOR_LINES_MAX = 6
_LINE_MAX = 300
_SCAN_PAGE_CHARS = 20                   # a page with fewer characters than this has no text layer

CENSUS_MAX_ENTRIES = 60_000
CENSUS_MAX_SECONDS = 12.0
_CENSUS_LIST_MAX = 25                   # how many .bib files and LaTeX projects are listed per root


# ---------------------------------------------------------------------------
# The researcher's rules
# ---------------------------------------------------------------------------
RULES_SCHEMA = 1
RULE_KEYS = ("skip_folders", "skip_name_patterns", "treat_as_paper", "treat_as_not_paper", "skip_producers",
             "reconsider")
RULE_ITEM_FIELDS = {"skip_folders": ("path", "name"), "skip_name_patterns": ("pattern",),
                    "treat_as_paper": ("path", "sha1"), "treat_as_not_paper": ("path", "sha1"),
                    "skip_producers": ("producer",), "reconsider": ("path",)}
_SHA1ISH = re.compile(r"^[0-9a-f]{12,40}$", re.I)
_PATHISH = re.compile(r"[\\/]|^[A-Za-z]:|^~")


def empty_rules() -> dict:
    return {"schema": RULES_SCHEMA, **{k: [] for k in RULE_KEYS}}


def load_rules(path: Path | str) -> dict:
    """Read a rules file. A missing file is no rules; an unreadable one is an error, never ignored."""
    try:
        data = read_json(Path(path), default=None)
    except ValueError as exc:
        raise BSError(f"The rules file {path} is not valid JSON ({type(exc).__name__}).",
                      "Fix or delete the file; rules are relearned from quarantine answers.",
                      code="BAD_RULES") from exc
    if data is None:
        return empty_rules()
    if not isinstance(data, dict):
        raise BSError(f"The rules file {path} must hold a JSON object.",
                      "Fix or delete the file; rules are relearned from quarantine answers.", code="BAD_RULES")
    return {**empty_rules(), **data}


def path_key(path: str | os.PathLike) -> str:
    """How two spellings of one path compare equal: absolute, one separator, case folded on Windows."""
    return os.path.normcase(os.path.abspath(os.path.expanduser(os.fspath(path))))


def _rule_items(rules: dict, key: str, fields: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    raw = rules.get(key) or []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    for item in raw:
        values = [item] if isinstance(item, str) else [item.get(f) for f in fields] if isinstance(item, dict) else []
        out.extend(v.strip() for v in values if isinstance(v, str) and v.strip())
    return out


def _clean_producer(text: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\u00ae\u2122\u00a9]", "", text or "")).strip().casefold()


@dataclass
class Rules:
    """The rules, compiled once. Anything that takes `rules` takes a dict, a Rules or None."""
    skip_folder_names: set[str] = field(default_factory=set)
    skip_folder_paths: list[str] = field(default_factory=list)
    name_patterns: list[str] = field(default_factory=list)
    path_patterns: list[str] = field(default_factory=list)
    accept_paths: set[str] = field(default_factory=set)
    accept_sha1: list[str] = field(default_factory=list)
    reject_paths: set[str] = field(default_factory=set)
    reject_sha1: list[str] = field(default_factory=list)
    reconsider_paths: set[str] = field(default_factory=set)
    producers: list[str] = field(default_factory=list)

    @classmethod
    def of(cls, rules: "dict | Rules | None") -> "Rules":
        if isinstance(rules, Rules):
            return rules
        r = cls()
        if not isinstance(rules, dict):
            return r
        for item in _rule_items(rules, "skip_folders", ("path", "name")):
            if _PATHISH.search(item):
                r.skip_folder_paths.append(path_key(item))
            else:
                r.skip_folder_names.add(item.casefold())
        for item in _rule_items(rules, "skip_name_patterns", ("pattern",)):
            pat = item.replace("\\", "/").casefold()
            (r.path_patterns if "/" in pat else r.name_patterns).append(pat)
        for item in _rule_items(rules, "treat_as_paper", ("path", "sha1")):
            if _SHA1ISH.match(item):
                r.accept_sha1.append(item.lower())
            else:
                r.accept_paths.add(path_key(item))
        for item in _rule_items(rules, "treat_as_not_paper", ("path", "sha1")):
            if _SHA1ISH.match(item):
                r.reject_sha1.append(item.lower())
            else:
                r.reject_paths.add(path_key(item))
        r.reconsider_paths = {path_key(i) for i in _rule_items(rules, "reconsider", ("path",))}
        r.producers = [p for p in (_clean_producer(i) for i in _rule_items(rules, "skip_producers", ("producer",))) if p]
        return r

    # -- folders ---------------------------------------------------------------
    def skips_dir(self, name: str, path: str) -> bool:
        """True for SKIP_DIRS, dot folders and the rule folders."""
        low = name.casefold()
        if low in SKIP_DIRS or name.startswith(".") or low in self.skip_folder_names:
            return True
        return self.under_skipped_path(path)

    def under_skipped_path(self, path: str) -> bool:
        if not self.skip_folder_paths:
            return False
        key = path_key(path)
        return any(key == p or key.startswith(p.rstrip("\\/") + os.sep) for p in self.skip_folder_paths)

    # -- files -----------------------------------------------------------------
    def skips_name(self, name: str, path: str) -> bool:
        low = name.casefold()
        if any(fnmatch.fnmatchcase(low, p) for p in self.name_patterns):
            return True
        if self.path_patterns:
            full = path.replace("\\", "/").casefold()
            return any(fnmatch.fnmatchcase(full, p) for p in self.path_patterns)
        return False

    def accepts(self, *, path: str | None = None, sha1: str | None = None) -> bool:
        """Did the researcher accept this file (treat_as_paper), by path or by content hash?"""
        if path and self.accept_paths and path_key(path) in self.accept_paths:
            return True
        if sha1:
            s = sha1.lower()
            return any(s.startswith(a) for a in self.accept_sha1)
        return False

    def rejects(self, *, path: str | None = None, sha1: str | None = None) -> bool:
        """Did the researcher say this file is not a paper (treat_as_not_paper), by path or by content hash?"""
        if path and self.reject_paths and path_key(path) in self.reject_paths:
            return True
        if sha1:
            s = sha1.lower()
            return any(s.startswith(a) for a in self.reject_sha1)
        return False

    def reconsiders(self, path: str) -> bool:
        """Did the researcher take this file off the skip list (reconsider)?"""
        return bool(self.reconsider_paths) and path_key(path) in self.reconsider_paths

    def producer_match(self, *texts: str | None) -> str | None:
        """The skip_producers item that matches one of the given metadata strings, or None."""
        cleaned = [c for c in (_clean_producer(t) for t in texts) if c]
        for pat in self.producers:
            glob = any(ch in pat for ch in "*?")
            for c in cleaned:
                if fnmatch.fnmatchcase(c, pat) if glob else pat in c:
                    return pat
        return None


# ---------------------------------------------------------------------------
# The walk (shared by iter_candidates and census). Lists folders; opens no file.
# ---------------------------------------------------------------------------
_LINK_TAGS = {getattr(stat_mod, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
              getattr(stat_mod, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)}


def _is_real_dir(entry: os.DirEntry) -> bool:
    """A folder that is not a symlink or a junction (those can loop, and are never followed)."""
    try:
        if not entry.is_dir(follow_symlinks=False):
            return False
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return False
    return getattr(st, "st_reparse_tag", 0) not in _LINK_TAGS


def _sort_key(entry: os.DirEntry) -> tuple[str, str]:
    return entry.name.casefold(), entry.name


def _list_dir(dirpath: str) -> tuple[list[os.DirEntry], list[os.DirEntry]]:
    try:
        with os.scandir(dirpath) as it:
            entries = list(it)
    except OSError:
        return [], []
    dirs, files = [], []
    for e in entries:
        if _is_real_dir(e):
            dirs.append(e)
        else:
            try:
                if e.is_dir():          # a link to a folder: not followed, and not a file
                    continue
            except OSError:
                continue
            files.append(e)
    return sorted(dirs, key=_sort_key), sorted(files, key=_sort_key)


def _walk(root: str, rules: Rules, stop: Callable[[int], bool] | None = None
          ) -> Iterator[tuple[str, list[os.DirEntry], int]]:
    """Top-down, in a fixed order: yields (folder, its files, number of sub-folders skipped).

    `stop(n)` is told how many entries each folder listing held; the walk ends when it returns True.
    """
    if rules.under_skipped_path(root):
        return
    stack = [root]
    while stack:
        here = stack.pop()
        dirs, files = _list_dir(here)
        keep = [d for d in dirs if not rules.skips_dir(d.name, d.path)]
        yield here, files, len(dirs) - len(keep)
        if stop is not None and stop(len(dirs) + len(files)):
            return
        stack.extend(d.path for d in reversed(keep))


def _fwd(path: str) -> str:
    return path.replace("\\", "/")


def iter_candidates(roots: list[Path], rules: dict | None = None) -> Iterator[Candidate]:
    """Walk the roots and yield every PDF once, from names and stat only. Opens nothing.

    The order is fixed: roots as given; in each folder its files by name (case
    ignored), then its sub-folders the same way. A PDF reached twice (overlapping
    roots, one root inside another, or a root listed twice) is yielded the first
    time only. A root that is itself a PDF file is yielded. Paths are absolute,
    with forward slashes.

    `name_verdict` is "personal" when the name looks personal and carries no
    arXiv or ACL ID (skip it without opening it), "paper" when the researcher
    accepted that path in the rules (`treat_as_paper`), otherwise None. A path
    the researcher asked to look at again (`reconsider`) is never "personal".
    """
    compiled = Rules.of(rules)
    seen: set[str] = set()
    for root in roots:
        root_s = os.path.abspath(os.path.expanduser(os.fspath(root)))
        if os.path.isfile(root_s):
            cand = _candidate(root_s, os.path.basename(root_s), compiled, seen, explicit=True)
            if cand:
                yield cand
            continue
        for dirpath, files, _skipped in _walk(root_s, compiled):
            for e in files:
                cand = _candidate(os.path.join(dirpath, e.name), e.name, compiled, seen)
                if cand:
                    yield cand


def _candidate(path: str, name: str, rules: Rules, seen: set[str], explicit: bool = False) -> Candidate | None:
    if not name.lower().endswith(".pdf"):
        return None
    key = os.path.normcase(path)
    if key in seen:
        return None
    seen.add(key)
    accepted = key in rules.accept_paths
    if not accepted and not explicit and rules.skips_name(name, path):
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not stat_mod.S_ISREG(st.st_mode):
        return None
    arx, arxv = arxiv_from_name(name)
    acl = acl_from_name(name)
    if accepted:
        verdict = "paper"
    elif not arx and not acl and looks_personal_name(name) and key not in rules.reconsider_paths:
        verdict = "personal"
    else:
        verdict = None
    return Candidate(path=_fwd(path), name=name, size=st.st_size, mtime_ns=st.st_mtime_ns, name_verdict=verdict,
                     arxiv_from_name=arx, arxiv_version_from_name=arxv, acl_from_name=acl)


def in_latex_project(pdf_path: Path | str) -> bool:
    """Does the PDF sit in a LaTeX project: a folder holding `.tex` and `.bib` files?

    Looks at the PDF's own folder and the one above it (for `build/main.pdf`),
    by name only. This is the `is_latex_project` that `kinds.decide_kind` takes.
    """
    folder = os.path.dirname(os.path.abspath(os.fspath(pdf_path)))
    for here in (folder, os.path.dirname(folder)):
        try:
            with os.scandir(here) as it:
                names = [e.name.lower() for e in it]
        except OSError:
            continue
        if any(n.endswith(".tex") for n in names) and any(n.endswith(".bib") for n in names):
            return True
    return False


# ---------------------------------------------------------------------------
# The census: what is in these folders, for the setup skill. Opens nothing.
# ---------------------------------------------------------------------------
def census(roots: Iterable[Path | str], rules: dict | None = None, *, max_entries: int = CENSUS_MAX_ENTRIES,
           max_seconds: float = CENSUS_MAX_SECONDS, clock: Callable[[], float] = time.monotonic) -> dict:
    """Names, counts and paths only. No PDF is opened and no file's contents are read.

    Folders are skipped exactly as `iter_candidates` skips them, so `pdfs` is the
    number of files an ingest of that root would look at. Each root is counted in
    full, so a root inside another repeats its numbers; `totals` counts every
    file once. One budget covers all roots: when it runs out the walk stops,
    `capped` is true and every count is a lower bound.
    """
    compiled = Rules.of(rules)
    t0 = clock()
    spent = {"entries": 0, "why": ""}

    def stop(n: int) -> bool:
        spent["entries"] += n
        if spent["entries"] >= max_entries:
            spent["why"] = f"{max_entries:,} files and folders"
        elif clock() - t0 >= max_seconds:
            spent["why"] = f"{max_seconds:g} seconds"
        return bool(spent["why"])

    counted_dirs: set[str] = set()
    totals = _census_counts()
    out_roots = []
    for root in roots:
        root_s = os.path.abspath(os.path.expanduser(os.fspath(root)))
        rec: dict = {"root": _fwd(root_s), "exists": os.path.isdir(root_s), "walked": False, "complete": False,
                     **_census_counts(), "folders": 0, "folders_skipped": 0, "top_folders": [], "bib_files": [],
                     "bib_file_count": 0, "latex_projects": [], "latex_project_count": 0}
        out_roots.append(rec)
        if not rec["exists"] or spent["why"]:
            continue
        rec["walked"] = True
        per_folder: list[tuple[int, str]] = []
        n_bib = n_tex_projects = 0
        for dirpath, files, skipped in _walk(root_s, compiled, stop):
            dir_key = os.path.normcase(dirpath)
            first_visit = dir_key not in counted_dirs
            counted_dirs.add(dir_key)
            rec["folders"] += 1
            rec["folders_skipped"] += skipped
            here = _census_counts()
            has_tex = has_bib = False
            for e in files:
                low = e.name.lower()
                if low.endswith(".bib") or low.endswith(".bib.gz"):
                    has_bib = True
                    n_bib += 1
                    if len(rec["bib_files"]) < _CENSUS_LIST_MAX:
                        rec["bib_files"].append(_fwd(os.path.join(dirpath, e.name)))
                elif low.endswith(".tex"):
                    has_tex = True
                elif low.endswith(".pdf"):
                    _census_pdf(e, os.path.join(dirpath, e.name), compiled, here)
            if has_tex and has_bib:
                n_tex_projects += 1
                if len(rec["latex_projects"]) < _CENSUS_LIST_MAX:
                    rec["latex_projects"].append(_fwd(dirpath))
            for k, v in here.items():
                rec[k] += v
                if first_visit:
                    totals[k] += v
            if here["pdfs"]:
                per_folder.append((here["pdfs"], _fwd(dirpath)))
        rec["complete"] = not spent["why"]
        rec["bib_file_count"], rec["latex_project_count"] = n_bib, n_tex_projects
        rec["top_folders"] = [{"path": p, "pdfs": n} for n, p in sorted(per_folder, key=lambda x: (-x[0], x[1]))[:10]]
    capped = bool(spent["why"])
    return {
        "roots": out_roots, "totals": totals, "capped": capped,
        "cap": {"entries": max_entries, "seconds": max_seconds},
        "entries_seen": spent["entries"], "seconds": round(clock() - t0, 2),
        "note": (f"The walk stopped at its cap ({spent['why']}). Every count is a lower bound; "
                 "census a smaller folder for exact numbers.") if capped else "",
    }


def _census_counts() -> dict:
    return {"pdfs": 0, "arxiv_named": 0, "acl_named": 0, "personal_named": 0, "skipped_by_rules": 0, "total_bytes": 0}


def _census_pdf(entry: os.DirEntry, path: str, rules: Rules, counts: dict) -> None:
    name = entry.name
    accepted = os.path.normcase(path) in rules.accept_paths
    if not accepted and rules.skips_name(name, path):
        counts["skipped_by_rules"] += 1
        return
    try:
        if not entry.is_file():
            return
        size = entry.stat().st_size
    except OSError:
        return
    counts["pdfs"] += 1
    counts["total_bytes"] += size
    arx, _ = arxiv_from_name(name)
    acl = acl_from_name(name)
    if arx:
        counts["arxiv_named"] += 1
    elif acl:
        counts["acl_named"] += 1
    elif not accepted and looks_personal_name(name) and os.path.normcase(path) not in rules.reconsider_paths:
        counts["personal_named"] += 1


# ---------------------------------------------------------------------------
# The probe
# ---------------------------------------------------------------------------
@dataclass
class ScanProbe(Probe):
    """A Probe plus the PDF's Producer and Creator metadata (needed by `skip_producers`)."""
    producer: str = ""
    creator: str = ""


@contextmanager
def _quiet_pypdf():
    """pypdf reports every repair it makes on a sloppy PDF; none of it is for the researcher."""
    log = logging.getLogger("pypdf")
    before = log.level
    log.setLevel(logging.CRITICAL + 1)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            yield
    finally:
        log.setLevel(before)


def _segments(page) -> tuple[list[tuple[float, float, str, bool]], bool]:
    """Every text piece of a page as (effective font size, y, text, rotated), and whether the pass completed.

    The size is the font size scaled by the text matrix and the page transform:
    what a reader sees, in points.
    """
    segs: list[tuple[float, float, str, bool]] = []

    def visitor(text, cm, tm, font_dict, font_size):
        t = text.strip()
        if not t:
            return
        rotated = abs(tm[1]) > 1e-6 or abs(tm[2]) > 1e-6  # e.g. the arXiv margin stamp
        try:
            scale = math.hypot(tm[2], tm[3]) * math.hypot(cm[2], cm[3])
            size = float(font_size) * (scale if scale > 0 else 1.0)
            y = tm[5] * cm[3] + cm[5]
        except Exception:
            return
        segs.append((size, y, t, rotated))

    try:
        page.extract_text(visitor_text=visitor)
    except Exception:
        return segs, False
    return segs, True


def _title_from_segments(segs, ok: bool, height: float) -> str:
    """The bake-off's title: largest-font, non-rotated text in the top half of page 1."""
    if not ok:
        return ""
    top = [(round(size, 1), y, t) for size, y, t, rotated in segs if not rotated]
    top = [s for s in top if s[1] > height * 0.45 and not ARXIV_STAMP.search(s[2]) and len(s[2]) > 1]
    if not top:
        return ""
    maxsize = max(s[0] for s in top)
    parts = [s[2] for s in top if s[0] >= maxsize * 0.93]
    return re.sub(r"\s+", " ", " ".join(parts)).strip()[:300]


def _page_height(page) -> float:
    try:
        return float(page.mediabox.height)
    except Exception:
        return 792.0


def title_from_page(page) -> str:
    """Largest-font, non-rotated text in the top half of page 1."""
    segs, ok = _segments(page)
    return _title_from_segments(segs, ok, _page_height(page))


# ---------------------------------------------------------------------------
# Repairs to the title (not part of the bake-off; the verdict never depends on them)
# ---------------------------------------------------------------------------
# Lines a LaTeX template or a venue puts on page 1 or in the PDF's metadata. Kept small and specific.
_BOILERPLATE = re.compile(
    r"a template for the arxiv style"                                  # the arxiv-style template's own title
    r"|a preprint|preprint\.?(?:\s+(?:under review|work in progress)\.?)?"
    r"|(?:published|under review) as a (?:conference|workshop) paper at\b.*"
    r"|proceedings of\b.*", re.I)


def is_boilerplate_title(text: str | None) -> bool:
    """Is this line a template's or a venue's boilerplate ("Preprint. Under review."), never a title?"""
    return bool(_BOILERPLATE.fullmatch((text or "").strip()))


_FULL_SIZE = 0.93            # the bake-off's own cut: text within 7% of the largest size is the title's
SMALL_CAPS_MIN = 0.6         # small capitals are set at about 0.7 to 0.85 of the capitals' size
_SAME_LINE_PT = 1.0          # pieces whose heights differ by less than this sit on one line
_TITLE_LINES_MAX = 4         # a title in the largest size on more lines than this is body text
_LONE_CAPITAL = re.compile(r"(?:^|[^\w])[A-Z]$")


def small_caps_title(segs, ok: bool, height: float, text1: str) -> str:
    """The whole title, in the case of its source, when page 1 sets it in small capitals; else "".

    ICLR-style titles are set in small capitals: each capital letter at full size,
    every other letter as a smaller capital. The bake-off's title keeps only the
    full-size pieces of two characters or more, so "Self-RAG: Learning to Retrieve,
    Generate, ..." came out as ": L , G -R". Small capitals are known by smaller
    pieces, all in capitals, on the title's own lines. The title is then every piece
    on those lines: a full-size letter stays a capital, a small capital becomes
    lower case. The spaces are taken from the page text, where pypdf places the
    pieces by their positions; when the page text does not hold exactly those pieces,
    they are joined by rule (`_joined_by_rule`).
    """
    pieces, full = _title_line_pieces(segs, ok, height)
    small = [t for size, _y, t in pieces if size < full * _FULL_SIZE]
    letters = [ch for t in small for ch in t if ch.isalpha()]
    if len(letters) < 3 or not all(ch.isupper() for ch in letters):
        return ""
    cased = [(t if size >= full * _FULL_SIZE else t.lower(), size >= full * _FULL_SIZE, y) for size, y, t in pieces]
    title = _spaced_as_on_page(cased, text1) or _joined_by_rule(cased)
    return re.sub(r"\s+", " ", title).strip()[:300]


def _title_line_pieces(segs, ok: bool, height: float) -> tuple[list[tuple[float, float, str]], float]:
    """(every piece of text on the lines of the largest-font title, in page order; that font size)."""
    if not ok:
        return [], 0.0
    top = [(round(size, 1), y, t) for size, y, t, rotated in segs
           if not rotated and y > height * 0.45 and not ARXIV_STAMP.search(t)]
    sized = [s for s in top if len(s[2]) > 1]
    if not sized:
        return [], 0.0
    full = max(s[0] for s in sized)
    lines: list[float] = []
    for y in sorted(y for size, y, _t in top if size >= full * _FULL_SIZE):
        if not lines or y - lines[-1] >= _SAME_LINE_PT:
            lines.append(y)
    if len(lines) > _TITLE_LINES_MAX:               # the largest size is body text here, not a title
        return [], 0.0

    def on_a_title_line(y: float) -> bool:
        i = bisect.bisect_left(lines, y)
        return any(abs(lines[k] - y) < _SAME_LINE_PT for k in (i - 1, i) if 0 <= k < len(lines))
    return [s for s in top if s[0] >= full * SMALL_CAPS_MIN and on_a_title_line(s[1])], full


def _spaced_as_on_page(cased: list[tuple[str, bool, float]], text1: str) -> str:
    """The pieces' letters, with the spaces and punctuation of the page-text lines that hold exactly them."""
    chars = [ch for t, _full, _y in cased for ch in t if ch.isalnum()]
    key = "".join(chars).casefold()
    lines = text1.splitlines()[:60]
    for i in range(len(lines)):
        seen = ""
        for j in range(i, len(lines)):
            seen += "".join(ch for ch in lines[j] if ch.isalnum()).casefold()
            if seen == key:
                return _recase(" ".join(lines[i:j + 1]), chars)
            if not key.startswith(seen):
                break
    return ""


def _recase(text: str, chars: list[str]) -> str:
    out, k = [], 0
    for ch in text:
        if ch.isalnum():
            if k >= len(chars) or chars[k].casefold() != ch.casefold():
                return ""
            ch, k = chars[k], k + 1
        out.append(ch)
    return "".join(out) if k == len(chars) else ""


def _joined_by_rule(cased: list[tuple[str, bool, float]]) -> str:
    """The pieces joined without the page text: a lone capital joins the small capitals after it
    ("S" + "elf"), as does an acronym's plural ("LM" + "s"); no space goes before punctuation, after
    an opening bracket or around a hyphen; anything else is a word boundary."""
    out = ""
    prev: tuple[str, bool, float] | None = None
    for t, full, y in cased:
        if prev is not None:
            pt, pfull, py = prev
            same_line = abs(py - y) < _SAME_LINE_PT
            one_word = same_line and pfull and not full and t[:1].isalpha() and \
                (_LONE_CAPITAL.search(pt) is not None or (t == "s" and pt[-1:].isupper()))
            tight = same_line and (t[:1] in ",.;:!?)]-" or pt[-1:] in "([-")
            out += "" if one_word or tight else " "
        out += t
        prev = (t, full, y)
    return out


def _has_tiny_text(segs) -> bool:
    letters = sum(sum(ch.isalpha() for ch in t) for size, _y, t, _rot in segs if abs(size) < TINY_PT)
    return letters >= TINY_MIN_LETTERS


_INT_LINE = re.compile(r"\d{1,4}(?:\s+\d{1,4})*")
_INT_PREFIX = re.compile(r"(\d{1,4})\s+\D")


def _longest_run(nums: list[int]) -> int:
    best = run = 1 if nums else 0
    for a, b in zip(nums, nums[1:]):
        run = run + 1 if b == a + 1 else 1
        best = max(best, run)
    return best


def has_margin_line_numbers(text: str) -> bool:
    """Review drafts number every line in the margin: many lines that are only a small, rising integer."""
    alone: list[int] = []
    leading: list[int] = []
    for line in text.splitlines():
        s = line.strip()
        if _INT_LINE.fullmatch(s):
            alone.extend(int(x) for x in s.split())
        else:
            m = _INT_PREFIX.match(s)
            if m:
                leading.append(int(m.group(1)))
    return _longest_run(alone) >= 10 or _longest_run(leading) >= 20


def _squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


_HEADING_AFTER_FRONT = re.compile(r"^(?:(?:1|I)\.?\s+)?Introduction\b|^Keywords?\b|^Index Terms\b|^CCS Concepts\b", re.I)


def author_lines_from_page(text1: str, title: str, limit: int = AUTHOR_LINES_MAX) -> list[str]:
    """The lines between the title and the abstract on page 1, as they are (at most `limit`).

    The title is found as the block of lines whose text makes up the largest-font
    title. When it cannot be found (a metadata title, odd spacing) the lines from
    the top of the page are returned, so a name on the page is not lost; the
    caller treats them as raw text, not as a clean author list.
    """
    raw = text1.splitlines(keepends=True)
    lines = [ln.rstrip("\r\n") for ln in raw]
    head = min(len(lines), 60)
    keys = [_squash(ln) for ln in lines[:head]]
    tkey = _squash(title)
    start, best = 0, 0
    if tkey:
        for i, k in enumerate(keys):
            if len(k) < 4 or k not in tkey:
                continue
            joined, j = k, i + 1
            while j < head and (not keys[j] or joined + keys[j] in tkey):
                joined += keys[j]
                j += 1
            if len(joined) > best:
                best, start = len(joined), j
    # The abstract heading is looked for after the title, so a title that says "Abstract ..." is not taken for it.
    offsets = [0]
    for ln in raw:
        offsets.append(offsets[-1] + len(ln))
    m = ABS_START.search(text1, offsets[start])
    end = max(bisect.bisect_right(offsets, m.start()) - 1, start) if m else min(len(lines), start + 40)
    out: list[str] = []
    for ln in lines[start:end]:
        s = ln.strip()
        if not s or ARXIV_STAMP.search(s) or is_boilerplate_title(s):
            continue
        if not m and _HEADING_AFTER_FRONT.match(s):
            break
        out.append(s[:_LINE_MAX])
        if len(out) >= limit:
            break
    return out


def _open_failure(exc: Exception) -> str:
    kind = type(exc).__name__
    if kind in ("FileNotDecryptedError", "WrongPasswordError"):
        return "it is password-protected"
    if kind == "DependencyError":
        return "it is encrypted in a way this install cannot read"
    if kind == "EmptyFileError":
        return "the file is empty"
    return f"it is not a readable PDF ({kind})"


def probe_pdf(path: Path | str, candidate: Candidate | None = None) -> Probe:
    """Open one PDF once and report: verdict, reasons, IDs, title, author lines, flags and page texts.

    Never raises: a corrupt, empty, encrypted or vanished file is "unreadable"
    with a reason. The file is opened read-only and read once; it is never
    written, so its size and modification time are untouched.

    `verdict` is the frozen paper rule (see the module docstring) and nothing
    else. Short of a paper:
      "not-paper"  outside 4-120 pages, or no abstract, no references and no ID;
      "personal"   page 1 reads like a personal document (no text is kept);
      "unsure"     borderline: one signal without the other, or page 1 almost empty;
      "unreadable" pypdf could not open it or read the first two pages.

    `pages`, `ids`, `title`, `author_lines` and `flags` are filled for "paper"
    and "unsure" only. Pass a `candidate` whose `name_verdict` is "paper" (the
    researcher accepted the file) to have them filled whatever the verdict; the
    verdict itself does not change. The result is a `ScanProbe` (a `Probe` that
    also carries `producer` and `creator`); `effective_verdict` applies the rules.
    """
    with _quiet_pypdf():
        try:
            return _probe(path, candidate)
        except Exception as exc:  # the last line of defence: one odd file must not stop an ingest
            p = _fwd(os.path.abspath(os.fspath(path)))
            return ScanProbe(path=p, sha1="", size=0, mtime_ns=0, n_pages=0, verdict="unreadable",
                             reasons=[f"the scanner failed on it ({type(exc).__name__})"])


def _probe(path: Path | str, candidate: Candidate | None) -> Probe:
    from pypdf import PdfReader  # heavy import kept inside the handler

    path = _fwd(os.path.abspath(os.fspath(path)))
    name = os.path.basename(path)
    arx, arxv = arxiv_from_name(name)
    acl = acl_from_name(name)
    full = candidate is not None and candidate.name_verdict == "paper"
    try:
        st = os.stat(path)
        with open(path, "rb") as fh:          # the one open
            data = fh.read()
    except (OSError, MemoryError) as exc:
        return ScanProbe(path=path, sha1="", size=0, mtime_ns=0, n_pages=0, verdict="unreadable",
                         reasons=[f"the file cannot be read ({type(exc).__name__})"])
    base = dict(path=path, sha1=hashlib.sha1(data).hexdigest(), size=st.st_size, mtime_ns=st.st_mtime_ns)
    try:
        reader = PdfReader(io.BytesIO(data))
        del data
        n = len(reader.pages)
    except Exception as exc:
        return ScanProbe(**base, n_pages=0, verdict="unreadable", reasons=[_open_failure(exc)])
    try:
        info = reader.metadata
        base["producer"] = str(info.producer or "").strip()[:200] if info else ""
        base["creator"] = str(info.creator or "").strip()[:200] if info else ""
    except Exception:
        pass

    in_range = MIN_PAGES <= n <= MAX_PAGES
    range_reason = f"{n} page{'s' if n != 1 else ''} (a paper here has {MIN_PAGES} to {MAX_PAGES})"
    if not in_range and not full:
        return ScanProbe(**base, n_pages=n, verdict="not-paper", reasons=[range_reason])
    try:
        t1 = (reader.pages[0].extract_text() or "") if n > 0 else ""
        t2 = (reader.pages[1].extract_text() or "") if n > 1 else ""
    except Exception as exc:
        return ScanProbe(**base, n_pages=n, verdict="unreadable",
                         reasons=[f"the text of its first pages cannot be read ({type(exc).__name__})"])

    # -- the frozen rule, in the bake-off's order -----------------------------------
    verdict: str | None = None
    reasons: list[str] = []
    flags: list[str] = []
    if not in_range:
        verdict, reasons = "not-paper", [range_reason]
    elif len(t1.strip()) < MIN_PAGE1_CHARS:
        verdict = "unsure"
        if len(t1.strip()) < _SCAN_PAGE_CHARS and len(t2.strip()) < _SCAN_PAGE_CHARS:
            flags.append(FLAG_NO_TEXT_LAYER)
            reasons = ["its first pages have no text (a scan?)"]
        else:
            reasons = ["page 1 has almost no text (a cover page or a scan?)"]
    elif PERSONAL_TEXT.search(t1[:4000]):
        verdict, reasons = "personal", ["page 1 reads like a personal document"]
    if verdict == "personal" and not full:
        return ScanProbe(**base, n_pages=n, verdict="personal", reasons=reasons)

    pages = [t1, t2][:n]
    has_refs = False
    for i in range(2, n):
        try:
            tx = reader.pages[i].extract_text() or ""
        except Exception:
            tx = ""
        pages.append(tx)
        if not has_refs and REFS.search(tx):
            has_refs = True
    has_abs = bool(ABS_START.search(t1 + t2))
    stamp = ARXIV_STAMP.search(t1)
    has_id = bool(has_abs or arx or acl or stamp)
    if verdict is None:
        if has_refs and has_id:
            verdict, reasons = "paper", ["abstract/ID and a references section"]
        elif has_refs:
            verdict, reasons = "unsure", ["it has a references section, but no abstract, arXiv stamp or known ID "
                                          "on its first two pages"]
        elif has_id:
            what = "an abstract" if has_abs else "an arXiv or ACL ID"
            verdict, reasons = "unsure", [f"it has {what}, but no references section after page 2"]
        else:
            verdict, reasons = "not-paper", ["no abstract, no references section and no arXiv or ACL ID"]
    if verdict == "not-paper" and not full:
        return ScanProbe(**base, n_pages=n, verdict=verdict, reasons=reasons)

    # -- details: IDs and title exactly as the bake-off; the rest is ours ----------------
    doi = DOI.search(t1)
    page1 = reader.pages[0] if n > 0 else None
    segs1, ok1 = _segments(page1) if page1 is not None else ([], False)
    height1 = _page_height(page1) if page1 is not None else 0.0
    title = _title_from_segments(segs1, ok1, height1) if page1 is not None else ""
    source = "pdf-largest-font"
    whole = small_caps_title(segs1, ok1, height1, t1) if page1 is not None else ""
    if whole:
        title, source = whole, "pdf-small-caps"
    if is_boilerplate_title(title):
        title = ""
    font_title = title
    meta_title = ""
    try:
        meta_title = ((reader.metadata.title or "") if reader.metadata else "").strip()[:300]
    except Exception:
        pass
    if len(title) < 15 and len(meta_title) >= 15 and not is_boilerplate_title(meta_title):
        title, source = meta_title, "pdf-metadata"
    arxiv_id = arx or (stamp.group(1) if stamp else None)
    ids = Ids(doi=doi.group(1).rstrip(".,;)") if doi else None, arxiv=arxiv_id, acl=acl)
    version = arxv
    if not version and stamp and stamp.group(1) == arxiv_id:
        version = stamp.group(2)

    segs2, _ok2 = _segments(reader.pages[1]) if n > 1 else ([], False)
    if _has_tiny_text(segs1) or _has_tiny_text(segs2):
        flags.append(FLAG_TINY_TEXT)
    if has_margin_line_numbers(t1) or has_margin_line_numbers(t2):
        flags.append(FLAG_LINE_NUMBERS)
    return ScanProbe(**base, n_pages=n, verdict=verdict, reasons=reasons, ids=ids, arxiv_version=version,
                     title=title, title_source=source, meta_title=meta_title,
                     author_lines=author_lines_from_page(t1, font_title), pages=pages, flags=flags)


def effective_verdict(probe: Probe, rules: dict | None = None, candidate: Candidate | None = None
                      ) -> tuple[str, str]:
    """(verdict, reason) once the researcher's rules are applied to a probe.

    The probe's own verdict is the frozen paper rule and is left alone; this is
    what an ingest acts on. In order: an unreadable file stays unreadable; a file
    the researcher accepted (`treat_as_paper` by path or sha1, or a candidate
    whose name_verdict is "paper") is a paper; a file the researcher rejected
    (`treat_as_not_paper`) is not a paper, unless it reads as personal, which it
    stays; a paper or unsure file made by a producer the researcher skips is not
    a paper; otherwise the probe's verdict.

    When this says "paper" for a probe whose `pages` is None (it was accepted by
    sha1 after a not-paper or personal verdict), probe it again with a candidate
    whose name_verdict is "paper" to get the text.
    """
    compiled = Rules.of(rules)
    first = probe.reasons[0] if probe.reasons else ""
    if probe.verdict == "unreadable":
        return "unreadable", first
    if (candidate is not None and candidate.name_verdict == "paper") or \
            compiled.accepts(path=probe.path, sha1=probe.sha1):
        return "paper", "the researcher accepted this file (treat_as_paper)"
    if probe.verdict != "personal" and compiled.rejects(path=probe.path, sha1=probe.sha1):
        return "not-paper", "the researcher said this file is not a paper (treat_as_not_paper)"
    if probe.verdict in ("paper", "unsure"):
        pat = compiled.producer_match(getattr(probe, "producer", ""), getattr(probe, "creator", ""))
        if pat:
            return "not-paper", f"made by a producer the researcher skips ({pat})"
    return probe.verdict, first
