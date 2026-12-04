"""Local BibTeX: the resolver's first step, fully offline. WORKSTREAM C owns this file.

A researcher often has a .bib (or the ACL Anthology's anthology.bib.gz) next to
their PDFs. It is better metadata than the largest font on page 1, and reading
it sends nothing anywhere. Matching is by ACL Anthology ID (the `url` field),
then DOI, then arXiv ID (`eprint`, an arxiv.org URL, or "arXiv:NNNN.NNNNN" in the journal).

The parser reads real BibTeX: values in braces or quotes, over many lines, nested
braces, `#` concatenation, `@string` macros, `@comment` and `@preamble`. A file is
read as a stream, once per process, on the first lookup; only the fields a lookup
returns are kept (one compact record per entry), so the whole Anthology fits in
a few tens of megabytes.
"""
from __future__ import annotations

import gzip
import re
import unicodedata
import zlib
from pathlib import Path

from .identity import normalise_doi, normalise_ids
from .model import Author, Ids, Resolved

SOURCE = "local-bib"
_CHUNK = 1 << 20
_MAX_ENTRY = 1 << 20                 # characters; a longer "entry" is a brace that never closes
_ABSTRACTS_UP_TO = 8 << 20           # bytes on disk; larger files keep no abstracts (memory)
_ABSTRACTS_UP_TO_GZ = 2 << 20

_ENTRY_START = re.compile(r"@\s*([A-Za-z]+)\s*([{(])")
_BRACE = re.compile(r"[{}]")
_BRACE_QUOTE = re.compile(r'[{}"]')
_BRACE_QUOTE_PAREN = re.compile(r'[{}")]')
_NAME = re.compile(r"\s*([A-Za-z][\w:.+/-]*)\s*=\s*")
_BARE = re.compile(r'[^\s,#{}"]+')
_KEEP = frozenset({"title", "author", "year", "date", "booktitle", "journal", "journaltitle", "doi", "url",
                   "eprint", "archiveprefix", "eprinttype", "abstract"})

_ACL_URL = re.compile(r"(?:aclanthology\.org|aclweb\.org/anthology)/([A-Za-z0-9][A-Za-z0-9.\-]*?)(?:\.pdf)?/?$", re.I)
_ACL_DOI = re.compile(r"^10\.18653/v1/(.+)$", re.I)
_ARXIV_NEW = re.compile(r"^(\d{4}\.\d{4,5})(?:v\d+)?$")
_ARXIV_OLD = re.compile(r"^([a-z][a-z-]*(?:\.[a-z]{2})?/\d{7})(?:v\d+)?$", re.I)
_ARXIV_IN_TEXT = re.compile(r"arxiv(?:\.org/(?:abs|pdf)/|\s*:\s*|\s+preprint\s+arxiv\s*:\s*)"
                            r"(\d{4}\.\d{4,5}|[a-z][a-z-]*(?:\.[a-z]{2})?/\d{7})", re.I)
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+?)(?:v\d+)?$", re.I)

# --------------------------------------------------------------------------- TeX to text

_COMBINING = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", "=": "\u0304",
              ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b", "c": "\u0327", "k": "\u0328",
              "r": "\u030a", "d": "\u0323", "b": "\u0331"}
_LETTERS = {"ss": "\u00df", "o": "\u00f8", "O": "\u00d8", "l": "\u0142", "L": "\u0141", "ae": "\u00e6",
            "AE": "\u00c6", "oe": "\u0153", "OE": "\u0152", "aa": "\u00e5", "AA": "\u00c5", "i": "\u0131",
            "j": "\u0237"}
_ACCENT_SYMBOL = re.compile(r"""\\(['`^"~=.])\s*\{?\s*\\?([A-Za-z])\s*\}?""")
_ACCENT_LETTER = re.compile(r"\\([uvHckrdb])(?:\s*\{\s*\\?([A-Za-z])\s*\}|\s+\\?([A-Za-z]))")
_LETTER_COMMAND = re.compile(r"\\(ss|ae|AE|oe|OE|aa|AA|o|O|l|L|i|j)(?![A-Za-z])\s*")
_COMMAND = re.compile(r"\\([A-Za-z]+)(\s*)")
_FORMAT = {"emph", "textit", "textbf", "textsc", "texttt", "textrm", "textsf", "text", "mbox", "mathrm",
           "mathbf", "mathit", "mathcal", "mathbb", "uppercase", "lowercase", "it", "bf", "em", "sc", "rm", "tt"}


