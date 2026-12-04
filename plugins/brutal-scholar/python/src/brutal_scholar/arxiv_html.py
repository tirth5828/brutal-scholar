"""arXiv HTML (LaTeXML) to markdown, and the fetch of it. WORKSTREAM D owns this file.

The bake-off found arXiv's HTML the best text for an arXiv paper (math 2.9,
tables 2.8, structure 2.9 out of 3), with two faults that were ours:

* the version was not pinned, so 2 of 9 papers parsed a different version than
  the PDF the researcher holds. `arxiv_html_url` takes the version from the
  PDF's stamp ("v3") and `fetch_arxiv_page` refuses a page of another version;
* the converter ignored colspan and rowspan, so spanned header cells collapsed
  and later columns shifted. `html_to_markdown` repeats a spanned cell into
  every position it covers, so every row has the same number of columns.

The markdown has no page marks: `text.front()` reads it by its headings
("## Abstract", "## 1 Introduction") and `text.chunk()` keeps its "$$...$$"
equations and pipe tables whole.

Nothing here opens a socket. `fetch_arxiv_page` goes through a
`contracts.Transport`, and the caller asks `http.may_lookup` first.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .contracts import Transport
from .text import escape_page_marks

ARXIV = "https://arxiv.org"
_NEW_ID = re.compile(r"(\d{4}\.\d{4,5})(v\d+)?")
_OLD_ID = re.compile(r"([a-z][a-z\-]*(?:\.[A-Za-z]{2})?/\d{7})(v\d+)?")


# --------------------------------------------------------------------------- URLs
def split_arxiv_id(arxiv_id: str) -> tuple[str, str | None]:
    """("1706.03762", "v5") from "1706.03762v5" or "arXiv:1706.03762v5". Raises ValueError on anything else."""
    s = re.sub(r"^arxiv:\s*", "", str(arxiv_id or "").strip(), flags=re.I)
    m = _NEW_ID.fullmatch(s) or _OLD_ID.fullmatch(s)
    if not m:
        raise ValueError(f"not an arXiv ID: {arxiv_id!r}")
    return m.group(1), m.group(2)


def _version(version) -> str | None:
    if version is None or str(version).strip() == "":
        return None
    m = re.fullmatch(r"[vV]?(\d{1,3})", str(version).strip())
    if not m or int(m.group(1)) < 1:
        raise ValueError(f"not an arXiv version: {version!r}")
    return f"v{int(m.group(1))}"


def _versioned(arxiv_id: str, version) -> str:
    base, own = split_arxiv_id(arxiv_id)
    return base + (_version(version) or own or "")


def arxiv_html_url(arxiv_id: str, version: str | int | None = None) -> str:
    """https://arxiv.org/html/<id>v<N>. With no version (and none in the ID), the unversioned URL."""
    return f"{ARXIV}/html/{_versioned(arxiv_id, version)}"


def arxiv_abs_url(arxiv_id: str, version: str | int | None = None) -> str:
    return f"{ARXIV}/abs/{_versioned(arxiv_id, version)}"


# --------------------------------------------------------------------------- HTML to markdown
_BLOCK, _BREAK = chr(1), chr(2)                    # sentinels; control characters are removed from the input first
_CONTROL = re.compile("[" + "".join(re.escape(chr(c)) for c in range(32) if c not in (9, 10, 13)) + chr(127) + "]")
_INVISIBLE = re.compile("[" + "".join(f"{chr(a)}-{chr(b)}" for a, b in (
    (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x2064), (0x2066, 0x206F))) + chr(0xFEFF) + chr(0xAD) + "]")
_TAG_LIKE = re.compile(r"<(?=[A-Za-z/!?])")

_SKIP_TAGS = frozenset({
    "script", "style", "nav", "header", "footer", "button", "svg", "img", "picture", "noscript", "head",
    "template", "iframe", "object", "embed", "form", "input", "select", "textarea", "link", "meta", "title",
    "audio", "video", "canvas", "dialog",
})
_SKIP_CLASSES = frozenset({
    "ltx_page_footer", "ltx_page_header", "ltx_page_navbar", "ltx_page_logo", "ltx_pagination", "ltx_TOC",
    "ltx_rule", "ltx_note_mark", "ltx_tag_note", "ltx_note_type", "package-alerts", "sr-only",
})
_BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "figure", "figcaption", "table", "ul", "ol", "dl", "li", "dt", "dd",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "hr", "main", "aside", "thead", "tbody", "tfoot",
    "tr", "td", "th", "center", "details", "summary", "caption", "body", "html",
})
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_EQUATION = frozenset({"ltx_equation", "ltx_equationgroup"})
_NOT_TABULAR = frozenset({"ltx_equation", "ltx_equationgroup", "ltx_eqn_table"})
# Limits on one table. The page is untrusted and a span multiplies the work, so the totals are capped.
MAX_TABLE_ROWS = 2_000
MAX_TABLE_COLS = 200
MAX_TABLE_CELLS = 200_000          # positions in the grid, spans counted
MAX_SPAN_CHARS = 1_000_000         # characters added by repeating spanned cells
MAX_HTML_BYTES = 50_000_000        # a fetched page larger than this is not parsed

