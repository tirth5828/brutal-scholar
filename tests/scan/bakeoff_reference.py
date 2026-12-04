"""The 2026-12-01 bake-off's scanner (research_notes/wayfinder/bakeoff/scan_papers.py), kept as the
reference the product's paper rule is checked against. DO NOT "FIX" THIS FILE.

The constants, `title_from_page` and the body of the walk are copied unchanged.
The only edits: records are returned in a list instead of written to a file, the
abstract and intro fields (not the scanner's business) are left out, and the
`--limit` option is gone. The retrieval numbers the product promises were
measured on the corpus this code selected.
"""
from __future__ import annotations

import hashlib
import math
import os
import re

from pypdf import PdfReader

SKIP_DIRS = {"figures", "figure", "figs", "results", "poster", "posters", "resume",
             "resumes", "tailored", "brain", ".git", "node_modules", "__pycache__"}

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


def name_tokens(name: str) -> set[str]:
    stem = os.path.splitext(name)[0].lower()
    return set(t for t in re.split(r"[^a-z0-9é\-]+|[\-_]", stem) if t)


def looks_personal_name(name: str) -> bool:
    toks = name_tokens(name)
    return bool(toks & PERSONAL_TOKENS)


def arxiv_from_name(name: str) -> str | None:
    stem = os.path.splitext(name)[0]
    m = re.match(r"(?:arxiv[_\-. ]?)?(\d{4}\.\d{4,5})(v\d+)?(?![\d.])", stem, re.I)
    return m.group(1) if m else None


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
    top = [s for s in segs if s[1] > height * 0.45 and not ARXIV_STAMP.search(s[2])
           and len(s[2]) > 1]
    if not top:
        return ""
    maxsize = max(s[0] for s in top)
    parts = [s[2] for s in top if s[0] >= maxsize * 0.93]
    title = re.sub(r"\s+", " ", " ".join(parts)).strip()
    return title[:300]


def scan(roots: list[str]) -> tuple[list[dict], dict]:
    counts = {"pdf": 0, "skip_dir": 0, "skip_name": 0, "unreadable": 0,
              "pages": 0, "no_text": 0, "skip_text": 0, "not_paper": 0,
              "paper": 0, "dup": 0}
    seen: set[str] = set()
    records: list[dict] = []
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS
                           and not d.startswith(".")]
            for fn in sorted(filenames):
                if not fn.lower().endswith(".pdf"):
                    continue
                counts["pdf"] += 1
                path = os.path.join(dirpath, fn)
                arx = arxiv_from_name(fn)
                acl = ACL_ID.match(os.path.splitext(fn)[0])
                if not arx and not acl and looks_personal_name(fn):
                    counts["skip_name"] += 1
                    continue
                try:
                    with open(path, "rb") as fh:
                        data = fh.read()
                    h = hashlib.sha1(data).hexdigest()[:16]
                    if h in seen:
                        counts["dup"] += 1
                        continue
                    reader = PdfReader(path)
                    n = len(reader.pages)
                except Exception:
                    counts["unreadable"] += 1
                    continue
                if not (4 <= n <= 120):
                    counts["pages"] += 1
                    continue
                try:
                    t1 = reader.pages[0].extract_text() or ""
                    t2 = reader.pages[1].extract_text() or ""
                except Exception:
                    counts["unreadable"] += 1
                    continue
                if len(t1.strip()) < 200:
                    counts["no_text"] += 1
                    continue
                if PERSONAL_TEXT.search(t1[:4000]):
                    counts["skip_text"] += 1
                    continue
                has_abs = bool(ABS_START.search(t1 + t2))
                # A references section anywhere after page 2 (ML papers often put
                # long appendices after it), stopping at the first hit.
                has_refs = False
                for i in range(2, n):
                    try:
                        tx = reader.pages[i].extract_text() or ""
                    except Exception:
                        continue
                    if REFS.search(tx):
                        has_refs = True
                        break
                stamp = ARXIV_STAMP.search(t1)
                if not (has_refs and (has_abs or arx or acl or stamp)):
                    counts["not_paper"] += 1
                    continue
                seen.add(h)
                arxiv_id = arx or (stamp.group(1) if stamp else None)
                doi = DOI.search(t1)
                title = title_from_page(reader.pages[0])
                meta_title = ""
                try:
                    meta_title = (reader.metadata.title or "") if reader.metadata else ""
                except Exception:
                    pass
                rec = {
                    "hash": h, "path": path, "file": fn,
                    "arxiv_id": arxiv_id,
                    "acl_id": acl.group(1) if acl else None,
                    "doi": doi.group(1).rstrip(".,;)") if doi else None,
                    "pages": n, "title": title, "meta_title": meta_title.strip()[:300],
                }
                records.append(rec)
                counts["paper"] += 1
    return records, counts


def final_title(rec: dict) -> tuple[str, str]:
    """The title the corpus was built with (add_bib_titles.py): the metadata title replaces a
    largest-font title shorter than 15 characters."""
    if len(rec.get("title") or "") < 15 and len(rec.get("meta_title") or "") >= 15:
        return rec["meta_title"], "pdf-metadata"
    return rec["title"], "pdf-largest-font"
