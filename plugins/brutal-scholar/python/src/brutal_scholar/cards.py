"""Summary cards: one card.md per entry, checked against the entry's own text. WORKSTREAM K1 owns this file.

    library/<slug>/card.md    front matter: entry, slug, text_version (<file key>.<parser>), text_sha1,
                              pages, date; body: exactly ## Problem, ## Method, ## Results, ## Limits,
                              ## Key quotes, in that order
    state/cards.jsonl         one line per card saved: at, date (local), entry, slug, text_version

The library-card skill writes a card (that takes judgment); this module only queues, checks and stores it:

    budget(paths, config)            cards left today: card_daily_budget less today's lines in the log
    queue(paths, config, n)          entries that need a card, most useful first
    save(paths, config, ref, text)   check a card and write card.md; counts one card
    show(paths, ref)                 the card, and whether it is current with the entry's text
    card_text(paths, entry)          the text a card is built from and checked against
    pages_of(markdown)               that text's pages, page 1 first

The text of a card is the entry's page-anchored extracted text (`contracts.PAGE_MARK`): the newest copy
of the paper first, then the parser preference. Text without page marks (arXiv HTML) cannot anchor a
quote, so an entry that has only such text gets no card. A card is current while its `text_version`
and `text_sha1` match that text; a new version of the paper, or the same version extracted again
differently, puts the entry back in the queue.

A key quote is kept only when it is on the page it cites. Both sides are compared as letters and digits
only, after NFKC and case folding, so line breaks, hyphenation, ligatures, curly quotes and dashes from
the PDF do not matter; an ellipsis splits a quote into parts that must appear in that order.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date
from pathlib import Path

from .contracts import PARSER_PREFERENCE, TEXT_KEY_LEN
from .errors import EXIT_USAGE, BSError
from .fsutil import append_jsonl, read_text
from .journal import norm_path, read_jsonl_tolerant
from .model import TextRef, now_iso, shown_path
from .records import BadRecord, split_front_matter, write_record
from .safety import NAME_MAX, TITLE_MAX, clean
from .text import has_page_marks, split_pages

CARD_FILE = "card.md"
SECTIONS = ("Problem", "Method", "Results", "Limits", "Key quotes")
CARD_MAX = 12_000              # characters in a whole card: a card is read in a minute
QUOTES_MIN, QUOTES_MAX = 1, 12
QUOTE_MAX = 600                # characters in one quote
QUOTE_MIN = 20                 # letters and digits in one quote: shorter matches anywhere
SECTION_SHOWN = 3000
HEAD_CHARS = 4096              # enough of a text file to see its first page mark

SECTIONS_FIX = ("Write the card with exactly these sections, each a `## ` heading, in this order: "
                + ", ".join(f"## {s}" for s in SECTIONS)
                + ". Nothing goes before ## Problem, no section is empty, and no other section is added.")
QUOTES_FIX = ('Copy each key quote word for word from the page it cites, one per line, as - "the exact words" '
              "(p. N). N is the number in the page mark <!-- page N --> above the passage in the text file, "
              "not the page number printed on the paper. Fix or drop each quote named, then save again.")


class CardInvalid(BSError):
    """The card does not have the agreed shape, or a quote is not where it says."""
    code = "CARD_INVALID"
    exit_code = EXIT_USAGE


class BudgetSpent(BSError):
    code = "CARD_BUDGET_SPENT"


class NoText(BSError):
    code = "NO_TEXT"


class TextChanged(BSError):
    code = "TEXT_CHANGED"


# --------------------------------------------------------------------------- the budget


def _today() -> str:
    return date.today().isoformat()            # the researcher's local date


def budget(paths, config, today: str | None = None) -> dict:
    """Cards left today: `card_daily_budget` less the cards saved on today's local date."""
    today = today or _today()
    try:
        daily = max(0, int(config.card_daily_budget))
    except (TypeError, ValueError):
        daily = 0
    records, _ = read_jsonl_tolerant(paths.card_log)
    used = sum(1 for r in records if str(r.get("date") or "") == today)
    return {"date": today, "daily": daily, "used": used, "left": max(0, daily - used)}


# --------------------------------------------------------------------------- the text a card is built from


def _head(path: Path) -> str | None:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(HEAD_CHARS)
    except OSError:
        return None