_SECTION_TITLES = frozenset({"ltx_title_part", "ltx_title_chapter", "ltx_title_section", "ltx_title_subsection",
                             "ltx_title_subsubsection", "ltx_title_appendix"})
_TOP_TITLES = frozenset({"ltx_title_acknowledgements", "ltx_title_index", "ltx_title_glossary"})


def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _plain(s: str) -> str:
    return s.replace(_BLOCK, " ").replace(_BREAK, " ")


def _escape_text(s: str) -> str:
    """Document text must not read as markup: no tag-like "<" (so no page mark either), no "$" that opens math."""
    return _TAG_LIKE.sub("&lt;", s.replace("$", "\\$"))


def _classes(el) -> frozenset:
    c = el.get("class")
    return frozenset(c.split() if isinstance(c, str) else c or ())


def _span(cell, attr: str, limit: int) -> int:
    try:
        n = int(str(cell.get(attr, "1")).strip())
    except ValueError:
        n = 1
    return max(1, min(n, limit))


def _is_tabular(el, cls: frozenset) -> bool:
    return (el.name == "table" or "ltx_tabular" in cls) and not (cls & _NOT_TABULAR)


def _rows(el) -> list:
    """The rows of this table, not those of a table nested in one of its cells."""
    out = []
    for ch in el.children:
        if getattr(ch, "name", None) is None:
            continue
        cls = _classes(ch)
        if ch.name == "tr" or "ltx_tr" in cls:
            out.append(ch)
        elif ch.name in ("thead", "tbody", "tfoot") or cls & {"ltx_thead", "ltx_tbody", "ltx_tfoot"}:
            out.extend(_rows(ch))
    return out


def _cells(row) -> list:
    return [ch for ch in row.children if getattr(ch, "name", None) is not None
            and (ch.name in ("td", "th") or _classes(ch) & {"ltx_td", "ltx_th"})]


def _top(el, cls: str) -> list:
    """Descendants of `el` with class `cls` that are not inside another such element.

    The results never overlap, so work done once per result stays linear in the
    page, whatever the page nests. `find_all` followed by a search inside each
    result is quadratic when the results are nested in each other.
    """
    out, stack = [], [iter(el.children)]
    while stack:
        for ch in stack[-1]:
            if getattr(ch, "name", None) is None:
                continue
            if cls in _classes(ch):
                out.append(ch)
            else:
                stack.append(iter(ch.children))
                break
        else:
            stack.pop()
    return out


def _child(el, cls: str):
    """The first direct child of `el` with class `cls`, or None."""
    return next((ch for ch in el.children if getattr(ch, "name", None) is not None and cls in _classes(ch)), None)


