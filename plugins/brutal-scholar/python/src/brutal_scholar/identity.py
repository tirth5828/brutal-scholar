"""Identity: one entry per work. WORKSTREAM A owns this file.

Lookup order: file hash, path, DOI (including alternative DOIs), arXiv ID,
ACL Anthology ID, OpenAlex ID, then a fuzzy title + first-author match.

Every identifier is stored in one normal form (see the `normalise_*` functions),
so two spellings of the same identifier always meet in the index.

The fuzzy step is deliberately cautious, because a wrong merge loses more than
a missed one: it needs a title similarity of FUZZY_MIN or more, a matching first
author's family name when both sides have one, the same numbers in both titles
("Part I" is not "Part II"), no word swapped, negated or added ("in Mice" is not
"in Rats"), and a title long enough to mean something.
"""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import unquote

from .model import Ids, Match

FUZZY_MIN = 92.0            # rapidfuzz ratio, 0 to 100
MIN_CONTENT_WORDS = 4       # a shorter title is never matched by similarity alone
WORD_MIN = 85.0             # how alike the words two titles do not share must be, taken together

# --- identifiers --------------------------------------------------------------------------

_DOI_URL = re.compile(r"^(?:https?://)?(?:dx\.|www\.)?doi\.org/+", re.I)
_DOI_LABEL = re.compile(r"^doi\s*[:=]?\s*(?=10\.|https?:|(?:dx\.|www\.)?doi\.org)", re.I)
_DOI_SHAPE = re.compile(r"^10\.\d+(?:\.\d+)*/\S+$")
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+)$", re.I)
_ACL_DOI = re.compile(r"^10\.18653/v1/(.+)$", re.I)

_ARXIV_URL = re.compile(r"^(?:https?://)?(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html|format|e-print|ps)/+", re.I)
_ARXIV_LABEL = re.compile(r"^arxiv\s*:\s*", re.I)
_ARXIV_NEW = re.compile(r"^(\d{4}\.\d{4,5})(?:v\d+)?$", re.I)
_ARXIV_OLD = re.compile(r"^([a-z][a-z-]*)(\.[a-z]{2})?/(\d{7})(?:v\d+)?$", re.I)

_ACL_URL = re.compile(r"^(?:https?://)?(?:www\.)?(?:aclanthology\.org|aclweb\.org/anthology)/+", re.I)
_OPENALEX = re.compile(r"(?:^|[/:])(w\d+)/?$", re.I)
_DBLP_URL = re.compile(r"^(?:https?://)?dblp(?:\.uni-trier\.de|\.org|\.dagstuhl\.de)/rec/+", re.I)

_PAIRS = {")": "(", "]": "[", "}": "{", ">": "<"}


def _printable(text: str) -> str:
    """Without control and invisible characters: an identifier lifted from a PDF can carry them."""
    return text if text.isascii() and text.isprintable() else "".join(
        ch for ch in text if ch in " \t\n" or unicodedata.category(ch)[0] not in "CZ")


def normalise_doi(doi: str | None) -> str | None:
    """`https://doi.org/10.1000/ABC.` -> `10.1000/abc`. None when it is not a DOI."""
    if not doi:
        return None
    d = str(doi).strip().strip("<>\"'").strip().lstrip("([{")       # a DOI starts with "10."; a bracket never opens one
    for _ in range(2):                       # "doi: https://doi.org/10..." carries both
        d = _DOI_LABEL.sub("", d)
        d = _DOI_URL.sub("", d)
    if "%" in d:
        d = unquote(d)
    d = _printable(d)
    d = d.split()[0].lower() if d.split() else ""
    while d:
        last = d[-1]
        if last in ".,;:'\"":
            d = d[:-1]
        elif last in _PAIRS and d.count(last) > d.count(_PAIRS[last]):
            d = d[:-1]                       # a bracket that closes the sentence, not the DOI
        else:
            break
    return d if _DOI_SHAPE.match(d) else None


