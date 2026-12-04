"""The folder scanner. WORKSTREAM B owns this file.

Local signals only: nothing here touches the network. `probe_pdf` is THE ONLY
place in the package that opens a PDF. The paper-or-not rule and the title and
ID extraction are ported from the 2026-12-01 bake-off (scan_papers.py), so the
library reproduces the corpus the retrieval numbers were measured on.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from pathlib import Path
from typing import Iterator

from .contracts import MAX_PAGES, MIN_PAGE1_CHARS, MIN_PAGES
from .model import Candidate, Ids, Probe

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
    m = ACL_ID.match(os.path.splitext(name)[0])
    return m.group(1).lower() if m else None


def iter_candidates(roots: list[Path], rules: dict | None = None) -> Iterator[Candidate]:
    """Walk the roots and yield every PDF, from names and stat only. Opens nothing.

    A name that looks personal (and carries no arXiv or ACL ID) gets
    name_verdict "personal" so the caller can skip it without opening it.
    """
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(str(root)):
            dirnames[:] = sorted(d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith("."))
            for fn in sorted(filenames):
                if not fn.lower().endswith(".pdf"):
                    continue
                path = os.path.join(dirpath, fn)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                arx, arxv = arxiv_from_name(fn)
                acl = acl_from_name(fn)
                verdict = "personal" if (not arx and not acl and looks_personal_name(fn)) else None
                yield Candidate(path=path.replace("\\", "/"), name=fn, size=st.st_size, mtime_ns=st.st_mtime_ns,
                                name_verdict=verdict, arxiv_from_name=arx, arxiv_version_from_name=arxv,
                                acl_from_name=acl)


def title_from_page(page) -> str:
    """Largest-font, non-rotated text in the top half of page 1."""
    segs = []
    try:
        height = float(page.mediabox.height)
    except Exception:
        height = 792.0

    def visitor(text, cm, tm, font_dict, font_size):
        t = text.strip()
        if not t:
            return
        if abs(tm[1]) > 1e-6 or abs(tm[2]) > 1e-6:  # rotated (e.g. arXiv margin stamp)
            return
        try:
            scale = math.hypot(tm[2], tm[3]) * math.hypot(cm[2], cm[3])
            size = float(font_size) * (scale if scale > 0 else 1.0)
            y = tm[5] * cm[3] + cm[5]
        except Exception:
            return
        segs.append((round(size, 1), y, t))

    try:
        page.extract_text(visitor_text=visitor)
    except Exception:
        return ""
    top = [s for s in segs if s[1] > height * 0.45 and not ARXIV_STAMP.search(s[2]) and len(s[2]) > 1]
    if not top:
        return ""
    maxsize = max(s[0] for s in top)
    parts = [s[2] for s in top if s[0] >= maxsize * 0.93]
    return re.sub(r"\s+", " ", " ".join(parts)).strip()[:300]


def probe_pdf(path: Path | str, candidate: Candidate | None = None) -> Probe:
    """Open one PDF once and report: verdict, reasons, IDs, title and page texts."""
    from pypdf import PdfReader  # heavy import kept inside the handler

    path = str(path).replace("\\", "/")
    name = os.path.basename(path)
    arx, arxv = arxiv_from_name(name)
    acl = acl_from_name(name)
    try:
        st = os.stat(path)
        with open(path, "rb") as fh:
            data = fh.read()
        sha1 = hashlib.sha1(data).hexdigest()
    except OSError as exc:
        return Probe(path=path, sha1="", size=0, mtime_ns=0, n_pages=0, verdict="unreadable",
                     reasons=[f"cannot read file: {type(exc).__name__}"])
    base = dict(path=path, sha1=sha1, size=st.st_size, mtime_ns=st.st_mtime_ns)
    try:
        reader = PdfReader(path)
        n = len(reader.pages)
    except Exception as exc:
        return Probe(**base, n_pages=0, verdict="unreadable", reasons=[f"pypdf cannot open it: {type(exc).__name__}"])
    if not (MIN_PAGES <= n <= MAX_PAGES):
        return Probe(**base, n_pages=n, verdict="not-paper", reasons=[f"{n} pages (papers have {MIN_PAGES}-{MAX_PAGES})"])
    try:
        t1 = reader.pages[0].extract_text() or ""
        t2 = reader.pages[1].extract_text() or ""
    except Exception as exc:
        return Probe(**base, n_pages=n, verdict="unreadable", reasons=[f"text extraction failed: {type(exc).__name__}"])
    if len(t1.strip()) < MIN_PAGE1_CHARS:
        return Probe(**base, n_pages=n, verdict="unsure", reasons=["page 1 has almost no text (a scan?)"])
    if PERSONAL_TEXT.search(t1[:4000]):
        return Probe(**base, n_pages=n, verdict="personal", reasons=["page 1 reads like a personal document"])
    pages = [t1, t2]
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
    is_paper = has_refs and (has_abs or arx or acl or stamp)
    reasons = []
    if not has_refs:
        reasons.append("no references section found")
    if not (has_abs or arx or acl or stamp):
        reasons.append("no abstract, arXiv stamp or known ID")
    if not is_paper:
        verdict = "unsure" if (has_refs or has_abs or stamp) else "not-paper"
        return Probe(**base, n_pages=n, verdict=verdict, reasons=reasons,
                     pages=pages if verdict == "unsure" else None)
    doi = DOI.search(t1)
    title = title_from_page(reader.pages[0])
    meta_title = ""
    try:
        meta_title = ((reader.metadata.title or "") if reader.metadata else "").strip()[:300]
    except Exception:
        pass
    source = "pdf-largest-font"
    if len(title) < 15 and len(meta_title) >= 15:
        title, source = meta_title, "pdf-metadata"
    ids = Ids(doi=doi.group(1).rstrip(".,;)") if doi else None,
              arxiv=arx or (stamp.group(1) if stamp else None), acl=acl)
    version = arxv or (stamp.group(2) if stamp else None)
    return Probe(**base, n_pages=n, verdict="paper", reasons=["abstract/ID and a references section"],
                 ids=ids, arxiv_version=version, title=title, title_source=source, meta_title=meta_title,
                 pages=pages)