def _pick(paths, entry) -> tuple[Path, str, str] | None:
    """(file, key, parser) of the entry's page-anchored text: newest copy of the paper first."""
    tdir = paths.library / entry.slug / "text"
    if not tdir.is_dir():
        return None
    order = [(f.sha1 or "")[:TEXT_KEY_LEN] for f in reversed(entry.files)]
    found = []
    for p in tdir.glob("*.md"):
        key, _, rest = p.name.partition(".")
        parser = rest[:-3]
        if parser in PARSER_PREFERENCE:
            found.append((order.index(key) if key in order else len(order), PARSER_PREFERENCE.index(parser), p.name,
                          p, key, parser))
    for *_, p, key, parser in sorted(found):
        head = _head(p)
        if head and has_page_marks(head):
            return p, key, parser
    return None


def _read(pick: tuple[Path, str, str] | None) -> TextRef | None:
    if pick is None:
        return None
    p, key, parser = pick
    try:
        return TextRef(path=str(p), key=key, parser=parser, markdown=read_text(p))
    except (OSError, UnicodeError):
        return None


def card_text(paths, entry) -> TextRef | None:
    """The text a card of this entry is built from and checked against, or None."""
    return _read(_pick(paths, entry))


def pages_of(markdown: str) -> list[str]:
    """The pages of page-anchored text, page 1 first; [] for text without page marks."""
    return split_pages(markdown) if has_page_marks(markdown) else []


def version_of(ref: TextRef) -> str:
    return f"{ref.key}.{ref.parser}"


def sha1_of(markdown: str) -> str:
    return hashlib.sha1(markdown.encode("utf-8", errors="replace")).hexdigest()


def text_info(ref: TextRef) -> dict:
    """What the skill needs to read the text and name it in the card."""
    return {"path": shown_path(Path(ref.path).as_posix()), "version": version_of(ref), "sha1": sha1_of(ref.markdown),
            "pages": len(pages_of(ref.markdown))}


# --------------------------------------------------------------------------- the state of a card


def card_path(paths, entry) -> Path:
    return paths.library / entry.slug / CARD_FILE


def _card_meta(path: Path) -> tuple[dict, str]:
    try:
        raw = read_text(path)
    except (OSError, UnicodeError):
        return {}, ""
    try:
        return split_front_matter(raw)
    except BadRecord:
        return {}, raw


def _state(meta: dict, pick, ref: TextRef | None = None) -> str:
    """current | older-version | text-changed | no-text, for a card whose front matter is `meta`."""
    if pick is None:
        return "no-text"
    p, key, parser = pick
    if str(meta.get("text_version") or "") != f"{key}.{parser}":
        return "older-version"
    ref = ref or _read(pick)
    if ref is None or str(meta.get("text_sha1") or "") != sha1_of(ref.markdown):
        return "text-changed"
    return "current"


# --------------------------------------------------------------------------- the queue


def _quarantined(paths) -> tuple[set[str], set[str]]:
    records, _ = read_jsonl_tolerant(paths.quarantine)
    held_paths = {norm_path(r["path"]) for r in records if isinstance(r.get("path"), str) and r.get("path")}
    held_sha1 = {r["sha1"].lower() for r in records if isinstance(r.get("sha1"), str) and r.get("sha1")}
    return held_paths, held_sha1


def _held(entry, held_paths: set[str], held_sha1: set[str]) -> bool:
    """Is a copy of this entry's paper waiting in the quarantine?"""
    for f in entry.files:
        if (f.sha1 or "").lower() in held_sha1:
            return True
        if not f.missing and norm_path(f.path) in held_paths:
            return True
    return False


def _priority(entry) -> int:
    """Drafts and confirmed own papers first, then own papers known by a name match only, then the rest."""
    if entry.kind == "draft" or (entry.kind == "own-paper" and entry.kind_confirmed):
        return 0
    return 1 if entry.kind == "own-paper" else 2


def _recency(entry) -> str:
    return max(str(entry.touched or ""), str(entry.created or ""))


def _item(entry, ref: TextRef, reason: str) -> dict:
    s = entry.summary()
    return {"id": s["id"], "slug": s["slug"], "kind": s["kind"], "title": s["title"], "authors": s["authors"][:3],
            "year": s["year"], "reason": reason, "text": text_info(ref)}