def normalise_arxiv(arxiv: str | None) -> str | None:
    """`arXiv:1706.03762v5` -> `1706.03762`; `hep-th/9901001v2` -> `hep-th/9901001`. None when it is not an arXiv ID."""
    if not arxiv:
        return None
    a = _ARXIV_LABEL.sub("", _ARXIV_URL.sub("", str(arxiv).strip())).strip()
    a = re.sub(r"\.pdf$", "", a, flags=re.I).strip("/ ")
    m = _ARXIV_NEW.match(a)
    if m:
        return m.group(1)
    m = _ARXIV_OLD.match(a)
    if m:
        return f"{m.group(1).lower()}{(m.group(2) or '').upper()}/{m.group(3)}"
    return None


def normalise_acl(acl: str | None) -> str | None:
    """An ACL Anthology ID, lower-case, without the site's URL or `.pdf`."""
    if not acl:
        return None
    a = _ACL_URL.sub("", str(acl).strip())
    a = re.sub(r"\.pdf$", "", a.strip("/ "), flags=re.I).lower()
    return a if a and re.fullmatch(r"[a-z0-9][a-z0-9.\-]*", a) else None


def normalise_openalex(openalex: str | None) -> str | None:
    """`https://openalex.org/W123` -> `W123`. None when it is not a work ID."""
    if not openalex:
        return None
    m = _OPENALEX.search(str(openalex).strip())
    return "W" + m.group(1)[1:] if m else None


def normalise_dblp(dblp: str | None) -> str | None:
    if not dblp:
        return None
    d = re.sub(r"\.html$", "", _DBLP_URL.sub("", _printable(str(dblp)).strip()), flags=re.I).strip("/ ")
    return d or None


def normalise_ids(ids: Ids) -> Ids:
    """Every identifier in its normal form, with arXiv and ACL DOIs moved to their own keys.

    An arXiv DOI (`10.48550/arXiv.<id>`) names the preprint, not the work, so it
    leaves the DOI slots. An ACL DOI (`10.18653/v1/<id>`) is the paper's own DOI:
    it fills the ACL key and stays as the DOI.
    """
    arxiv = normalise_arxiv(ids.arxiv)
    acl = normalise_acl(ids.acl)
    primary: str | None = None
    alts: list[str] = []
    for i, raw in enumerate([ids.doi, *(ids.alt_dois or [])]):
        d = normalise_doi(raw)
        if not d:
            continue
        m = _ARXIV_DOI.match(d)
        if m and normalise_arxiv(m.group(1)):
            arxiv = arxiv or normalise_arxiv(m.group(1))
            continue
        m = _ACL_DOI.match(d)
        if m:
            acl = acl or normalise_acl(m.group(1))
        if i == 0:
            primary = d
        elif d not in alts:
            alts.append(d)
    if primary is None and alts:             # the DOI slot held an arXiv DOI or nothing usable
        primary = alts.pop(0)
    return Ids(doi=primary, alt_dois=[d for d in alts if d != primary], arxiv=arxiv, acl=acl,
               openalex=normalise_openalex(ids.openalex), dblp=normalise_dblp(ids.dblp))


def norm_path(path: str) -> str:
    return path.replace("\\", "/").casefold()


def _arxiv_key(arxiv: str) -> str:
    """`math.GT/0309136` and `math/0309136` are one paper: the lookup key drops the subject class."""
    return re.sub(r"^([a-z-]+)\.[A-Z]{2}/", r"\1/", arxiv)


# --- titles and names ---------------------------------------------------------------------

_FOLD = str.maketrans({"ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ß": "ss", "æ": "ae", "Æ": "AE",
                       "œ": "oe", "Œ": "OE", "þ": "th", "Þ": "Th", "ð": "d", "Ð": "D", "ı": "i"})
_STOP = frozenset("a an and are as at be by for from in into is of on or the to via with".split())
_ROMAN = re.compile(r"^(?=[ivx])x{0,3}(?:ix|iv|v?i{0,3})$")        # i .. xxxix
_NUMBER_WORDS = frozenset("one two three four five six seven eight nine ten "
                          "first second third fourth fifth sixth seventh eighth ninth tenth".split())
_NAME_SUFFIX = frozenset({"jr", "sr", "ii", "iii", "iv"})


