"""front(): frozen on pypdf page text (the measured recipe), heading-based on other markdown.

The golden file was produced by the bake-off's own `extract_fields`
(research_notes/wayfinder/bakeoff/scan_papers.py), not by the port in text.py.
"""
import json
from pathlib import Path

import pytest

from brutal_scholar import text as T
from brutal_scholar.contracts import ABSTRACT_MAX, INTRO_MAX
from brutal_scholar.fsutil import read_text, write_text_atomic
from brutal_scholar.model import Front
from brutal_scholar.text import extract_fields, front, pages_to_markdown

FIXTURES = Path(__file__).parent / "fixtures"
GOLDEN = json.loads((FIXTURES / "front_golden.json").read_text(encoding="utf-8"))
PAPERS = ["twocol", "caps", "noabs"]      # two-column hyphenation; ABSTRACT + Index Terms; no abstract heading


def pages_of(name):
    return [(FIXTURES / f"{name}.p{n}.txt").read_text(encoding="utf-8") for n in (1, 2)]


@pytest.mark.parametrize("name", PAPERS)
def test_front_of_pypdf_markdown_is_the_bakeoff_extraction(name):
    p1, p2 = pages_of(name)
    md = pages_to_markdown([p1, p2, "a third page that must not matter\n1 Introduction\nnot this one\n"])
    fr = front(md)
    assert (fr.abstract, fr.intro) == extract_fields(p1, p2)
    assert fr == Front(**GOLDEN[name])


@pytest.mark.parametrize("name", PAPERS)
def test_extract_fields_matches_the_golden_file(name):
    assert extract_fields(*pages_of(name)) == (GOLDEN[name]["abstract"], GOLDEN[name]["intro"])


def test_golden_values_are_what_a_reader_expects():
    two = GOLDEN["twocol"]
    assert two["abstract"].startswith("Large language models answer questions fluently but often")   # "flu-\nently" joined
    assert two["abstract"].endswith("We release the code and the stores.")
    assert two["intro"].startswith("Neural language models store a great deal of world knowledge")
    assert "2 Related Work" not in two["intro"] and "Related Work" not in two["intro"]
    caps = GOLDEN["caps"]
    assert caps["abstract"].startswith("Keyword spotting models run on devices")
    assert "Index Terms" not in caps["abstract"] and "INTRODUCTION" not in caps["abstract"]
    assert caps["intro"].startswith("Voice assistants wake when they hear a keyword.")
    assert "RELATED WORK" not in caps["intro"]
    assert GOLDEN["noabs"]["abstract"] == ""
    assert GOLDEN["noabs"]["intro"].startswith("Mountain rivers are fed by snow.")


def test_the_recipe_regexes_and_caps_are_frozen():
    assert T.ABS_START.pattern == r"\bA\s?B\s?S\s?T\s?R\s?A\s?C\s?T\b|\bAbstract\b"
    assert T.ABS_END.pattern == (r"\n\s*(?:1|I)\.?\s+Introduction|\n\s*Introduction\s*\n|\bINTRODUCTION\b|"
                                 r"\bKeywords?\s*[:\-" + chr(0x2014) + r"]|\bIndex Terms\b|\bCCS Concepts\b|\n\s*1\s+Introduction")
    assert T.INTRO_START.pattern == r"(?:^|\n)\s*(?:1|I)?\.?\s*(?:Introduction|INTRODUCTION)\b"
    assert T.INTRO_END.pattern == r"\n\s*(?:2|II)\.?\s+[A-Z][A-Za-z ]{2,40}\n"
    assert (ABSTRACT_MAX, INTRO_MAX) == (2500, 2500)
    assert T._clean("hyphen-\nated soft" + chr(0xAD) + "hyphen\n\n  spaces ") == "hyphenated softhyphen spaces"


def test_trailing_newlines_of_a_page_do_not_move_the_abstract_window():
    # No end marker, so the abstract is a 2,000-character window that runs into page 2.
    # The window counts page 1's trailing newlines, so the round trip must keep them.
    p1 = "A Title\nAbstract\n" + "alpha beta gamma delta. " * 60 + "\n\n\n\n"
    p2 = "omega " * 400 + "\n"
    assert (front(pages_to_markdown([p1, p2])).abstract, front(pages_to_markdown([p1, p2])).intro) == extract_fields(p1, p2)
    assert extract_fields(p1, p2) != extract_fields(p1.rstrip("\n"), p2)      # the newlines do matter