def queue(paths, config, n: int = 10, today: str | None = None) -> dict:
    """Entries that need a card: no card yet, or a card built from another text. Most useful first."""
    from .store import Store
    store = Store(paths)
    entries = sorted(store.iter_entries(), key=lambda e: e.slug)
    entries.sort(key=_recency, reverse=True)
    entries.sort(key=_priority)
    held_paths, held_sha1 = _quarantined(paths)
    items: list[dict] = []
    waiting = quarantined = 0
    for entry in entries:
        if _held(entry, held_paths, held_sha1):
            quarantined += 1
            continue
        pick = _pick(paths, entry)
        if pick is None:
            continue
        path = card_path(paths, entry)
        reason = "no-card" if not path.is_file() else _state(_card_meta(path)[0], pick)
        if reason == "current":
            continue
        waiting += 1
        if len(items) < n:
            ref = _read(pick)
            if ref is not None:
                items.append(_item(entry, ref, reason))
    return {"budget": budget(paths, config, today), "waiting": waiting, "shown": len(items),
            "quarantined": quarantined, "entries": items}


# --------------------------------------------------------------------------- checking a card

_HEADING = re.compile(r"^(#{1,2})[ \t]+(.*?)[ \t#]*$")
_BULLET = re.compile(r"^\s*(?:[-*+>]|\d{1,2}[.)])\s+")
_PAGE_REF = re.compile(r"(?<![A-Za-z])p\.\s*(\d{1,4})(?!\d)", re.I)
_ELLIPSIS = re.compile(r"\[?\s*(?:…|\.\s*\.\s*\.)\s*\]?")
_OPEN, _CLOSE = '"“', '"”'
_NAMES = {s.casefold(): s for s in SECTIONS}


def _section_name(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip().rstrip(":").strip()).casefold()


def split_sections(body: str) -> tuple[str, list[tuple[str, str]]]:
    """(text before the first heading, [(heading, text)]) for `#` and `##` headings."""
    pre: list[str] = []
    out: list[tuple[str, list[str]]] = []
    for line in body.splitlines():
        m = _HEADING.match(line)
        if m:
            out.append((m.group(2), []))
        elif out:
            out[-1][1].append(line)
        else:
            pre.append(line)
    return "\n".join(pre).strip(), [(name, "\n".join(lines).strip()) for name, lines in out]


def _sections(body: str) -> tuple[dict[str, str], list[str]]:
    """The five sections by their names, and the problems with the card's shape."""
    problems: list[str] = []
    pre, found = split_sections(body)
    if pre:
        problems.append("there is text before the first section")
    sections: dict[str, str] = {}
    for raw, text in found:
        name = _NAMES.get(_section_name(raw))
        if name is None:
            problems.append(f"{clean(raw, 60)!r} is not one of the sections")
        elif name in sections:
            problems.append(f"the section {name} appears twice")
        elif not text:
            problems.append(f"the section {name} is empty")
            sections[name] = text
        else:
            sections[name] = text
    for name in SECTIONS:
        if name not in sections:
            problems.append(f"the section {name} is missing")
    return sections, problems


def _items(section: str) -> list[str]:
    """One item per bullet; a line that does not start a bullet continues the one before it."""
    items: list[str] = []
    open_item = False
    for line in section.splitlines():
        if not line.strip():
            open_item = False
            continue
        m = _BULLET.match(line)
        if m or not open_item:
            items.append(line[m.end():].strip() if m else line.strip())
            open_item = True
        else:
            items[-1] += " " + line.strip()
    return items


def parse_quote(item: str) -> tuple[str | None, int | None, str | None]:
    """(the quoted words, the page, a problem) from one line such as `"the words" (p. 4)`."""
    start = next((i for i, ch in enumerate(item) if ch in _OPEN), -1)
    end = max(item.rfind(ch) for ch in _CLOSE)
    if start < 0 or end <= start:
        return None, None, 'has no quotation marks around the words'
    words = item[start + 1:end].strip()
    pages = _PAGE_REF.findall(item[:start] + " " + item[end + 1:])
    if not pages:
        return words, None, "names no page"
    if len(set(pages)) > 1:
        return words, None, "names more than one page"
    return words, int(pages[0]), None


