"""Text: page markdown, the paper's front, and chunks. WORKSTREAM D owns this file.

`front()` is ported from the bake-off (scan_papers.extract_fields): it reads the
first two pages of pypdf text. The retrieval numbers depend on it, so its
behaviour on pypdf text is frozen by golden tests.
"""
from __future__ import annotations

import re

from .contracts import ABSTRACT_MAX, CHUNK_SIZE, INTRO_MAX, PAGE_MARK
from .model import Chunk, Front

_PAGE_SPLIT = re.compile(r"<!-- page (\d+) -->\n?")

ABS_START = re.compile(r"\bA\s?B\s?S\s?T\s?R\s?A\s?C\s?T\b|\bAbstract\b", re.I)
ABS_END = re.compile(
    r"\n\s*(?:1|I)\.?\s+Introduction|\n\s*Introduction\s*\n|\bINTRODUCTION\b|"
    r"\bKeywords?\s*[:\-—]|\bIndex Terms\b|\bCCS Concepts\b|\n\s*1\s+Introduction",
)
INTRO_START = re.compile(r"(?:^|\n)\s*(?:1|I)?\.?\s*(?:Introduction|INTRODUCTION)\b")
INTRO_END = re.compile(r"\n\s*(?:2|II)\.?\s+[A-Z][A-Za-z ]{2,40}\n")


def pages_to_markdown(pages: list[str]) -> str:
    """Join page texts with a page mark before each page."""
    return "".join(PAGE_MARK.format(n=i + 1) + "\n" + (t or "").rstrip("\n") + "\n\n" for i, t in enumerate(pages))


def split_pages(markdown: str) -> list[str]:
    """Inverse of pages_to_markdown. Text with no page marks is returned as one page."""
    parts = _PAGE_SPLIT.split(markdown)
    if len(parts) == 1:
        return [markdown]
    # parts = [before, n1, text1, n2, text2, ...]
    return [parts[i + 1].rstrip("\n") for i in range(1, len(parts) - 1, 2)]


def _clean(t: str) -> str:
    t = t.replace("\u00ad", "")
    t = re.sub(r"-\n(?=[a-z])", "", t)
    return re.sub(r"\s+", " ", t).strip()


def extract_fields(text1: str, text2: str) -> tuple[str, str]:
    """(abstract, intro) from the text of pages 1 and 2. Ported verbatim from the bake-off."""
    both = text1 + "\n" + text2
    abstract = ""
    m = ABS_START.search(both)
    if m:
        rest = both[m.end():]
        e = ABS_END.search(rest)
        abstract = rest[: e.start()] if e and e.start() > 200 else rest[:2000]
        abstract = _clean(abstract)[:ABSTRACT_MAX]
    intro = ""
    m2 = INTRO_START.search(both, m.end() if m else 0)
    if m2:
        rest = both[m2.end():]
        e = INTRO_END.search(rest)
        intro = _clean(rest[: e.start()] if e and e.start() > 500 else rest)[:INTRO_MAX]
    return abstract, intro


def front(markdown: str) -> Front:
    pages = split_pages(markdown)
    t1 = pages[0] if pages else ""
    t2 = pages[1] if len(pages) > 1 else ""
    abstract, intro = extract_fields(t1, t2)
    return Front(abstract=abstract, intro=intro)


def chunk(markdown: str, size: int = CHUNK_SIZE) -> list[Chunk]:
    """Section-aware chunks with page anchors for full-text passages (tier 2). Workstream D builds this."""
    out: list[Chunk] = []
    ord_ = 0
    for page_no, text in enumerate(split_pages(markdown), start=1):
        text = _clean(text)
        for i in range(0, len(text), size):
            piece = text[i:i + size]
            if len(piece) > 200:
                out.append(Chunk(text=piece, ord=ord_, page=page_no))
                ord_ += 1
    return out
