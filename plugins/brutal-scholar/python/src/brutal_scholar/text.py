"""Text: page markdown, the paper's front, and chunks. WORKSTREAM D owns this file.

Three things live here, all pure (no I/O, no PDF, no network):

* The page format. `pages_to_markdown` writes one page mark before each page's
  text and `split_pages` reads it back EXACTLY, trailing newlines included. A
  literal page mark inside a page's text is escaped, so it can never split a page.
* The front. `front()` on page-marked (pypdf) markdown is the bake-off's
  `extract_fields` applied to pages 1 and 2. The retrieval numbers were measured
  on that text, so it is frozen by golden tests: do not change `extract_fields`,
  its regexes or its caps. Markdown without page marks (arXiv HTML, later
  Docling) takes a heading-based path with the same caps and the same `_clean`.
* The chunks. `chunk()` cuts the full text into section-aware, page-anchored
  passages for tier 2. Margin line numbers of review drafts are removed there
  (`strip_line_numbers`, `clean_pages`), never in `front()`.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_right
from dataclasses import dataclass, field

from .contracts import ABSTRACT_MAX, CHUNK_MIN_CHARS, CHUNK_SIZE, INTRO_MAX, PAGE_MARK
from .model import Chunk, Front

# --------------------------------------------------------------------------- pages
_MARK_HEAD = PAGE_MARK.split("{n}")[0].rstrip()                      # "<!-- page"
_PAGE_SPLIT = re.compile(re.escape(PAGE_MARK).replace(r"\{n\}", r"(\d+)") + r"\n?")
# A literal mark head in page text gets one backslash after its first character
# ("<\!-- page"); text that already has backslashes there gets one more, so the
# escape is reversible for every input.
_ESCAPE = re.compile(re.escape(_MARK_HEAD[0]) + r"(\\*)" + re.escape(_MARK_HEAD[1:]))
_UNESCAPE = re.compile(re.escape(_MARK_HEAD[0]) + r"\\(\\*)" + re.escape(_MARK_HEAD[1:]))


def escape_page_marks(text: str) -> str:
    """Neutralise anything in `text` that could be read as a page mark. Reversible."""
    return _ESCAPE.sub(lambda m: _MARK_HEAD[0] + m.group(1) + "\\" + _MARK_HEAD[1:], text)


def unescape_page_marks(text: str) -> str:
    return _UNESCAPE.sub(lambda m: _MARK_HEAD[0] + m.group(1) + _MARK_HEAD[1:], text)


def has_page_marks(markdown: str) -> bool:
    return bool(markdown) and _PAGE_SPLIT.search(markdown) is not None


def pages_to_markdown(pages: list[str]) -> str:
    """Join page texts with a page mark before each page. `split_pages` is the exact inverse."""
    return "".join(PAGE_MARK.format(n=i + 1) + "\n" + escape_page_marks(t or "") + "\n\n"
                   for i, t in enumerate(pages))


def _drop_separator(text: str) -> str:
    """Remove the blank line `pages_to_markdown` writes after a page (at most two newlines)."""
    for _ in range(2):
        if text.endswith("\n"):
            text = text[:-1]
    return text


def split_pages(markdown: str) -> list[str]:
    """Inverse of pages_to_markdown. Text with no page marks is returned as one page."""
    if not markdown:
        return []
    parts = _PAGE_SPLIT.split(markdown)
    if len(parts) == 1:
        return [markdown]
    # parts = [before, n1, text1, n2, text2, ...]
    return [unescape_page_marks(_drop_separator(parts[i + 1])) for i in range(1, len(parts) - 1, 2)]


# --------------------------------------------------------------------------- the front
# FROZEN: the five names below are the bake-off recipe (scan_papers.py). Golden tests lock them.
ABS_START = re.compile(r"\bA\s?B\s?S\s?T\s?R\s?A\s?C\s?T\b|\bAbstract\b", re.I)
ABS_END = re.compile(
    r"\n\s*(?:1|I)\.?\s+Introduction|\n\s*Introduction\s*\n|\bINTRODUCTION\b|"
    r"\bKeywords?\s*[:\-—]|\bIndex Terms\b|\bCCS Concepts\b|\n\s*1\s+Introduction",
)
INTRO_START = re.compile(r"(?:^|\n)\s*(?:1|I)?\.?\s*(?:Introduction|INTRODUCTION)\b")
INTRO_END = re.compile(r"\n\s*(?:2|II)\.?\s+[A-Z][A-Za-z ]{2,40}\n")


def _clean(t: str) -> str:
    t = t.replace("\N{SOFT HYPHEN}", "")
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


_MD_HEADING = re.compile(r"^(#{1,6})[ \t]+(\S.*?)[ \t]*$", re.M)
_NUMBERING = re.compile(r"^(?:(\d{1,2})((?:\.\d{1,2})*)|([IVX]{1,5}))\.?(?:[ \t]+|$)")
_INTRO_TITLE = re.compile(r"^(?:(?:\d{1,2}|[IVX]{1,5})\.?[ \t]+)?Introduction\b", re.I)
_ABSTRACT_TITLE = re.compile(r"^Abstract\b[.:]?$", re.I)
_FIRST_NUMBERED = re.compile(r"^(?:1|I)\.?[ \t]+\S")


def _md_headings(markdown: str) -> list[tuple[int, int, int, str]]:
    """(start, end, level, title) of every ATX heading."""
    return [(m.start(), m.end(), len(m.group(1)), m.group(2).rstrip("#").rstrip() or m.group(2))
            for m in _MD_HEADING.finditer(markdown)]


def _section_body(markdown: str, heads: list[tuple[int, int, int, str]], k: int, *, whole: bool) -> str:
    """The text under heading k. With `whole`, its subsections belong to it."""
    _, end, level, title = heads[k]
    num = _NUMBERING.match(title)
    major = num.group(1) if num and num.group(1) else None
    stop = len(markdown)
    for start, _, lvl, ttl in heads[k + 1:]:
        if not whole:
            stop = start
            break
        if lvl > level:
            continue
        if major and re.match(rf"^{major}\.\d", ttl):      # "1.1 ..." printed at the level of "1 ..."
            continue
        stop = start
        break
    body = _MD_HEADING.sub(lambda m: m.group(2), markdown[end:stop])
    return _clean(body)


def _front_from_headings(markdown: str) -> Front:
    heads = _md_headings(markdown)
    abstract, intro = "", ""
    a = next((k for k, h in enumerate(heads) if _ABSTRACT_TITLE.match(h[3])), None)
    if a is not None:
        abstract = _section_body(markdown, heads, a, whole=False)[:ABSTRACT_MAX]
    after = (a + 1) if a is not None else 0
    i = next((k for k, h in enumerate(heads) if k >= after and _INTRO_TITLE.match(h[3])), None)
    if i is None:
        i = next((k for k, h in enumerate(heads) if k >= after and _FIRST_NUMBERED.match(h[3])), None)
    if i is None and a is not None and a + 1 < len(heads):
        i = a + 1                                           # no numbered section: the first one after the abstract
    if i is not None:
        intro = _section_body(markdown, heads, i, whole=True)[:INTRO_MAX]
    return Front(abstract=abstract, intro=intro)


def front(markdown: str) -> Front:
    """The abstract and the start of the introduction.

    Page-marked markdown (pypdf): exactly `extract_fields(page 1, page 2)`.
    Markdown with headings and no page marks: the text under the "Abstract"
    heading and the first numbered or "Introduction" section.
    """
    if not markdown:
        return Front()
    if has_page_marks(markdown):
        pages = split_pages(markdown)
        abstract, intro = extract_fields(pages[0] if pages else "", pages[1] if len(pages) > 1 else "")
        return Front(abstract=abstract, intro=intro)
    if _MD_HEADING.search(markdown):
        fr = _front_from_headings(markdown)
        if fr.abstract or fr.intro:
            return fr
    abstract, intro = extract_fields(markdown, "")
    return Front(abstract=abstract, intro=intro)


# --------------------------------------------------------------------------- margin line numbers
_INT_LINE = re.compile(r"^[ \t]*(\d{1,5})[ \t]*$")
LINE_NUMBER_MIN_RUN = 10          # a page "clearly has" line numbers from this many in a run
LINE_NUMBER_MIN_SHARE = 0.2       # ...when they are also this share of the page's non-empty lines
_LINE_NUMBER_RELAXED_RUN = 4      # for the short pages of a draft that is numbered throughout


def _numbered_rows(lines: list[str], min_run: int, min_share: float) -> set[int]:
    """Indexes of the lines that are margin line numbers: integer-only lines forming rising runs."""
    ints = [(i, int(m.group(1))) for i, ln in enumerate(lines) if (m := _INT_LINE.match(ln))]
    rows: set[int] = set()
    run: list[tuple[int, int]] = []

    def close() -> None:
        if len(run) >= min_run:
            ones = sum(1 for a, b in zip(run, run[1:]) if b[1] - a[1] == 1)
            if ones >= 0.8 * (len(run) - 1):
                rows.update(i for i, _ in run)

    for item in ints:
        if run and 1 <= item[1] - run[-1][1] <= 3:
            run.append(item)
        else:
            close()
            run = [item]
    close()
    if rows and len(rows) < min_share * sum(1 for ln in lines if ln.strip()):
        return set()
    return rows


def _strip_rows(lines: list[str], rows: set[int]) -> str:
    return "\n".join(ln for i, ln in enumerate(lines) if i not in rows)


def has_line_numbers(page_text: str) -> bool:
    """True when the page clearly carries margin line numbers (a review draft)."""
    return bool(page_text) and bool(_numbered_rows(page_text.split("\n"), LINE_NUMBER_MIN_RUN, LINE_NUMBER_MIN_SHARE))


def strip_line_numbers(page_text: str) -> str:
    """Remove margin line numbers from one page's text.

    pypdf emits them as lines holding only an integer (000, 001, ... or 412, 413, ...).
    They are removed only when the page clearly has them: at least
    LINE_NUMBER_MIN_RUN such lines in a run that rises by one. Integer-only lines
    outside such a run (table cells, a page number) stay. Any other page is
    returned unchanged.
    """
    if not page_text:
        return page_text
    lines = page_text.split("\n")
    rows = _numbered_rows(lines, LINE_NUMBER_MIN_RUN, LINE_NUMBER_MIN_SHARE)
    return _strip_rows(lines, rows) if rows else page_text


def clean_pages(pages: list[str]) -> list[str]:
    """`strip_line_numbers` on every page, for the full-text chunks (never for `front()`).

    When most pages of the document are clearly numbered, its short pages (a last
    page with a few lines) are held to a shorter run.
    """
    split = [(p or "").split("\n") for p in pages]
    strict = [_numbered_rows(ls, LINE_NUMBER_MIN_RUN, LINE_NUMBER_MIN_SHARE) for ls in split]
    with_text = sum(1 for p in pages if (p or "").strip())
    numbered_draft = with_text > 0 and 2 * sum(1 for r in strict if r) > with_text
    out = []
    for page, lines, rows in zip(pages, split, strict):
        if not rows and numbered_draft:
            rows = _numbered_rows(lines, _LINE_NUMBER_RELAXED_RUN, 0.0)
        out.append(_strip_rows(lines, rows) if rows else (page or ""))
    return out


# --------------------------------------------------------------------------- headings in plain text
_NUM_HEAD = re.compile(r"^(\d{1,2})((?:\.\d{1,2}){0,3})\.?[ \t]+(\S.*)$")
_ROMAN_HEAD = re.compile(r"^([IVX]{1,5})\.[ \t]+(\S.*)$")
_APPENDIX_HEAD = re.compile(r"^(?:Appendix|APPENDIX)(?:[ \t]+[A-Z])?(?:[.:]?[ \t]+\S.*)?$")
_APPENDIX_SUB = re.compile(r"^([A-H]\.\d{1,2})\.?[ \t]+(\S.*)$")
_AFFILIATION = re.compile(r"\b(?:Universit|Institut|Department|Dept\b|Laborator|College|Inc\b|Ltd\b|GmbH|Corp)|@", re.I)
_REF_TITLES = frozenset({"references", "reference", "bibliography", "literature cited", "references and notes",
                         "works cited", "references cited"})
_KNOWN_HEADINGS = _REF_TITLES | frozenset({
    "abstract", "introduction", "related work", "related works", "background", "preliminaries", "method",
    "methods", "methodology", "approach", "experiments", "experimental setup", "experimental results",
    "results", "evaluation", "analysis", "discussion", "conclusion", "conclusions", "future work",
    "conclusion and future work", "conclusions and future work", "limitations", "acknowledgements",
    "acknowledgments", "acknowledgement", "acknowledgment", "appendix", "ethics statement",
    "broader impact", "impact statement", "reproducibility statement", "supplementary material",
})
_FUNCTION_WORDS = frozenset(
    "a an the of and or in on to with for by is are was were be as at from that this which we our its "
    "their it into than but if when where while".split())
_ROMAN = {"I": 1, "V": 5, "X": 10}


def _roman(s: str) -> int:
    total = 0
    for ch, nxt in zip(s, s[1:] + " "):
        v = _ROMAN[ch]
        total += -v if _ROMAN.get(nxt, 0) > v else v
    return total


def _despace_caps(s: str) -> str:
    """Small caps come out of pypdf as "I NTRODUCTION", "R ELATED W ORK": close the gap."""
    words = s.split(" ")
    singles = sum(1 for w in words if len(w) == 1 and w.isupper())
    if singles and 2 * singles >= len(words):
        return re.sub(r"\b([A-Z]) (?=[A-Z]{2,}\b)", r"\1", s)
    return s


def _titleish(t: str) -> bool:
    if not (2 <= len(t) <= 80) or not t[0].isupper() or t[-1] in ".,;:":
        return False
    if re.search(r"[.!?;] ", t) or _AFFILIATION.search(t):
        return False
    words = t.split()
    if len(words) > 12 or words[-1].lower() in _FUNCTION_WORDS:
        return False
    return sum(ch.isalpha() for ch in t) >= 0.7 * len(t.replace(" ", ""))


def _caps_heading(t: str) -> bool:
    if len(t) > 60 or any(ch in t for ch in ".,;"):
        return False
    letters = [ch for ch in t if ch.isalpha()]
    if len(letters) < 4 or not all(ch.isupper() for ch in letters):
        return False
    if len(letters) < 0.8 * len(t.replace(" ", "")):
        return False
    words = t.split()
    return 2 <= len(words) <= 8 and all(len(w) >= 2 or w in ("A", "&") for w in words)


@dataclass
class _HeadState:
    top: int = 0          # the last accepted top-level section number

    def plausible(self, major: int, sub: bool) -> bool:
        if self.top == 0:
            return 1 <= major <= 3
        return self.top <= major <= self.top + (1 if sub else 4)


def _plain_heading(line: str, st: _HeadState) -> str | None:
    """The heading a line of plain (pypdf) text is, or None. Returns the heading as printed."""
    s = re.sub(r"\s+", " ", line).strip()
    if not (2 <= len(s) <= 90):
        return None
    m = _NUM_HEAD.match(s)
    if m:
        major, sub, title = int(m.group(1)), m.group(2), _despace_caps(m.group(3))
        if _titleish(title) and st.plausible(major, bool(sub)):
            if not sub:
                st.top = major
            return f"{m.group(1)}{sub} {title}"
        return None
    m = _ROMAN_HEAD.match(s)
    if m:
        value, title = _roman(m.group(1)), _despace_caps(m.group(2))
        if _titleish(title) and st.plausible(value, False):
            st.top = value
            return f"{m.group(1)}. {title}"
        return None
    m = _APPENDIX_SUB.match(s)
    if m:
        return s if _titleish(m.group(2)) else None
    t = _despace_caps(s)
    if _APPENDIX_HEAD.match(t) and t[-1] not in ".,;" and len(t.split()) <= 10:
        return t
    if t.rstrip(":").lower() in _KNOWN_HEADINGS and t[0].isupper():
        return t.rstrip(":")
    if _caps_heading(t):
        return t
    return None


def _is_reference_title(title: str) -> bool:
    t = re.sub(r"^(?:\d{1,2}(?:\.\d{1,2})*|[IVX]{1,5})\.?[ \t]+", "", title.strip())
    return re.sub(r"[^a-z ]", "", _despace_caps(t).lower()).strip() in _REF_TITLES


# --------------------------------------------------------------------------- chunks
_CLOSERS = "\"')\\]\N{RIGHT DOUBLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK}"
_OPENERS = "\"(\\[\N{LEFT DOUBLE QUOTATION MARK}\N{LEFT SINGLE QUOTATION MARK}"
_SENT_END = re.compile("[.!?][" + _CLOSERS + "]*" + r"\s+(?=[" + _OPENERS + "]?[A-Z0-9])")
_ABBREVIATIONS = frozenset(
    "al e.g i.e fig figs eq eqs eqn sec secs tab ref refs vs cf etc resp no vol pp dr prof mr ms mrs st approx "
    "ch def thm lem prop cor app inc ltd jr sr ed eds".split())
_LIST_ITEM = re.compile(r"^(?:[-*+]|\d{1,3}[.)])[ \t]+\S")
_HARD_CAP = 1.5


@dataclass
class _Unit:
    kind: str                 # "h" heading | "s" sentence | "b" block that is never split
    text: str
    page: int | None
    sep: str = "\n\n"         # what joins it to the unit before it inside a chunk
    para: int = -1
    equation: bool = False


@dataclass
class _Open:
    page: int | None
    section: str | None = None
    parts: list[str] = field(default_factory=list)
    length: int = 0
    has_body: bool = False
    first_sep: str = "\n\n"
    relabel: bool = False     # a few words carried over a heading: the section is the one that follows

    def add(self, u: _Unit) -> None:
        if self.parts:
            self.parts.append(u.sep)
            self.length += len(u.sep)
        else:
            self.first_sep = u.sep
        self.parts.append(u.text)
        self.length += len(u.text)
        if u.kind != "h":
            self.has_body = True


def _sentences(text: str) -> list[tuple[int, str]]:
    """(offset, sentence) pairs. A missed boundary only makes a longer sentence, so the rules lean cautious."""
    dollars = [m.start() for m in re.finditer(r"(?<!\\)\$", text)]
    out, start = [], 0
    for m in _SENT_END.finditer(text):
        if text[m.start()] == ".":
            word = re.search(r"([A-Za-z.]+)$", text[start:m.start()])
            w = word.group(1).lower() if word else ""
            if w in _ABBREVIATIONS or len(w) == 1 or "." in w:      # "et al.", an initial, "U.S."
                continue
        if bisect_right(dollars, m.start()) % 2:          # inside inline math
            continue
        out.append((start, text[start:m.end()].rstrip()))
        start = m.end()
    if text[start:].strip():
        out.append((start, text[start:].rstrip()))
    return out


def _hard_split(text: str, size: int) -> list[str]:
    """Cut an over-long sentence into balanced pieces of at most `size` characters, at spaces."""
    pieces, rest = [], text
    while len(rest) > size:
        target = math.ceil(len(rest) / math.ceil(len(rest) / size))
        cut = rest.rfind(" ", 0, target + 1)
        if cut <= 0 or cut < target // 2:
            cut = target
        pieces.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        pieces.append(rest)
    return pieces


def _join_lines(lines: list[tuple[int | None, str]]) -> tuple[str, list[int], list[int | None]]:
    """One paragraph from wrapped lines (hyphenation undone), with the offset and page of each line."""
    buf, starts, pages = "", [], []
    for page, raw in lines:
        s = re.sub(r"\s+", " ", raw.replace("\N{SOFT HYPHEN}", "")).strip()
        if not s:
            continue
        if buf:
            if buf.endswith("-") and "a" <= s[0] <= "z":
                buf = buf[:-1]
            else:
                buf += " "
        starts.append(len(buf))
        pages.append(page)
        buf += s
    return buf, starts, pages


def _running_key(line: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", line.strip()))


def _page_lines(pages: list[str]) -> list[tuple[int | None, str]]:
    """(page, line) for every line, without running heads and page numbers.

    A running line is the first or last line of a page that repeats, digits
    ignored, on at least three pages and on at least 30% of them. Only those
    edge lines are removed, never a matching line inside a page.
    """
    per_page = [text.strip("\n").split("\n") for text in pages]
    edges: list[list[int]] = []
    seen: dict[str, int] = {}
    for ls in per_page:
        filled = [i for i, ln in enumerate(ls) if ln.strip()]
        edge = [i for i in sorted({filled[0], filled[-1]}) if len(ls[i].strip()) <= 100] if filled else []
        edges.append(edge)
        for key in sorted({_running_key(ls[i]) for i in edge}):
            seen[key] = seen.get(key, 0) + 1
    need = max(3, math.ceil(0.3 * len(pages)))
    running = {key for key, n in seen.items() if n >= need}
    out: list[tuple[int | None, str]] = []
    for page_no, (ls, edge) in enumerate(zip(per_page, edges), start=1):
        drop = {i for i in edge if _running_key(ls[i]) in running}
        out.extend((page_no, ln) for i, ln in enumerate(ls) if i not in drop)
    return out


def _units(lines: list[tuple[int | None, str]], paged: bool, size: int) -> list[_Unit]:
    units: list[_Unit] = []
    para: list[tuple[int | None, str]] = []
    state = _HeadState()
    counter = [0]
    para_is_list = [False]
    last_was_list = [False]

    def flush() -> None:
        if not para:
            return
        text, starts, pages = _join_lines(para)
        para.clear()
        if not text:
            return
        counter[0] += 1
        sep = "\n" if (para_is_list[0] and last_was_list[0]) else "\n\n"
        last_was_list[0] = para_is_list[0]
        for offset, sentence in _sentences(text):
            pos = offset
            for piece in _hard_split(sentence, size):
                pos = max(text.find(piece, pos), pos)
                units.append(_Unit("s", piece, pages[max(bisect_right(starts, pos) - 1, 0)], sep, counter[0]))
                pos += len(piece)
                sep = " "
        para_is_list[0] = False

    def block(i: int, j: int, equation: bool = False) -> None:
        flush()
        last_was_list[0] = False
        units.append(_Unit("b", "\n".join(ln.strip() for _, ln in lines[i:j]), lines[i][0], equation=equation))

    n, i, prev_blank = len(lines), 0, True
    while i < n:
        page, raw = lines[i]
        s = raw.strip()
        if not s:
            flush()
            last_was_list[0] = False
            prev_blank = True
            i += 1
            continue
        if s.startswith("```"):                                   # a fenced block stays whole
            j = i + 1
            while j < n and j - i <= 200 and not lines[j][1].strip().startswith("```"):
                j += 1
            if j < n and j - i <= 200:
                block(i, j + 1)
                i, prev_blank = j + 1, False
                continue
        if s.startswith("$$"):                                    # display math, one or several lines
            j = i
            while j < n and lines[j][1].strip().startswith("$$"):
                if lines[j][1].count("$$") >= 2:
                    j += 1
                    continue
                k = j + 1
                while k < n and k - j <= 60 and "$$" not in lines[k][1]:
                    k += 1
                if k < n and "$$" in lines[k][1]:
                    j = k + 1
                else:
                    break
            if j > i:
                block(i, j, equation=True)
                i, prev_blank = j, False
                continue
        if s.startswith("|") and s.endswith("|") and len(s) > 1:   # a pipe table
            j = i
            while j < n and (t := lines[j][1].strip()).startswith("|") and t.endswith("|") and len(t) > 1:
                j += 1
            if j - i >= 2:
                block(i, j)
                i, prev_blank = j, False
                continue
        title = None
        md = _MD_HEADING.match(s) if (prev_blank or not paged) else None
        if md:
            title = md.group(2).rstrip("#").rstrip() or md.group(2)
        elif paged:
            title = _plain_heading(s, state)
        if title:
            flush()
            last_was_list[0] = False
            units.append(_Unit("h", title, page))
        else:
            if not paged and _LIST_ITEM.match(s):                  # each list item is its own short paragraph
                flush()
                para_is_list[0] = True
            para.append((page, raw))
        prev_blank = False
        i += 1
    flush()
    return _attach_captions(units)


_CAPTION = re.compile(r"^Table\s+\S{1,8}[:.]")
_CAPTION_MAX = 600


def _attach_captions(units: list[_Unit]) -> list[_Unit]:
    """A table's caption (the paragraph "Table 3: ..." right before or right after it) travels with the table."""
    out: list[_Unit] = []
    i, n = 0, len(units)
    while i < n:
        u = units[i]
        if not (u.kind == "b" and not u.equation and u.text.startswith("|")):
            out.append(u)
            i += 1
            continue
        k = len(out)
        while k > 0 and out[k - 1].kind == "s" and out[k - 1].para == out[-1].para:
            k -= 1
        before = out[k:] if k < len(out) and out[-1].kind == "s" else []
        caption = " ".join(x.text for x in before)
        if before and _CAPTION.match(caption) and len(caption) <= _CAPTION_MAX:
            del out[k:]
            out.append(_Unit("b", caption + "\n\n" + u.text, before[0].page))
            i += 1
            continue
        j = i + 1
        while j < n and units[j].kind == "s" and units[j].para == units[i + 1].para:
            j += 1
        caption = " ".join(x.text for x in units[i + 1:j])
        if j > i + 1 and _CAPTION.match(caption) and len(caption) <= _CAPTION_MAX:
            out.append(_Unit("b", u.text + "\n\n" + caption, u.page))
            i = j
            continue
        out.append(u)
        i += 1
    return out


