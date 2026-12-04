"""The page format: pages_to_markdown and split_pages are exact inverses."""
import random

import pytest

from brutal_scholar.contracts import PAGE_MARK
from brutal_scholar.text import (escape_page_marks, has_page_marks, pages_to_markdown, split_pages,
                                 unescape_page_marks)

MARK2 = PAGE_MARK.format(n=2)

CASES = [
    ["one page"],
    ["first", "second", "third"],
    ["", "", ""],                                         # empty pages keep their place
    ["text", "", "after an empty page"],
    ["ends with a newline\n", "ends with three\n\n\n", "\n\nstarts with two"],
    ["\n", "\n\n", "  spaces around  "],
    [f"a literal mark {MARK2} in the middle", "next"],
    [f"{MARK2}\nat the very start of a page", f"at the very end\n{MARK2}"],
    ["an unfinished mark <!-- page", "<!-- page 7", "<!-- page -->"],
    ["already escaped <\\!-- page 3 --> text", "twice <\\\\!-- page 3 -->"],
    ["tabs\tand\r\ncarriage returns", "unicode éè — τ"],
]


@pytest.mark.parametrize("pages", CASES)
def test_round_trip_is_exact(pages):
    assert split_pages(pages_to_markdown(pages)) == pages


def test_none_is_an_empty_page_and_no_pages_is_no_text():
    assert split_pages(pages_to_markdown(["a", None, "c"])) == ["a", "", "c"]
    assert pages_to_markdown([]) == ""
    assert split_pages("") == []


def test_a_literal_mark_in_the_text_cannot_split_a_page():
    hostile = f"before\n{PAGE_MARK.format(n=99)}\nafter"
    md = pages_to_markdown([hostile, "second"])
    assert md.count(PAGE_MARK.format(n=99)) == 0          # neutralised in the stored text
    pages = split_pages(md)
    assert len(pages) == 2 and pages[0] == hostile


def test_the_format_is_a_mark_then_the_text_then_a_blank_line():
    assert pages_to_markdown(["alpha", "beta"]) == f"{PAGE_MARK.format(n=1)}\nalpha\n\n{MARK2}\nbeta\n\n"
    assert has_page_marks(pages_to_markdown(["x"]))
    assert not has_page_marks("plain text") and not has_page_marks("")


def test_text_without_marks_is_one_page():
    assert split_pages("no marks here\n\nat all") == ["no marks here\n\nat all"]


def test_hand_written_markdown_without_the_blank_line_still_splits():
    md = f"{PAGE_MARK.format(n=1)}\nalpha\n{MARK2}\nbeta"
    assert split_pages(md) == ["alpha", "beta"]


def test_escape_is_reversible_and_leaves_other_text_alone():
    for s in ["nothing to do", "<!-- page 1 -->", "<\\!-- page", "<\\\\\\!-- page x", "<!-- a comment -->", "<<!-- page"]:
        assert unescape_page_marks(escape_page_marks(s)) == s
        assert not has_page_marks(escape_page_marks(s))
    assert escape_page_marks("<!-- a comment -->") == "<!-- a comment -->"


def test_round_trip_on_random_pages():
    rng = random.Random(20261204)
    pieces = ["word ", "\n", "\n\n", "<!-- page ", "3 -->", "<", "\\", "!-- page", "-->", " ", "Abstract", "1 Introduction\n", ""]
    for _ in range(300):
        pages = ["".join(rng.choice(pieces) for _ in range(rng.randint(0, 12))) for _ in range(rng.randint(0, 6))]
        assert split_pages(pages_to_markdown(pages)) == pages