def _accent(mark: str, letter: str) -> str:
    base = {"\u0131": "i", "\u0237": "j"}.get(letter, letter)
    return unicodedata.normalize("NFC", base + _COMBINING[mark])


def clean_tex(s: str | None) -> str:
    """BibTeX field text as plain text: accents become letters, commands and braces go."""
    if not s:
        return ""
    if "\\" in s:
        s = _ACCENT_SYMBOL.sub(lambda m: _accent(m.group(1), m.group(2)), s)
        s = _ACCENT_LETTER.sub(lambda m: _accent(m.group(1), m.group(2) or m.group(3)), s)
        s = _LETTER_COMMAND.sub(lambda m: _LETTERS[m.group(1)], s)
        for esc in "&%_$#":
            s = s.replace("\\" + esc, esc)
        s = s.replace("\\{", "").replace("\\}", "").replace("\\\\", " ").replace("\\ ", " ").replace("\\,", " ")
        s = _COMMAND.sub(lambda m: "" if m.group(1) in _FORMAT else m.group(1) + (" " if m.group(2) else ""), s)
        s = s.replace("\\", "")
    s = re.sub(r"[{}]", "", s)
    s = s.replace("~", " ").replace("---", "-").replace("--", "-").replace("$", "")
    return re.sub(r"\s+", " ", s).strip()


# --------------------------------------------------------------------------- the parser


def _close(text: str, start: int, opener: str = "{") -> int | None:
    """The index just past the delimiter that closes the one at `start`; None when it never closes."""
    depth = 0
    if opener == "{":
        for m in _BRACE.finditer(text, start):
            depth += 1 if m.group() == "{" else -1
            if depth == 0:
                return m.end()
        return None
    if opener == '"':
        for m in _BRACE_QUOTE.finditer(text, start + 1):
            c = m.group()
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            elif depth <= 0:
                return m.end()
        return None
    quoted = False                    # "(": ends at the first ")" outside braces and quotes
    for m in _BRACE_QUOTE_PAREN.finditer(text, start + 1):
        c = m.group()
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == '"' and depth <= 0:
            quoted = not quoted
        elif c == ")" and depth <= 0 and not quoted:
            return m.end()
    return None


def iter_entries(fh):
    """Yield (type, body) for each `@type{...}` in a text stream, reading it in chunks.

    An entry whose brace never closes is skipped; parsing picks up at the next entry.
    """
    buf, pos, eof = "", 0, False

    def more() -> bool:
        nonlocal buf, pos, eof
        chunk = fh.read(_CHUNK)
        if not chunk:
            eof = True
            return False
        buf, pos = buf[pos:] + chunk, 0
        return True

    while True:
        m = _ENTRY_START.search(buf, pos)
        if m is None:
            pos = max(pos, len(buf) - 40)        # an "@type" cut in two by the chunk edge
            if eof or not more():
                return
            continue
        end = _close(buf, m.end() - 1, m.group(2))
        if end is None or end - m.start() > _MAX_ENTRY:
            if end is None and not eof and len(buf) - m.start() <= _MAX_ENTRY:
                pos = m.start()
                if more():
                    continue
            pos = m.start() + 1                  # broken: step past this "@" and resynchronise
            continue
        yield m.group(1).lower(), buf[m.end():end - 1]
        pos = end


def parse_fields(body: str, macros: dict[str, str], keep=_KEEP, has_key: bool = True) -> dict[str, str]:
    """The fields of one entry body ("key, name = value, ..."), raw (TeX not cleaned)."""
    n = len(body)
    i = 0
    if has_key:
        i = body.find(",")
        if i < 0:
            return {}
        i += 1
    out: dict[str, str] = {}
    while i < n:
        m = _NAME.match(body, i)
        if not m:
            j = body.find(",", i)
            if j < 0:
                break
            i = j + 1
            continue
        name, i = m.group(1).lower(), m.end()
        parts: list[str] = []
        while i < n:
            while i < n and body[i].isspace():
                i += 1
            if i >= n:
                break
            c = body[i]
            if c == "{" or c == '"':
                j = _close(body, i, c)
                if j is None:
                    parts.append(body[i + 1:])
                    i = n
                    break
                parts.append(body[i + 1:j - 1])
                i = j
            else:
                bare = _BARE.match(body, i)
                if not bare:
                    break
                token, i = bare.group(0), bare.end()
                parts.append(token if token.isdigit() else macros.get(token.lower(), token))
            while i < n and body[i].isspace():
                i += 1
            if i < n and body[i] == "#":
                i += 1
                continue
            break
        if keep is None or name in keep:
            out.setdefault(name, "".join(parts))
        while i < n and body[i].isspace():
            i += 1
        if i < n and body[i] == ",":
            i += 1
    return out