def _cut_references(units: list[_Unit]) -> list[_Unit]:
    """Drop the references section and everything after it.

    A "References" line in the first fifth of the text is a table of contents
    entry, not the section, so it does not cut.
    """
    total = sum(len(u.text) for u in units) or 1
    seen = 0
    for k, u in enumerate(units):
        if u.kind == "h" and seen >= 0.2 * total and _is_reference_title(u.text):
            return units[:k]
        seen += len(u.text)
    return units


def _pack(units: list[_Unit], size: int, cap: int, min_chars: int) -> list[_Open]:
    para_len: dict[int, int] = {}
    for u in units:
        if u.kind == "s":
            para_len[u.para] = para_len.get(u.para, -1) + len(u.text) + 1
    done: list[_Open] = []
    cur: _Open | None = None
    section: str | None = None

    def merge_back(c: _Open) -> bool:
        """A tail too short to stand alone joins the chunk before it, when that is the same section."""
        if not (done and c.has_body and c.length <= min_chars):
            return False
        prev = done[-1]
        if prev.section != c.section or prev.length + len(c.first_sep) + c.length > cap:
            return False
        prev.parts.append(c.first_sep)
        prev.parts.extend(c.parts)
        prev.length += len(c.first_sep) + c.length
        return True

    def close() -> None:
        nonlocal cur
        if cur is not None and cur.has_body and not merge_back(cur):
            done.append(cur)
        cur = None

    for u in units:
        if u.kind == "h":
            if cur is not None and cur.has_body:
                if cur.length > min_chars:
                    done.append(cur)
                    cur = None
                elif merge_back(cur):
                    cur = None
                else:
                    cur.relabel = True        # a few words before the next heading travel forward with it
            if cur is None:
                cur = _Open(page=u.page)
            cur.add(u)
            section = u.text
            continue
        if cur is None:
            cur = _Open(page=u.page, section=section)
        if not cur.has_body:
            cur.section = section
            cur.add(u)
            continue
        if cur.relabel:
            cur.section, cur.relabel = section, False
        need = cur.length + len(u.sep) + len(u.text)
        if u.kind == "s":
            new_para = u.sep != " "
            if new_para and cur.length >= size // 2 and cur.length + len(u.sep) + para_len[u.para] > size:
                fits = False                                  # break at the paragraph, not inside the next one
            else:
                fits = need <= size or (cur.length < 0.4 * size and need <= cap)
        else:
            fits = need <= size or (u.equation and need <= cap)   # an equation stays with its lead-in
        if not fits:
            close()
            cur = _Open(page=u.page, section=section)
        cur.add(u)
    close()
    return done