def test_front_is_the_same_after_the_markdown_is_written_and_read_back(tmp_path):
    p1, p2 = pages_of("twocol")
    path = tmp_path / "entry" / "text" / "abc.pypdf.md"
    write_text_atomic(path, pages_to_markdown([p1, p2]))
    assert front(read_text(path)) == Front(**GOLDEN["twocol"])


def test_caps_hold_on_long_text():
    p1 = "Abstract\n" + "word " * 300 + "\nKeywords: a, b\n1 Introduction\n" + "intro " * 900
    fr = front(pages_to_markdown([p1, "more " * 500]))
    assert len(fr.abstract) <= ABSTRACT_MAX and len(fr.intro) == INTRO_MAX


def test_one_page_and_empty_input():
    p1, _ = pages_of("caps")
    fr = front(pages_to_markdown([p1]))
    assert (fr.abstract, fr.intro) == extract_fields(p1, "")
    assert front("") == Front() and front(pages_to_markdown([])) == Front()


def test_a_literal_page_mark_in_page_one_does_not_change_the_front():
    p1, p2 = pages_of("twocol")
    p1 = p1.replace("1 Introduction\n", "1 Introduction\n<!-- page 2 -->\n", 1)
    fr = front(pages_to_markdown([p1, p2]))
    assert (fr.abstract, fr.intro) == extract_fields(p1, p2)
    assert "<!-- page 2 -->" in fr.intro


# ---- markdown without page marks: the heading-based path ------------------------------------------

ARXIV_MD = """# A Paper Title

- Ada Example (University of Somewhere)

## Abstract

We study a thing, with $k< n$ entries.

Second abstract paragraph.

## 1 Introduction

The introduction starts here.

### 1.1 Motivation

A subsection of the introduction belongs to it.

## 2 Method

The method must not be part of the introduction.

## References

- [1] A. Author. A cited work.
"""


def test_heading_based_front_reads_abstract_and_introduction():
    fr = front(ARXIV_MD)
    assert fr.abstract == "We study a thing, with $k< n$ entries. Second abstract paragraph."
    assert fr.intro == ("The introduction starts here. 1.1 Motivation A subsection of the introduction belongs to it.")


def test_heading_based_front_on_converted_arxiv_html():
    from brutal_scholar.arxiv_html import html_to_markdown
    fr = front(html_to_markdown((FIXTURES / "arxiv_paper.html").read_text(encoding="utf-8")))
    assert fr.abstract.startswith("Large language models answer questions fluently")
    assert fr.abstract.endswith("entries for $n$ passages.")
    assert fr.intro.startswith("Neural language models store world knowledge in their parameters [1].")
    assert "an update rule that rewrites an entry in place." in fr.intro
    assert "Let $\\mathcal{D}$ be a corpus" not in fr.intro and "2 Method" not in fr.intro


def test_flat_headings_keep_numbered_subsections_in_the_introduction():
    # Docling prints every heading at the same level.
    md = ("## Abstract\n\nShort abstract.\n\n## 1. Introduction\n\nIntro text.\n\n## 1.1 Background\n\nMore intro.\n\n"
          "## 2. Related Work\n\nNot intro.\n")
    fr = front(md)
    assert fr.abstract == "Short abstract."
    assert fr.intro == "Intro text. 1.1 Background More intro."


def test_first_numbered_section_stands_in_for_a_missing_introduction_heading():
    md = "# Title\n\n## Abstract\n\nAn abstract.\n\n## 1 Motivation\n\nWhy we did it.\n\n## 2 Method\n\nHow.\n"
    assert front(md).intro == "Why we did it."
    md = "# Title\n\n## Abstract\n\nAn abstract.\n\n## Background\n\nUnnumbered first section.\n\n## Method\n\nHow.\n"
    assert front(md).intro == "Unnumbered first section."


def test_heading_based_front_respects_the_caps():
    md = "## Abstract\n\n" + "word " * 900 + "\n\n## 1 Introduction\n\n" + "intro " * 900 + "\n\n## 2 Next\n\nx\n"
    fr = front(md)
    assert len(fr.abstract) == ABSTRACT_MAX and len(fr.intro) == INTRO_MAX


def test_plain_text_without_marks_or_headings_uses_the_page_recipe():
    p1, _ = pages_of("caps")
    fr = front(p1)
    assert (fr.abstract, fr.intro) == extract_fields(p1, "")