def _arxiv_id(raw: str | None) -> str | None:
    raw = re.sub(r"^arxiv:\s*", "", (raw or "").strip(), flags=re.I)
    m = _ARXIV_NEW.match(raw) or _ARXIV_OLD.match(raw)
    return m.group(1).lower() if m else None


def split_authors(raw: str) -> list[str]:
    """"Last, First and {Barnes and Noble} and others" -> ["First Last", "Barnes and Noble"]."""
    pieces, start = [], 0
    for m in re.finditer(r"\s+and\s+", raw, flags=re.I):
        if raw.count("{", 0, m.start()) == raw.count("}", 0, m.start()):
            pieces.append(raw[start:m.start()])
            start = m.end()
    pieces.append(raw[start:])
    names = []
    for piece in pieces:
        piece = piece.strip()
        if not piece or piece.lower() == "others":
            continue
        parts, depth, cut = [], 0, 0
        for k, ch in enumerate(piece):
            depth += (ch == "{") - (ch == "}")
            if ch == "," and depth == 0:
                parts.append(piece[cut:k])
                cut = k + 1
        parts.append(piece[cut:])
        parts = [p.strip() for p in parts]
        if len(parts) == 2:
            name = f"{parts[1]} {parts[0]}"
        elif len(parts) >= 3:
            name = f"{parts[2]} {parts[0]} {parts[1]}"
        else:
            name = parts[0]
        name = clean_tex(name)
        if name:
            names.append(name)
    return names


# --------------------------------------------------------------------------- the index


class _Index:
    """One parsed file: compact records and three lookup tables."""

    def __init__(self):
        self.records: list[bytes] = []
        self.venues: list[str] = []
        self._venue_no: dict[str, int] = {}
        self.acl: dict[str, int] = {}
        self.doi: dict[str, int] = {}
        self.arxiv: dict[str, int] = {}

    def add(self, f: dict[str, str], keep_abstract: bool) -> None:
        title = f.get("title")
        if not title:
            return
        url = (f.get("url") or "").strip()
        m = _ACL_URL.search(url)
        acl = m.group(1).lower() if m else None
        raw_doi = re.sub(r"[{}\s]", "", (f.get("doi") or "").replace("\\_", "_"))    # a DOI is not TeX prose
        doi = normalise_doi(raw_doi) or (normalise_doi(url) if "doi.org/" in url.lower() else None)
        arxiv = None
        if doi and _ARXIV_DOI.match(doi):
            arxiv, doi = _arxiv_id(_ARXIV_DOI.match(doi).group(1)), None
        prefix = (f.get("archiveprefix") or f.get("eprinttype") or "").strip().lower()
        if not arxiv and prefix in ("", "arxiv"):
            arxiv = _arxiv_id(f.get("eprint"))
        if not arxiv:
            m = _ARXIV_IN_TEXT.search(url) or _ARXIV_IN_TEXT.search(f.get("journal") or "")
            arxiv = m.group(1).lower() if m else None
        if not (acl or doi or arxiv):
            return                               # nothing a lookup could find it by
        venue = f.get("booktitle") or f.get("journal") or f.get("journaltitle") or ""
        no = self._venue_no.get(venue)
        if no is None:
            no = self._venue_no[venue] = len(self.venues)
            self.venues.append(venue)
        year = (f.get("year") or (f.get("date") or "")[:4]).strip()
        record = "\x1f".join([title, f.get("author") or "", year, str(no), doi or "", arxiv or "", acl or "",
                              (f.get("abstract") or "") if keep_abstract else ""])
        n = len(self.records)
        self.records.append(record.encode("utf-8"))
        if acl:
            self.acl.setdefault(acl, n)
        if doi:
            m = _ACL_DOI.match(doi)
            if not (m and acl and m.group(1).lower() == acl):     # that DOI is found through the ACL ID
                self.doi.setdefault(doi, n)
        if arxiv:
            self.arxiv.setdefault(arxiv, n)

    def find(self, ids: Ids) -> int | None:
        if ids.acl and ids.acl.lower() in self.acl:
            return self.acl[ids.acl.lower()]
        for d in [ids.doi, *ids.alt_dois]:
            if not d:
                continue
            if d in self.doi:
                return self.doi[d]
            m = _ACL_DOI.match(d)
            if m and m.group(1).lower() in self.acl:
                return self.acl[m.group(1).lower()]
        if ids.arxiv and ids.arxiv.lower() in self.arxiv:
            return self.arxiv[ids.arxiv.lower()]
        return None

    def resolved(self, n: int) -> Resolved | None:
        title, author, year, venue_no, doi, arxiv, acl, abstract = self.records[n].decode("utf-8").split("\x1f")
        title = clean_tex(title)
        if not title:
            return None
        authors = [Author(name=a) for a in split_authors(author)]
        venue = clean_tex(self.venues[int(venue_no)])
        if venue and _ARXIV_IN_TEXT.search(venue):
            venue = "arXiv"
        abstract = clean_tex(abstract)
        fields = {"title": SOURCE}
        for name, value in (("authors", authors), ("venue", venue), ("year", year.isdigit()), ("abstract", abstract)):
            if value:
                fields[name] = SOURCE
        return Resolved(state="local", ids=Ids(doi=doi or None, arxiv=arxiv or None, acl=acl or None), title=title,
                        authors=authors, venue=venue or None, year=int(year) if year.isdigit() else None,
                        abstract=abstract or None, sources=fields)


