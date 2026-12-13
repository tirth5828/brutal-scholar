"""Helpers for the summary card tests. Imported by name (`from cardkit import ...`)."""
from __future__ import annotations

import io
import sys

from brutal_scholar.contracts import TEXT_KEY_LEN
from brutal_scholar.model import Author, Entry, FileRef, Ids
from brutal_scholar.store import Store
from brutal_scholar.text import pages_to_markdown

PAGES = [
    "Attention Is All You Need\nAbstract. The dominant sequence trans-\nduction models are based on complex\n"
    "recurrent or convolutional neural networks.",
    "1 Introduction\nWe propose a new simple network architecture, the Transformer, based solely on\n"
    "attention mechanisms, dispensing with recurrence and convolutions entirely.",
    "5 Results\nOn the WMT 2014 English-to-German translation task, the big transformer model outperforms\n"
    "the best previously reported models by more than 2.0 BLEU.",
    "7 Conclusion\nWe plan to extend the Transformer to problems involving input and output modalities\n"
    "other than text.",
]

GOOD_QUOTES = [
    '- "The dominant sequence transduction models are based on complex recurrent or convolutional neural '
    'networks." (p. 1)',
    '- "the Transformer, based solely on attention mechanisms, dispensing with recurrence and convolutions '
    'entirely" (p. 2)',
]

SECTIONS = {
    "Problem": "Sequence transduction models depend on recurrence, which is slow to train.",
    "Method": "A network built only from attention, with no recurrence or convolution.",
    "Results": "New state of the art on WMT 2014 English-German, at a fraction of the training cost.",
    "Limits": "Only text is tried; other modalities are future work.",
}


def card(*, quotes=None, drop=(), extra: dict | None = None, front: str = "") -> str:
    """A card as the skill writes it: the four prose sections, then the key quotes."""
    parts = [front] if front else []
    for name, text in SECTIONS.items():
        if name not in drop:
            parts.append(f"## {name}\n\n{text}\n")
    if "Key quotes" not in drop:
        parts.append("## Key quotes\n\n" + "\n".join(GOOD_QUOTES if quotes is None else quotes) + "\n")
    for name, text in (extra or {}).items():
        parts.append(f"## {name}\n\n{text}\n")
    return "\n".join(parts)


def add_paper(paths, title: str = "Attention Is All You Need", *, kind: str = "reference", confirmed: bool = True,
              pages=PAGES, sha1: str = "a" * 40, created: str = "", touched: str = "", ids: Ids | None = None,
              parser: str = "pypdf") -> Entry:
    """One entry with one file and that file's page-anchored text."""
    store = Store(paths)
    entry = store.create(Entry(title=title, kind=kind, kind_confirmed=confirmed, authors=[Author(name="Ada Example")],
                               year=2017, ids=ids or Ids(), created=created, touched=touched,
                               files=[FileRef(path=f"C:/papers/{sha1[:8]}.pdf", sha1=sha1)]))
    if pages is not None:
        md = pages_to_markdown(pages) if parser == "pypdf" else "\n\n".join(pages)
        store.write_text(entry.id, sha1[:TEXT_KEY_LEN], parser, md)
    return entry


def new_version(paths, entry_id: str, pages, sha1: str = "b" * 40) -> None:
    """A newer copy of the paper (say arXiv v2), attached with its own text."""
    store = Store(paths)
    store.attach_file(entry_id, FileRef(path=f"C:/papers/{sha1[:8]}.pdf", sha1=sha1))
    store.write_text(entry_id, sha1[:TEXT_KEY_LEN], "pypdf", pages_to_markdown(pages))


def feed(monkeypatch, text: str) -> None:
    """What `--from -` will read."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
