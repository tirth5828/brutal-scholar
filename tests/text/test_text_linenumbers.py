"""Margin line numbers of review drafts: removed for the chunks, never for front()."""
from brutal_scholar.text import (chunk, clean_pages, extract_fields, front, has_line_numbers, pages_to_markdown,
                                 strip_line_numbers)

BODY = [
    "Learning Sparse Stores Under Review",
    "Anonymous submission",
    "Abstract",
    "We study how a store of entries can be kept small while it stays useful for answering",
    "questions, and we report results on three public benchmarks with a single model.",
    "1 Introduction",
] + [f"Sentence number {w} of the introduction says something about stores and retrieval." for w in
     ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")]


def ruler_page(first=0, body=BODY):
    """ACL review style: the left ruler comes out as a block of 000, 001, ... then the text."""
    return "\n".join([f"{n:03d}" for n in range(first, first + 50)] + body
                     + [f"{n:03d}" for n in range(first + 50, first + 100)]) + "\n"


def interleaved_page(first=412, body=BODY):
    """lineno style: one number line before each text line, continuing from the page before."""
    out = []
    for k, line in enumerate(body):
        out += [str(first + k), line]
    return "\n".join(out) + "\n"


NORMAL = "\n".join(BODY) + "\n7\n"
NUMERIC_TABLE = "\n".join(
    ["Table 3: Counts per split.", "Split", "Train", "Dev", "Test", "1", "2", "3", "4", "5",
     "120", "45", "45", "7", "88", "2019", "2020", "2021", "310", "12", "9"]
    + BODY + ["14"]) + "\n"


def test_numbers_are_stripped_from_a_ruler_page():
    page = ruler_page()
    assert has_line_numbers(page)
    assert strip_line_numbers(page) == "\n".join(BODY) + "\n"


def test_numbers_are_stripped_when_they_alternate_with_the_text():
    page = interleaved_page()
    assert has_line_numbers(page)
    assert strip_line_numbers(page) == "\n".join(BODY) + "\n"


def test_a_normal_page_is_untouched():
    assert not has_line_numbers(NORMAL)
    assert strip_line_numbers(NORMAL) is NORMAL
    assert strip_line_numbers("") == ""


def test_a_page_with_a_numeric_table_is_untouched():
    assert not has_line_numbers(NUMERIC_TABLE)
    assert strip_line_numbers(NUMERIC_TABLE) is NUMERIC_TABLE


def test_table_cells_survive_on_a_numbered_page():
    cells = ["Table 3: Counts.", "120", "45", "45", "7", "88"]
    page = ruler_page(body=BODY + cells)
    assert strip_line_numbers(page) == "\n".join(BODY + cells) + "\n"


def test_a_short_run_of_integers_is_not_enough():
    page = "\n".join(BODY + ["1", "2", "3", "4", "5", "6", "7", "8", "9"]) + "\n"       # nine, one short of a run
    assert strip_line_numbers(page) is page
    falling = "\n".join(BODY + [str(n) for n in range(40, 20, -1)]) + "\n"              # twenty, but falling
    assert strip_line_numbers(falling) is falling
    few = "\n".join(BODY * 6 + [str(n) for n in range(1, 13)]) + "\n"                   # a run, but a sliver of the page
    assert strip_line_numbers(few) is few


def test_clean_pages_cleans_each_page_and_keeps_the_count():
    pages = [ruler_page(0), ruler_page(100), "", NORMAL]
    cleaned = clean_pages(pages)
    assert len(cleaned) == 4
    assert cleaned[0] == "\n".join(BODY) + "\n" and cleaned[1] == cleaned[0]
    assert cleaned[2] == "" and cleaned[3] == NORMAL


def test_a_short_last_page_of_a_numbered_draft_is_cleaned_too():
    last = "\n".join(["900", "A closing remark.", "901", "Thanks.", "902", "903", "904"]) + "\n"
    assert strip_line_numbers(last) is last                           # by itself: not clearly numbered
    assert clean_pages([ruler_page(0), ruler_page(100), last])[2] == "A closing remark.\nThanks.\n"
    assert clean_pages([NORMAL, NORMAL, last])[2] == last             # in an unnumbered document it stays


def test_front_does_not_strip_line_numbers():
    p1, p2 = interleaved_page(1), interleaved_page(19)
    fr = front(pages_to_markdown([p1, p2]))
    assert (fr.abstract, fr.intro) == extract_fields(p1, p2)
    assert " 5 " in fr.abstract or " 4 " in fr.abstract             # the measured recipe saw the numbers


def test_chunks_are_built_from_the_cleaned_pages():
    md = pages_to_markdown([ruler_page(0), ruler_page(100)])
    chunks = chunk(md, 600)
    assert chunks
    for c in chunks:
        assert "000" not in c.text and "049" not in c.text and "150" not in c.text
    kept = chunk(md, 600, strip_numbers=False)
    assert any("049" in c.text for c in kept)