class _Converter:
    def __init__(self) -> None:
        from bs4.element import NavigableString, PreformattedString
        self._string, self._hidden = NavigableString, PreformattedString
        self.blocks: list[str] = []
        self.in_cell = 0
        self.breaks = False            # render <br> as a break mark (author blocks)

    # -- output ------------------------------------------------------------
    def emit(self, block: str) -> None:
        if block and block.strip():
            self.blocks.append(block.strip())

    def para(self, s: str) -> None:
        """Inline text that may carry whole blocks (a table, display math) between sentinels."""
        for k, piece in enumerate(s.split(_BLOCK)):
            if k % 2:
                self.emit(piece)
                continue
            text = _ws(piece.replace(_BREAK, " "))
            if text.startswith(("#", "|")):         # must not read as a heading or a table row
                text = "\\" + text
            self.emit(text)

    # -- inline ------------------------------------------------------------
    def inline(self, el) -> str:
        return "".join(self._inline_node(ch) for ch in el.children)

    def _inline_node(self, ch) -> str:
        if isinstance(ch, self._string):
            return "" if isinstance(ch, self._hidden) else _escape_text(str(ch))
        name, cls = ch.name or "", _classes(ch)
        if name in _SKIP_TAGS or cls & _SKIP_CLASSES:
            return ""
        if name == "math":
            tex = self.tex_of(ch)
            if not tex:
                return _escape_text(_ws(ch.get_text(" ")))
            if ch.get("display") == "block" and not self.in_cell:
                return f"{_BLOCK}$${tex}$${_BLOCK}"
            return f"${tex}$"
        if name == "br" or "ltx_break" in cls:
            return _BREAK if self.breaks else " "
        if "ltx_note" in cls:
            return self.note(ch, cls)
        if cls & _EQUATION:
            eq = self.equation(ch)
            if self.in_cell:
                return " " + eq.replace("$$", "$").replace("\n", " ") + " "
            return _BLOCK + eq + _BLOCK
        if _is_tabular(ch, cls):
            if self.in_cell:
                return " " + self.flat_table(ch) + " "
            return "".join(_BLOCK + t + _BLOCK for t in self.table(ch))
        inner = self.inline(ch)
        return f" {inner} " if name in _BLOCK_TAGS else inner

    def tex_of(self, m) -> str:
        tex = _ws(m.get("alttext") or "")
        if not tex:
            ann = m.find("annotation", attrs={"encoding": "application/x-tex"})
            tex = _ws(ann.get_text()) if ann is not None else ""
        tex = _TAG_LIKE.sub("< ", tex)                 # "a<b" must not read as a tag; TeX ignores the space
        if self.in_cell:                               # a bare "|" would end the table cell
            tex = tex.replace("\\|", "\\Vert ").replace("|", "\\vert ")
        return tex

    def note(self, el, cls: frozenset) -> str:
        content = el.find(class_="ltx_note_content")
        if content is None:
            return ""
        mark = _child(el, "ltx_note_mark") or _child(content, "ltx_note_mark")   # not a search of the whole note
        number = _ws(mark.get_text()) if mark is not None else ""
        body = _ws(_plain(self.inline(content)))
        if not body:
            return ""
        label = "Footnote" if any(c.startswith("ltx_role_footnote") for c in cls) else "Note"
        return f" ({label}{' ' + _escape_text(number) if number else ''}: {body})"

    # -- equations ---------------------------------------------------------
    def equation(self, el) -> str:
        """One line per equation row: $$tex$$ (n)."""
        lines = []
        for row in _top(el, "ltx_eqn_row") or [el]:
            parts = []
            for cell in _top(row, "ltx_eqn_cell") or [row]:
                if "ltx_eqn_eqno" in _classes(cell):
                    continue
                maths = cell.find_all("math")
                if maths:
                    parts.extend(t for t in (self.tex_of(m) for m in maths) if t)
                elif cell is not row:
                    words = _TAG_LIKE.sub("< ", _ws(cell.get_text(" ")))
                    if words:
                        parts.append("\\text{" + words.replace("$", "\\$") + "}")
            tag = row.find(class_="ltx_tag_equation")
            number = _escape_text(_ws(tag.get_text())) if tag is not None else ""
            if number and not number.startswith("("):
                number = f"({number})"
            if parts:
                lines.append("$$" + " ".join(parts) + "$$" + (f" {number}" if number else ""))
        return "\n".join(lines)

    # -- tables ------------------------------------------------------------
    def table(self, el) -> list[str]:
        """Pipe tables. A cell that spans columns or rows is repeated into every position it covers."""
        cells = [_cells(r) for r in _rows(el)]
        inner = self._layout_tables(cells)
        if inner is not None:
            return [t for sub in inner for t in self.table(sub)]
        nrows = len(cells)
        self.in_cell += 1
        try:
            texts = [[_ws(_plain(self.inline(cell))).replace("|", "\\|") for cell in row] for row in cells]
        finally:
            self.in_cell -= 1
        # The page is untrusted, and spans multiply: 100 x 500 on every cell is millions of
        # positions. So the totals are checked before any position is filled.
        if nrows > MAX_TABLE_ROWS or max((len(row) for row in cells), default=0) > MAX_TABLE_COLS:
            return self._table_as_lines(texts)
        spans = [[(_span(cell, "colspan", MAX_TABLE_COLS), min(_span(cell, "rowspan", MAX_TABLE_ROWS), nrows - r))
                  for cell in row] for r, row in enumerate(cells)]
        covered = sum(cs * rs for row in spans for cs, rs in row)
        repeated = sum(len(t) * (cs * rs - 1) for trow, srow in zip(texts, spans) for t, (cs, rs) in zip(trow, srow))
        if covered > MAX_TABLE_CELLS or repeated > MAX_SPAN_CHARS:
            spans = [[(1, 1)] * len(row) for row in spans]          # too much to repeat: every cell once
        grid: dict[tuple[int, int], str] = {}
        ncol = 0
        for r, (trow, srow) in enumerate(zip(texts, spans)):
            c = 0                                                  # only ever moves right, past filled positions
            for text, (cs, rs) in zip(trow, srow):
                while (r, c) in grid:
                    c += 1
                if c + cs > MAX_TABLE_COLS:
                    return self._table_as_lines(texts)
                for dr in range(rs):
                    for dc in range(cs):
                        grid.setdefault((r + dr, c + dc), text)
                c += cs
                ncol = max(ncol, c)
        if ncol * nrows > MAX_TABLE_CELLS:
            return self._table_as_lines(texts)
        matrix = [[grid.get((r, c), "") for c in range(ncol)] for r in range(nrows)]
        matrix = [row for row in matrix if any(row)]
        keep = [c for c in range(ncol) if any(row[c] for row in matrix)]
        if not matrix or not keep:
            return []
        lines = ["| " + " | ".join(row[c] for c in keep) + " |" for row in matrix]
        lines.insert(1, "|" + " --- |" * len(keep))
        return ["\n".join(lines)]

    @staticmethod
    def _table_as_lines(texts: list[list[str]]) -> list[str]:
        """A table too large for a grid: one line per row, cells in order, spans not repeated."""
        lines = [" | ".join(t for t in row if t) for row in texts]
        lines = [("\\" + ln if ln.startswith("#") else ln) for ln in lines if ln]
        return ["\n".join(lines)] if lines else []

    def _layout_tables(self, cells: list[list]) -> list | None:
        """The tables inside a table that only lays other tables out side by side, else None."""
        subs = []
        for row in cells:
            for cell in row:
                kids = [k for k in cell.children if not (isinstance(k, self._string) and not str(k).strip())]
                if not kids:
                    continue
                if len(kids) != 1 or isinstance(kids[0], self._string) or not _is_tabular(kids[0], _classes(kids[0])):
                    return None
                subs.append(kids[0])
        return subs or None

    def flat_table(self, el) -> str:
        """A table inside a table cell (usually a cell broken over lines), as plain text."""
        rows = [[_ws(_plain(self.inline(c))) for c in _cells(r)] for r in _rows(el)]
        rows = [[c for c in row if c] for row in rows]
        rows = [row for row in rows if row]
        return ("; " if any(len(row) > 1 for row in rows) else " ").join(" ".join(row) for row in rows)

    # -- blocks ------------------------------------------------------------
    def walk(self, el) -> None:
        loose: list[str] = []

        def flush() -> None:
            if loose:
                self.para("".join(loose))
                loose.clear()

        for ch in list(el.children):
            if isinstance(ch, self._string):
                if not isinstance(ch, self._hidden):
                    loose.append(_escape_text(str(ch)))
                continue
            name, cls = ch.name or "", _classes(ch)
            if name in _SKIP_TAGS or cls & _SKIP_CLASSES:
                continue
            if name not in _BLOCK_TAGS:
                loose.append(self._inline_node(ch))
                continue
            flush()
            self.block(ch, name, cls)
        flush()

    def block(self, ch, name: str, cls: frozenset) -> None:
        if cls & _EQUATION:
            self.emit(self.equation(ch))
        elif _is_tabular(ch, cls):
            for t in self.table(ch):
                self.emit(t)
        elif name in _HEADINGS:
            self.heading(ch, name, cls)
        elif "ltx_abstract" in cls:
            self.emit("## Abstract")
            self.walk(ch)
        elif "ltx_bibliography" in cls:
            self.bibliography(ch)
        elif "ltx_authors" in cls:
            self.authors(ch)
        elif name in ("ul", "ol"):
            self.list_(ch, ordered=name == "ol")
        elif "ltx_listing" in cls or name == "pre":
            self.listing(ch)
        elif name in ("p", "figcaption", "caption", "dt", "summary"):
            self.para(self.inline(ch))
        else:
            self.walk(ch)

    def heading(self, el, name: str, cls: frozenset) -> None:
        if cls & {"ltx_title_abstract", "ltx_title_bibliography"}:
            return                                   # written by the abstract and bibliography blocks
        text = _ws(_plain(self.inline(el)))
        if not text:
            return
        level = int(name[1])
        if "ltx_title_document" in cls:
            level = 1
        elif cls & _TOP_TITLES:
            level = 2
        elif cls & _SECTION_TITLES:
            level = max(level, 2)
        elif "ltx_title" in cls:                     # theorem, proof, \paragraph: a run-in title, not a section
            self.emit(f"**{text}**")
            return
        self.emit("#" * level + " " + text)

    def authors(self, el) -> None:
        lines = []
        for creator in _top(el, "ltx_creator"):
            person = creator.find(class_="ltx_personname")
            self.breaks = True
            try:
                raw = self.inline(person) if person is not None else ""
            finally:
                self.breaks = False
            parts = [p for p in (_ws(p) for p in raw.replace(_BLOCK, " ").split(_BREAK)) if p]
            name, extra = (parts[0], parts[1:]) if parts else ("", [])
            extra += [_ws(_plain(self.inline(c))) for c in _top(creator, "ltx_contact")]
            extra = list(dict.fromkeys(x for x in extra if x and x != name))
            line = name + (f" ({'; '.join(extra)})" if extra and name else "; ".join(extra))
            if line:
                lines.append("- " + line)
        if lines:
            self.emit("\n".join(lines))
        else:
            self.para(self.inline(el))

    def bibliography(self, el) -> None:
        self.emit("## References")
        lines = []
        for item in _top(el, "ltx_bibitem"):
            tag = item.find(class_="ltx_tag_bibitem")
            label = _escape_text(_ws(tag.get_text())) if tag is not None else ""
            blocks = _top(item, "ltx_bibblock")
            if blocks:
                body = " ".join(_ws(_plain(self.inline(b))) for b in blocks)
            else:
                if tag is not None:
                    tag.extract()
                body = _plain(self.inline(item))
            line = _ws(f"{label} {body}")
            if line:
                lines.append("- " + line)
        if lines:
            self.emit("\n".join(lines))
        else:
            self.walk(el)

    def list_(self, el, ordered: bool) -> None:
        lines: list[str] = []

        def flush() -> None:
            if lines:
                self.emit("\n".join(lines))
                lines.clear()

        n = 0
        for li in list(el.children):
            if getattr(li, "name", None) != "li":
                continue
            n += 1
            label = ""
            tag = _child(li, "ltx_tag_item")              # LaTeXML puts the marker first in the item
            if tag is not None:
                label = _ws(tag.get_text())
                tag.extract()
            if re.fullmatch(r"\d{1,3}[.)]", label):
                marker = label[:-1] + "."
            elif not label or (len(label) == 1 and not label.isalnum()):
                marker = f"{n}." if ordered else "-"
            else:
                marker = "- " + _escape_text(label)
            saved, self.blocks = self.blocks, []
            try:
                self.walk(li)
            finally:
                got, self.blocks = self.blocks, saved
            if not got:
                continue
            if "\n" in got[0] or got[0].startswith(("$$", "#")):   # the item opens with a block, not with text
                lines.append(marker)
                rest = got
            else:
                lines.append(f"{marker} {got[0]}")
                rest = got[1:]
            if rest:
                flush()
                self.blocks.extend(rest)
        flush()

    def listing(self, el) -> None:
        rows = _top(el, "ltx_listingline")
        text = "\n".join(r.get_text() for r in rows) if rows else el.get_text()
        lines = [_TAG_LIKE.sub("< ", ln.replace(chr(0xA0), " ").rstrip()).replace("```", "'''") for ln in text.split("\n")]
        first = next((k for k, ln in enumerate(lines) if ln.strip()), len(lines))
        lines = lines[first:]
        while lines and not lines[-1].strip():
            lines.pop()
        if lines:
            self.blocks.append("```\n" + "\n".join(lines) + "\n```")