def skeleton(text: str) -> str:
    """Letters and digits only, after NFKC and case folding: what a quote and a page are compared by."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text or "").casefold() if ch.isalnum())


def _parts(words: str) -> list[str]:
    return [s for s in (skeleton(p) for p in _ELLIPSIS.split(words)) if s]


def _on(parts: list[str], page: str) -> bool:
    """Do the parts appear in this page, in this order?"""
    pos = 0
    for part in parts:
        i = page.find(part, pos)
        if i < 0:
            return False
        pos = i + len(part)
    return True


def check_quotes(section: str, pages: list[str]) -> tuple[list[dict], list[str]]:
    """The key quotes as [{text, page}], and the problems: a quote must be on the page it cites."""
    quotes: list[dict] = []
    problems: list[str] = []
    items = _items(section or "")
    if len(items) < QUOTES_MIN:
        problems.append("Key quotes has no quote")
    if len(items) > QUOTES_MAX:
        problems.append(f"Key quotes has {len(items)} quotes; keep the best {QUOTES_MAX}")
    sk = [skeleton(p) for p in pages]
    for n, item in enumerate(items[:QUOTES_MAX], 1):
        words, page, problem = parse_quote(item)
        shown = clean(words or item, 80)
        if problem:
            problems.append(f"quote {n} {problem}: {shown!r}")
            continue
        parts = _parts(words)
        if sum(len(p) for p in parts) < QUOTE_MIN:
            problems.append(f"quote {n} is too short to find for certain; quote a full clause: {shown!r}")
            continue
        if len(words) > QUOTE_MAX:
            problems.append(f"quote {n} is longer than {QUOTE_MAX} characters; quote less: {shown!r}")
            continue
        if not 1 <= page <= len(sk):
            problems.append(f"quote {n} cites page {page}, but the text has pages 1 to {len(sk)}: {shown!r}")
            continue
        if _on(parts, sk[page - 1]):
            quotes.append({"text": words, "page": page})
            continue
        elsewhere = [i + 1 for i, s in enumerate(sk) if _on(parts, s)]
        if elsewhere:
            problems.append(f"quote {n} is not on page {page}; it is on page {elsewhere[0]}: {shown!r}")
        elif page < len(sk) and _on(parts, sk[page - 1] + sk[page]):
            problems.append(f"quote {n} runs from page {page} onto page {page + 1}; quote the part on one page, "
                            f"or make it two quotes: {shown!r}")
        elif page > 1 and _on(parts, sk[page - 2] + sk[page - 1]):
            problems.append(f"quote {n} runs from page {page - 1} onto page {page}; quote the part on one page, "
                            f"or make it two quotes: {shown!r}")
        else:
            problems.append(f"quote {n} is not in the text: not on page {page}, nor on any other page: {shown!r}")
    return quotes, problems


def _refuse(problems: list[str], fixes: list[str]) -> None:
    shown = "; ".join(problems[:8]) + (f"; and {len(problems) - 8} more" if len(problems) > 8 else "")
    raise CardInvalid(f"The card was not saved: {shown}.", " ".join(dict.fromkeys(fixes)))


def _check_front(meta: dict, entry, ref: TextRef) -> None:
    named = meta.get("entry")
    if named and str(named).strip().casefold() not in (entry.id.casefold(), entry.slug.casefold()):
        raise CardInvalid(f"This card names the entry {clean(str(named), 80)}, not {entry.id} ({entry.slug}).",
                          "Save it for the entry it names, or correct its `entry:` line.")
    version, sha1 = meta.get("text_version"), meta.get("text_sha1")      # YAML may read a hash of digits as a number
    if (version is not None and str(version) != version_of(ref)) or \
            (sha1 is not None and str(sha1) != sha1_of(ref.markdown)):
        raise TextChanged(f"The text of {entry.slug} changed since the card was written from it "
                          f"(now {version_of(ref)}).",
                          "Run `brutal-scholar card queue --json` (or `brutal-scholar card show <entry> --json`) "
                          "again, read the text at the path it gives, and write the card from that text.")


def save(paths, config, ref: str, text: str, today: str | None = None) -> dict:
    """Check a card against the entry's text and write it to card.md. Counts one card against the budget."""
    from .store import Store
    entry = Store(paths).get(ref)
    left = budget(paths, config, today)
    if left["left"] <= 0:
        raise BudgetSpent(f"Today's card budget is spent: {left['used']} of {left['daily']} cards saved on "
                          f"{left['date']}.",
                          "Save the rest tomorrow. Each card uses part of the Claude usage limit, so the budget "
                          "is kept low on purpose; to change it, run "
                          "`brutal-scholar config set card_daily_budget <number>`.")
    current = card_text(paths, entry)
    if current is None:
        raise NoText(f"{entry.slug} has no extracted text with page marks, so a card's quotes cannot be checked.",
                     "Ingest the paper's PDF first (`brutal-scholar ingest`, or the brutal-scholar:library-ingest "
                     "skill); then run `brutal-scholar card queue --json` again.")
    text = (text or "").replace("\r\n", "\n").lstrip("﻿")
    if not text.strip():
        raise CardInvalid("The card is empty.", SECTIONS_FIX)
    try:
        meta, body = split_front_matter(text)
    except BadRecord as exc:
        raise CardInvalid(f"The card's front matter does not parse: {exc.message}",
                          "Leave the front matter out (the command writes it), or fix the YAML between the --- lines.")
    if len(body) > CARD_MAX:
        raise CardInvalid(f"The card is too long: {len(body)} characters, more than {CARD_MAX}.",
                          "A card is read in a minute: a few sentences per section and the best few quotes.")
    _check_front(meta, entry, current)
    sections, problems = _sections(body)
    fixes = [SECTIONS_FIX] if problems else []
    pages = pages_of(current.markdown)
    quotes: list[dict] = []
    if sections.get("Key quotes"):
        quotes, quote_problems = check_quotes(sections["Key quotes"], pages)
        if quote_problems:
            problems += quote_problems
            fixes.append(QUOTES_FIX)
    if problems:
        _refuse(problems, fixes)
    today = today or _today()
    record = {"entry": entry.id, "slug": entry.slug, "text_version": version_of(current),
              "text_sha1": sha1_of(current.markdown), "pages": len(pages), "date": today}
    path = card_path(paths, entry)
    write_record(path, record, "\n\n".join(f"## {name}\n\n{sections[name]}" for name in SECTIONS))
    append_jsonl(paths.card_log, {"at": now_iso(), "date": today, "entry": entry.id, "slug": entry.slug,
                                  "text_version": record["text_version"]})
    return {"entry": entry.id, "slug": entry.slug, "card": shown_path(path.as_posix()),
            "text_version": record["text_version"], "text_sha1": record["text_sha1"], "date": today,
            "quotes": len(quotes), "budget": budget(paths, config, today)}


