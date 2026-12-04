"""Which kind is an entry? WORKSTREAM B owns this file.

Author identity (the researcher's IDs and every name spelling they publish under)
decides own paper versus draft. A match by name alone is never assumed: it comes
back unconfirmed, for the researcher to confirm.

    decide_kind(authors, has_public_record=..., identity=...)   -> (kind, confirmed)
    name_matches(name, identity)                                -> bool
    parse_author_lines(lines, identity=None)                    -> list[Author]

The decision, in order:

1. An empty identity (no name, ORCID or OpenAlex author ID)        -> ("reference", True)
2. An author carries the researcher's ORCID or OpenAlex author ID  -> own work, confirmed
3. An author's name matches one of the researcher's spellings      -> own work, NOT confirmed
   (an author who carries a different ORCID is a namesake and does not count)
4. No author is known (none, or only "Anonymous" placeholders) and the file sits
   in a LaTeX project with no public record                        -> ("draft", False): ask
5. Otherwise                                                       -> ("reference", True)

Own work with a public record is an "own-paper"; without one it is a "draft".
Name matching errs toward a match, because a name match only ever asks a question.
"""
from __future__ import annotations

import re
import unicodedata

from .config import AuthorIdentity
from .model import Author, Kind

# ---------------------------------------------------------------------------
# IDs
# ---------------------------------------------------------------------------
_ORCID = re.compile(r"(\d{4})-?(\d{4})-?(\d{4})-?(\d{3}[\dXx])(?!\d)")
_OPENALEX_AUTHOR = re.compile(r"(?<![A-Za-z0-9])[Aa](\d{4,})(?!\d)")


def norm_orcid(value: str | None) -> str | None:
    """"https://orcid.org/0000-0002-1825-0097" or "0000000218250097" -> "0000-0002-1825-0097"."""
    m = _ORCID.search(str(value)) if value else None
    return "-".join(m.groups()).upper() if m else None


def norm_openalex_author(value: str | None) -> str | None:
    """"https://openalex.org/A5023888391" or "a5023888391" -> "A5023888391"."""
    m = _OPENALEX_AUTHOR.search(str(value)) if value else None
    return "A" + m.group(1) if m else None


def identity_is_empty(identity: AuthorIdentity | None) -> bool:
    if identity is None:
        return True
    return not (any((n or "").strip() for n in identity.names or [])
                or norm_orcid(identity.orcid) or norm_openalex_author(identity.openalex))


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------
_PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "di", "da", "dos", "du", "la", "le",
              "bin", "ibn", "al", "el", "ter", "ten", "af", "av", "zu"}
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "phd", "md", "dr", "prof", "professor", "msc", "bsc", "mr", "mrs", "ms"}
_TRANSLIT = str.maketrans({"ø": "o", "đ": "d", "ł": "l", "ı": "i", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe",
                           "ß": "ss"})
_NAME_NOISE = re.compile(r"\S+@\S+|\([^)]*\)|[\d*†‡§¶‖♠♣♥♦#∗⋆★☆✉^~|¹²³⁰-₟]+")