def html_to_markdown(html: str | bytes) -> str:
    """arXiv's LaTeXML HTML as markdown. Deterministic; no HTML tag is left in the output.

    * the title as "#", then one "- Name (affiliation; ...)" line per author;
    * "## Abstract"; sections as "##", subsections as "###", by their HTML level;
    * inline math as $alttext$, display math as $$alttext$$ with its number kept as "(n)",
      one line per equation row;
    * tables as pipe tables with colspan and rowspan repeated, so every row has the same
      number of columns; a table nested in a cell becomes that cell's text;
    * figure and table captions as paragraphs, footnotes inline as "(Footnote n: ...)";
    * the bibliography as "## References" and one "- [n] ..." line per entry.

    The page is untrusted, so the work is linear in its size. A table whose spans
    cover more than MAX_TABLE_CELLS positions (or repeat more than MAX_SPAN_CHARS
    characters) has every cell written once instead; a table past MAX_TABLE_ROWS
    or MAX_TABLE_COLS becomes one line of text per row; markup nested deeper than
    the interpreter's recursion limit becomes its plain words.
    """
    from bs4 import BeautifulSoup

    if isinstance(html, bytes):
        html = html.decode("utf-8", "replace")
    soup = BeautifulSoup(_CONTROL.sub("", html or ""), "html.parser")
    root = (soup.find("article", class_="ltx_document") or soup.find(class_="ltx_page_main")
            or soup.find("article") or soup.body or soup)
    conv = _Converter()
    try:
        conv.walk(root)
    except RecursionError:           # nested deeper than any real paper: keep the words, drop the structure
        conv.blocks = [_escape_text(_ws(root.get_text(" ")))]
    text = _INVISIBLE.sub("", "\n\n".join(conv.blocks)).replace(_BLOCK, "").replace(_BREAK, " ")
    text = escape_page_marks(re.sub(r"\n{3,}", "\n\n", text)).strip()
    return text + "\n" if text else ""