def ascii_fold(text: str | None) -> str:
    """Accents and ligatures folded to plain ASCII letters; anything else is dropped."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", str(text).translate(_FOLD))
    return text.encode("ascii", "ignore").decode("ascii")


def title_key(title: str | None) -> str:
    """A title reduced to lower-case ASCII words with single spaces: what similarity is measured on."""
    return " ".join(re.findall(r"[a-z0-9]+", ascii_fold(title).lower()))


def content_words(key: str) -> list[str]:
    return [w for w in key.split() if w not in _STOP]


def number_signature(key: str) -> tuple[str, ...]:
    """The numbers a title carries: digits, roman numerals up to 39, and number words.

    Two titles with different signatures are different works however alike they read.
    """
    return tuple(sorted(w for w in key.split()
                        if any(c.isdigit() for c in w) or _ROMAN.match(w) or w in _NUMBER_WORDS))


def _left_over(words: list[str], other: list[str]) -> list[str]:
    """The words of one title that the other title does not have, in order."""
    pool: dict[str, int] = {}
    for w in other:
        pool[w] = pool.get(w, 0) + 1
    out = []
    for w in words:
        if pool.get(w, 0) > 0:
            pool[w] -= 1
        else:
            out.append(w)
    return out


def same_wording(key_a: str, key_b: str) -> bool:
    """Whether two similar titles differ only in spelling, not in a word.

    A long title stays 92% similar when one word is swapped ("in Mice" for "in
    Rats"), negated ("Supervised", "Unsupervised") or added ("Erratum:", "not").
    So the words one title has and the other lacks are compared on their own:
    they must read as the same text (a plural, a spelling variant, a typo, a word
    split by a line break) and begin alike.
    """
    from rapidfuzz import fuzz
    a, b = content_words(key_a), content_words(key_b)
    rest_a, rest_b = "".join(_left_over(a, b)), "".join(_left_over(b, a))
    if not rest_a and not rest_b:
        return True
    return rest_a[:3] == rest_b[:3] and fuzz.ratio(rest_a, rest_b) >= WORD_MIN


def _name_words(name: str | None) -> tuple[list[str], list[str]]:
    """(the words of the family part, every word of the name), ASCII and lower-case."""
    s = ascii_fold(name).lower()
    family_part = s.split(",")[0] if "," in s else s
    words = [w for w in re.findall(r"[a-z]+", s) if w not in _NAME_SUFFIX]
    family = [w for w in re.findall(r"[a-z]+", family_part) if w not in _NAME_SUFFIX]
    return family, words


def family_name(name: str | None) -> str:
    """`Ashish Vaswani`, `Vaswani, Ashish` and `A. Vaswani` all give `vaswani`. Empty when unknown."""
    family, _ = _name_words(name)
    return family[-1] if family else ""


def same_family_name(a: str | None, b: str | None) -> bool | None:
    """Whether two author names share a family name. None when either is unknown.

    Lenient about word order (`Vaswani A` meets `Ashish Vaswani`), since sources
    disagree on which part of a name comes first.
    """
    fa, wa = _name_words(a)
    fb, wb = _name_words(b)
    if not fa or not fb:
        return None
    if fa[-1] == fb[-1]:
        return True
    return (len(fa[-1]) > 1 and fa[-1] in wb) or (len(fb[-1]) > 1 and fb[-1] in wa)


# --- the index ----------------------------------------------------------------------------

class IdentityIndex:
    """In-memory lookup over the store's entries. Rebuilt on demand; cheap at library scale.

    A redirect tombstone (an entry with `merged_into`) is indexed as an alias: its
    identifiers answer with the surviving entry's id, so an identifier that lost
    its slot in a merge still finds the work.
    """

    def __init__(self, store):
        self.store = store
        self.refresh()

    # -- building ------------------------------------------------------------------
    def refresh(self) -> None:
        self._sha1, self._path, self._doi, self._arxiv, self._acl, self._openalex = {}, {}, {}, {}, {}, {}
        self._titles: dict[str, str] = {}                 # entry id -> title key
        self._facts: dict[str, tuple] = {}                # entry id -> (number signature, first author, arxiv, acl)
        self._owned: dict[str, list[tuple[dict, str]]] = {}
        try:
            entries = self.store.iter_entries(include_merged=True)
        except TypeError:                                 # a stand-in store without the keyword
            entries = self.store.iter_entries()
        for e in entries:
            self.add(e)

    def add(self, e) -> None:
        """Index an entry, replacing whatever the index held for it before."""
        self.remove(e.id)
        target = e.id
        if e.merged_into:
            target = self._survivor(e)
            if not target or target == e.id:
                return
        owned: list[tuple[dict, str]] = []

        def claim(table: dict, key: str | None) -> None:
            if key and key not in table:                  # the first entry to hold a key keeps it
                table[key] = target
                owned.append((table, key))

        for f in e.files:
            claim(self._sha1, (f.sha1 or "").lower())
            claim(self._path, norm_path(f.path))
        ids = e.ids
        for d in [ids.doi, *(ids.alt_dois or [])]:
            claim(self._doi, d)
        if ids.arxiv:
            claim(self._arxiv, _arxiv_key(ids.arxiv))
        claim(self._acl, ids.acl)
        claim(self._openalex, ids.openalex)
        self._owned[e.id] = owned
        if not e.merged_into:
            key = title_key(e.title)
            if key:
                self._titles[e.id] = key
                self._facts[e.id] = (number_signature(key), e.authors[0].name if e.authors else None,
                                     ids.arxiv, ids.acl)

    def remove(self, entry_id: str) -> None:
        """Forget an entry (after a merge, remove the dropped id and add the kept entry again)."""
        for table, key in self._owned.pop(entry_id, ()):
            table.pop(key, None)
        self._titles.pop(entry_id, None)
        self._facts.pop(entry_id, None)

    def _survivor(self, e) -> str | None:
        try:
            return self.store.get(e.id).id
        except Exception:
            return None

    # -- lookup --------------------------------------------------------------------
    def find(self, ids: Ids | None = None, *, sha1: str | None = None, path: str | None = None,
             title: str | None = None, first_author: str | None = None) -> Match | None:
        if sha1 and sha1.lower() in self._sha1:
            return Match(self._sha1[sha1.lower()], "sha1")
        if path and norm_path(path) in self._path:
            return Match(self._path[norm_path(path)], "path")
        if ids is not None:
            ids = normalise_ids(ids)
            for d in [ids.doi, *ids.alt_dois]:
                if d and d in self._doi:
                    return Match(self._doi[d], "doi")
            if ids.arxiv and _arxiv_key(ids.arxiv) in self._arxiv:
                return Match(self._arxiv[_arxiv_key(ids.arxiv)], "arxiv")
            if ids.acl and ids.acl in self._acl:
                return Match(self._acl[ids.acl], "acl")
            if ids.openalex and ids.openalex in self._openalex:
                return Match(self._openalex[ids.openalex], "openalex")
        if title:
            return self._fuzzy(title, first_author, ids)
        return None

    def _fuzzy(self, title: str, first_author: str | None, ids: Ids | None) -> Match | None:
        key = title_key(title)
        if len(content_words(key)) < MIN_CONTENT_WORDS or not self._titles:
            return None
        from rapidfuzz import fuzz, process      # imported here: the rest of the module needs no dependency
        numbers = number_signature(key)
        for _choice, score, entry_id in process.extract(key, self._titles, scorer=fuzz.ratio,
                                                        score_cutoff=FUZZY_MIN, limit=None):
            their_numbers, their_author, their_arxiv, their_acl = self._facts[entry_id]
            if their_numbers != numbers:
                continue                          # "Part I" against "Part II", "2023" against "2024"
            if not same_wording(key, self._titles[entry_id]):
                continue                          # "in Mice" against "in Rats", "Erratum: ..." against the paper
            if same_family_name(first_author, their_author) is False:
                continue
            if ids is not None and (
                    (ids.arxiv and their_arxiv and _arxiv_key(ids.arxiv) != _arxiv_key(their_arxiv))
                    or (ids.acl and their_acl and ids.acl != their_acl)):
                continue                          # two different arXiv or ACL records are two works
            return Match(entry_id, "fuzzy", round(score / 100.0, 4))
        return None