# --------------------------------------------------------------------------- showing a card


def _shown_quotes(section: str) -> list[dict]:
    out = []
    for item in _items(section)[:QUOTES_MAX]:
        words, page, _ = parse_quote(item)
        out.append({"text": clean(words or item, QUOTE_MAX), "page": page})
    return out


def show(paths, ref: str) -> dict:
    """The card of one entry, every string cleaned, and whether it is current with the entry's text."""
    from .store import Store
    entry = Store(paths).get(ref)
    pick = _pick(paths, entry)
    current = _read(pick)
    base = {"entry": entry.id, "slug": entry.slug, "title": clean(entry.title, TITLE_MAX),
            "text": text_info(current) if current else None}
    path = card_path(paths, entry)
    if not path.is_file():
        return {**base, "exists": False, "current": False, "state": "missing", "path": None, "date": None,
                "text_version": None, "sections": {}, "quotes": []}
    meta, body = _card_meta(path)
    state = _state(meta, pick, current)
    found = {}
    for raw, text in split_sections(body)[1]:
        name = _NAMES.get(_section_name(raw)) or clean(raw, 60)
        found.setdefault(name, text)
    return {**base, "exists": True, "current": state == "current", "state": state,
            "path": shown_path(path.as_posix()), "date": clean(str(meta.get("date") or ""), 40) or None,
            "text_version": clean(str(meta.get("text_version") or ""), NAME_MAX) or None,
            "sections": {name: clean(text, SECTION_SHOWN) for name, text in found.items() if name != "Key quotes"},
            "quotes": _shown_quotes(found.get("Key quotes", ""))}