# --------------------------------------------------------------------------- fetch
@dataclass
class ArxivPage:
    url: str                       # the final URL, after redirects
    html: str
    version: str | None = None     # the version the page is, e.g. "v3", when it can be told
    from_cache: bool = False


def is_ltx_html(body: str | bytes | None) -> bool:
    """True for a LaTeXML paper page. arXiv's "no HTML for this paper" page is not one."""
    if not body:
        return False
    return (b"ltx_document" in body) if isinstance(body, (bytes, bytearray)) else ("ltx_document" in body)


def page_version(html: str, arxiv_id: str, url: str = "") -> str | None:
    """The version a fetched page is, read from its final URL or from its own links."""
    try:
        base, _ = split_arxiv_id(arxiv_id)
    except ValueError:
        return None
    pattern = re.compile(r"/html/" + re.escape(base) + r"(v\d+)")
    m = pattern.search(url or "") or pattern.search(html or "")
    return m.group(1) if m else None


def fetch_arxiv_page(arxiv_id: str, version: str | int | None, transport: Transport) -> ArxivPage | None:
    """Fetch the paper's HTML page, or None. Never raises on a failed fetch.

    The page is accepted only when the status is 200, the content type is HTML,
    the final URL still contains "/html/", the body is a LaTeXML document, and
    the final URL does not name another version than the one asked for.
    """
    try:
        url = arxiv_html_url(arxiv_id, version)
        wanted = _version(version) or split_arxiv_id(arxiv_id)[1]
    except ValueError:
        return None
    try:
        resp = transport.get(url, accept="text/html", purpose="arxiv-html")
        status, body, final = int(resp.status), resp.body or b"", str(resp.url or url)
        headers = {str(k).lower(): str(v) for k, v in dict(resp.headers or {}).items()}
        cached = bool(getattr(resp, "from_cache", False))
    except Exception:              # the transport reports failures its own way; a failed fetch is just "no text"
        return None
    ctype = headers.get("content-type", "")
    if status != 200 or "html" not in ctype.lower() or "/html/" not in final or not is_ltx_html(body):
        return None
    if len(body) > MAX_HTML_BYTES:
        return None
    if isinstance(body, str):
        html = body
    else:
        charset = re.search(r"charset=([\w\-]+)", ctype, re.I)
        try:
            html = bytes(body).decode(charset.group(1) if charset else "utf-8", "replace")
        except LookupError:
            html = bytes(body).decode("utf-8", "replace")
    served = page_version("", arxiv_id, final)
    if wanted and served and served != wanted:
        return None
    return ArxivPage(url=final, html=html, version=served or wanted or page_version(html, arxiv_id), from_cache=cached)


def fetch_arxiv_markdown(arxiv_id: str, version: str | int | None, transport: Transport) -> str | None:
    """The paper's arXiv HTML as markdown, pinned to `version`, or None when arXiv has no HTML for it."""
    page = fetch_arxiv_page(arxiv_id, version, transport)
    if page is None:
        return None
    try:
        markdown = html_to_markdown(page.html)
    except Exception:              # a page the converter cannot read is "no text", not a crash in ingest
        return None
    return markdown or None