def _fold(text: str) -> str:
    """Case, accents and special letters removed: "Jürgen Ørsted" -> "jurgen orsted"."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return text.casefold().translate(_TRANSLIT)


def _given_tokens(part: str, mixed: bool) -> list[str]:
    """Given names as folded tokens; "J.-P." becomes ["j", "p"].

    `mixed`: the whole name is not written in capitals, so a short all-capitals
    word is a set of initials ("TR Joshi") and not a name ("BO LI").
    """
    out: list[str] = []
    for w in (w for w in re.split(r"[\s.\-]+", part) if w):
        f = re.sub(r"[^\w]|_", "", _fold(w))
        if not f or f in _SUFFIXES:
            continue
        if mixed and w.isupper() and 2 <= len(w) <= 3 and w.isalpha():
            out.extend(f)                      # compact initials next to a spelled-out name: "TR Joshi"
        else:
            out.append(f)
    return out


def _family_tokens(part: str) -> list[str]:
    """Family names as folded tokens; a hyphenated family name stays one token."""
    out = []
    for w in part.replace(".", " ").split():
        f = re.sub(r"[^\w]|_", "", _fold(w))
        if f and f not in _SUFFIXES:
            out.append(f)
    return out


def _parses(name: str) -> list[tuple[list[str], list[str]]]:
    """Every plausible (given tokens, family tokens) reading of a written name."""
    raw = _NAME_NOISE.sub(" ", name or "").strip(" ,;")
    if not raw:
        return []
    mixed = any(w.isalpha() and not w.isupper() for w in re.split(r"[\s.,\-]+", raw))
    if "," in raw:
        head, _, tail = raw.partition(",")
        given = _given_tokens(tail.replace(",", " "), mixed)
        if given:                                   # "Joshi, Tirth"; "Smith, Jr." falls through
            return [(given, _family_tokens(head))]
        raw = head
    words = raw.replace(".", ". ").split()
    words = [w for w in words if _fold(w).strip(".") not in _SUFFIXES]
    if not words:
        return []
    if len(words) == 1:
        return [([], _family_tokens(words[0]))]
    out = [(_given_tokens(" ".join(words[:-1]), mixed), _family_tokens(words[-1]))]
    last = words[-1].strip(".")
    if last.isupper() and last.isalpha() and len(last) <= 3 and not words[0].isupper():
        # "Joshi TR" (family name first, then initials) is as likely as "Bo LI"
        out.append((list(_fold(last)), _family_tokens(" ".join(words[:-1]))))
    return out


def _plain_tokens(name: str) -> list[str]:
    words = re.split(r"[\s.,\-]+", _NAME_NOISE.sub(" ", name or ""))
    return sorted(t for t in (re.sub(r"[^\w]|_", "", _fold(w)) for w in words) if t and t not in _SUFFIXES)


def _compatible(a: str, b: str) -> bool:
    return a == b or (len(a) == 1 and b.startswith(a)) or (len(b) == 1 and a.startswith(b))


def _given_match(g1: list[str], g2: list[str]) -> bool:
    """First names must agree (or one is the other's initial); middle names only when both give them."""
    if not g1 or not g2:
        return not g1 and not g2
    return all(_compatible(a, b) for a, b in zip(g1, g2))


def _reading_match(a: tuple[list[str], list[str]], b: tuple[list[str], list[str]]) -> bool:
    (g1, f1), (g2, f2) = a, b
    if not f1 or not f2:
        return False
    if f1 != f2:
        # "Garcia Marquez, Gabriel" against "Gabriel Garcia Marquez": one family name ends with the other
        (gs, fs), (gl, fl) = ((g1, f1), (g2, f2)) if len(f1) < len(f2) else ((g2, f2), (g1, f1))
        if len(fs) == len(fl) or fl[-len(fs):] != fs:
            return False
        extra = fl[:-len(fs)]
        if gs[-len(extra):] == extra:
            gs = gs[:-len(extra)]
        g1, g2 = gs, gl
    return _given_match(g1, g2)


def _names_match(a: str, b: str) -> bool:
    pa, pb = _parses(a), _parses(b)
    if not pa or not pb:
        return False
    if any(_reading_match(x, y) for x in pa for y in pb):
        return True
    # the same full words in another order: "Wu Di" and "Di Wu"
    ta, tb = _plain_tokens(a), _plain_tokens(b)
    return len(ta) >= 2 and ta == tb and all(len(t) > 1 for t in ta)


def name_matches(name: str, identity: AuthorIdentity) -> bool:
    """Is `name` one of the researcher's spellings, give or take case, accents, initials and name order?

    "T. Joshi", "Joshi, Tirth", "TIRTH JOSHI" and "Tirth R. Joshi" all match
    "Tirth Joshi"; "Tanya Joshi" and "Tirth Shah" do not. A family name alone
    never matches a full name.
    """
    if identity is None or not name or not name.strip():
        return False
    return any(_names_match(name, spelling) for spelling in identity.names or [] if (spelling or "").strip())


# ---------------------------------------------------------------------------
# The decision
# ---------------------------------------------------------------------------
_PLACEHOLDER = re.compile(r"\banonym|\bauthors? names?\b|\bunder review\b|\bsubmission\b", re.I)


def decide_kind(authors: list[Author], *, has_public_record: bool, identity: AuthorIdentity,
                is_latex_project: bool = False) -> tuple[Kind, bool]:
    """Return (kind, confirmed). See the module docstring for the order of the rules.

    `has_public_record`: a source knows the work (it is published or posted).
    `is_latex_project`: the file sits in a folder with `.tex` and `.bib` files.
    `confirmed=False` means: ask the researcher before treating the kind as settled.
    """
    if identity_is_empty(identity):
        return "reference", True
    own: Kind = "own-paper" if has_public_record else "draft"
    my_orcid = norm_orcid(identity.orcid)
    my_openalex = norm_openalex_author(identity.openalex)
    authors = [a for a in (authors or []) if a is not None]
    for a in authors:
        if (my_orcid and norm_orcid(a.orcid) == my_orcid) or \
                (my_openalex and norm_openalex_author(a.openalex) == my_openalex):
            return own, True
    for a in authors:
        their_orcid = norm_orcid(a.orcid)
        if my_orcid and their_orcid and their_orcid != my_orcid:
            continue                        # a namesake with their own ORCID
        if name_matches(a.name, identity):
            return own, False
    known = [a for a in authors if (a.name or "").strip() and not _PLACEHOLDER.search(a.name)]
    if not known and is_latex_project and not has_public_record:
        return "draft", False
    return "reference", True


# ---------------------------------------------------------------------------
# Raw author lines from page 1 -> authors
# ---------------------------------------------------------------------------
_EMAIL = re.compile(r"\{[^}]*\}\s*@\s*\S+|\S+@\S+")
_URL = re.compile(r"(?:https?://|www\.)\S+|\b10\.\d{4,9}/\S+|\bdoi:\s*\S+|\barXiv:\S+", re.I)
_PAREN = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_MARKS = re.compile(r"[*†‡§¶‖♠♣♥♦♯#∗⋆★☆✉✝↑°^~|/\\¹²³⁰-₟]+|\d+")
_SEPARATORS = re.compile(r"\s*(?:[,;&·•]|\band\b|\s{3,})\s*", re.I)
_NAME_TOKEN = re.compile(r"[^\W\d_](?:[^\W\d_]|['’.\-])*")
_AFFILIATION = {
    "university", "universite", "universitat", "universidad", "universita", "institute", "institut", "department",
    "dept", "school", "college", "laboratory", "laboratories", "lab", "labs", "center", "centre", "research",
    "academy", "faculty", "hospital", "inc", "ltd", "llc", "gmbh", "corp", "corporation", "company", "technologies",
    "technology", "science", "sciences", "engineering", "group", "team", "foundation", "google", "microsoft",
    "facebook", "meta", "amazon", "openai", "deepmind", "nvidia", "ibm", "apple", "intel", "samsung", "huawei",
    "tencent", "alibaba", "baidu", "adobe", "brain", "anonymous", "author", "authors", "abstract",
    "contribution", "corresponding", "equal", "email", "proceedings", "conference", "workshop", "journal",
    "preprint", "review", "submission", "published", "usa", "uk",
}
_MAX_AUTHORS = 60


def _tidy_word(word: str) -> str:
    """Drop a sentence's punctuation but keep an initial's dot: "Smith." -> "Smith"; "A." and "J.-P." stay."""
    word = word.strip(":").lstrip(".")
    if word.endswith(".") and "." not in word[:-1] and len(word) > 3:
        word = word[:-1]
    return word


def _is_name_token(word: str) -> bool:
    if not _NAME_TOKEN.fullmatch(word) or len(word) > 25:
        return False
    return word[0].isupper() or word.lower() in _PARTICLES


def _is_initial(word: str) -> bool:
    return len(word.rstrip(".")) == 1


def _split_run(words: list[str]) -> list[list[str]]:
    """Cut a run of name words with no separator into names: First [initials, particles] Last."""
    if len(words) < 4:
        return [words]
    names, i = [], 0
    while i < len(words):
        j = i + 1
        while j < len(words) - 1 and (_is_initial(words[j]) or words[j].lower() in _PARTICLES):
            j += 1
        names.append(words[i:j + 1])
        i = j + 1
    return names


def _runs(words: list[str], identity: AuthorIdentity | None) -> list[tuple[bool, list[str]]]:
    """Cut a segment into runs of words; a run that is one of the researcher's spellings is marked True."""
    runs: list[tuple[bool, list[str]]] = []
    rest: list[str] = []
    i = 0
    while i < len(words):
        hit = 0
        if identity is not None:
            for size in (4, 3, 2):
                window = words[i:i + size]
                if len(window) == size and all(_is_name_token(w) for w in window) \
                        and name_matches(" ".join(window), identity):
                    hit = size
                    break
        if hit:
            if rest:
                runs.append((False, rest))
                rest = []
            runs.append((True, words[i:i + hit]))
            i += hit
        else:
            rest.append(words[i])
            i += 1
    if rest:
        runs.append((False, rest))
    return runs


def parse_author_lines(lines: list[str], identity: AuthorIdentity | None = None) -> list[Author]:
    """Authors from the raw lines between a paper's title and its abstract (`Probe.author_lines`).

    Each line is split on commas, semicolons, "and", "&" and affiliation marks;
    emails, links, digits and bracketed text are dropped; pieces that are not
    shaped like a person's name (affiliations, one word, lower-case text) are
    dropped. Names written with no separator ("Ada Example Bo Sample") are cut
    as First [initials] Last. With `identity`, a run of words that matches one of
    the researcher's spellings is always kept whole, so the kind decision does
    not depend on how the rest of the line was cut.

    Best effort: the result may hold a stray affiliation and may miss a name. It
    feeds `decide_kind`; metadata from a source, when there is any, is better.
    """
    found: list[str] = []
    for line in lines or []:
        text = _EMAIL.sub(" , ", str(line))
        text = _URL.sub(" , ", text)
        text = _PAREN.sub(" , ", text)
        text = _MARKS.sub(" , ", text)
        for segment in _SEPARATORS.split(text):
            words = [w for w in (_tidy_word(w) for w in segment.split()) if w]
            for mine, run in _runs(words, identity):
                if mine:
                    found.append(" ".join(run))
                elif len(run) >= 2 and all(_is_name_token(w) for w in run) \
                        and not any(_fold(w).strip(".") in _AFFILIATION for w in run):
                    found.extend(" ".join(n) for n in _split_run(run) if len(n) >= 2)
    out: list[Author] = []
    seen: set[str] = set()
    for name in found:
        key = _fold(name)
        if key not in seen:
            seen.add(key)
            out.append(Author(name=name))
        if len(out) >= _MAX_AUTHORS:
            break
    return out