def build_index(path: Path) -> _Index:
    """Parse one .bib or .bib.gz into an index, streaming."""
    index = _Index()
    gz = path.name.lower().endswith(".gz")
    keep_abstract = path.stat().st_size <= (_ABSTRACTS_UP_TO_GZ if gz else _ABSTRACTS_UP_TO)
    keep = _KEEP if keep_abstract else _KEEP - {"abstract"}
    macros: dict[str, str] = {}
    opener = gzip.open if gz else open
    with opener(path, "rt", encoding="utf-8", errors="replace", newline="") as fh:
        for kind, body in iter_entries(fh):
            if kind in ("comment", "preamble"):
                continue
            if kind == "string":
                for name, value in parse_fields(body, macros, keep=None, has_key=False).items():
                    macros[name] = value
                continue
            index.add(parse_fields(body, macros, keep), keep_abstract)
    return index


# One parse per file per process, shared by every LocalBib (ingest and resolve each make one).
_PARSED: dict[tuple[str, int, int], _Index] = {}


def _index_for(bib: str) -> _Index | None:
    p = Path(bib)
    try:
        stat = p.stat()
    except OSError:
        return None
    if not p.is_file():
        return None
    key = (str(p.resolve()), stat.st_mtime_ns, stat.st_size)
    if key not in _PARSED:
        try:
            _PARSED[key] = build_index(p)
        except (OSError, EOFError, zlib.error):         # unreadable, damaged or cut short: as if it were not there
            _PARSED[key] = _Index()
    return _PARSED[key]


class LocalBib:
    """Lazily parsed lookup over the configured BibTeX files."""

    def __init__(self, bib_files: list[str]):
        self.bib_files = [str(b) for b in bib_files]
        self._indexes: list[_Index] | None = None

    def _load(self) -> list[_Index]:
        if self._indexes is None:
            self._indexes = [ix for ix in (_index_for(b) for b in self.bib_files) if ix is not None]
        return self._indexes

    def __len__(self) -> int:
        return sum(len(ix.records) for ix in self._load())

    def lookup(self, ids: Ids) -> Resolved | None:
        if not self.bib_files or ids.is_empty():
            return None
        ids = normalise_ids(ids)
        for index in self._load():
            n = index.find(ids)
            if n is not None:
                found = index.resolved(n)
                if found is not None:
                    return found
        return None