def chunk(markdown: str, size: int = CHUNK_SIZE, *, include_references: bool = False,
          strip_numbers: bool = True, min_chars: int = CHUNK_MIN_CHARS) -> list[Chunk]:
    """Section-aware chunks with page anchors, for full-text passages (tier 2). Deterministic.

    * A section heading starts a new chunk: numbered ("1 Introduction", "2.1 Setup"),
      roman ("II. RELATED WORK"), ALL CAPS, and markdown "#" headings.
    * A display equation ($$...$$), a pipe table and a fenced block are never split,
      and a table keeps its "Table n: ..." caption.
    * Chunks end at paragraph and sentence boundaries, aim at `size` characters and
      never pass 1.5 x `size`, except for one equation or table that is longer by itself.
      A section's last few words (`min_chars` or fewer) join the chunk before them, or
      travel forward under the next heading, instead of being lost.
    * `page` is the 1-based page the chunk starts on (None when the text has no page
      marks), `section` is the heading its first sentence stands under, `ord` counts from 0.
    * The references section and everything after it are dropped unless
      `include_references`; chunks of `min_chars` characters or fewer are dropped.
    * In page-marked text, margin line numbers (`strip_numbers`) and running heads
      and page numbers that repeat across pages are removed first.
    """
    if not markdown or not markdown.strip():
        return []
    size = max(int(size), 1)
    cap = int(size * _HARD_CAP)
    paged = has_page_marks(markdown)
    if paged:
        pages = split_pages(markdown)
        if strip_numbers:
            pages = clean_pages(pages)
        lines = _page_lines(pages)
    else:
        lines = [(None, ln) for ln in markdown.split("\n")]
    units = _units(lines, paged, size)
    if not include_references:
        units = _cut_references(units)
    out: list[Chunk] = []
    for c in _pack(units, size, cap, min_chars):
        text = "".join(c.parts)
        if len(text) > min_chars:
            out.append(Chunk(text=text, ord=len(out), page=c.page, section=c.section))
    return out
