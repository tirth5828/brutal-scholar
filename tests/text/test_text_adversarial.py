"""Page text and fetched HTML are untrusted: no input may make the text functions slow.

Each test feeds an input built to hit one super-linear path (found in a security
review on 2026-12-04) and checks two things: it finishes in well under a second,
and ordinary input still gives the same result as before.
"""
import random
import re
import time

import pytest

from brutal_scholar import arxiv_html as H
from brutal_scholar import text as T
from brutal_scholar.arxiv_html import html_to_markdown
from brutal_scholar.text import chunk, extract_fields, front, pages_to_markdown

LIMIT = 1.0          # seconds. Each case takes a few hundredths; the quadratic and cubic ones took seconds to minutes.


def timed(fn):
    start = time.perf_counter()
    result = fn()
    return result, time.perf_counter() - start


def doc(body: str) -> str:
    return f'<html><body><article class="ltx_document">{body}</article></body></html>'


def table_rows(block: str) -> list[list[str]]:
    return [[c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]] for line in block.split("\n")]


# ---- 1. table spans -------------------------------------------------------------------------------

def spanned_table(rows: int, per_row: int, colspan: int, rowspan: int, text: str = "x") -> str:
    cell = f'<td class="ltx_td" colspan="{colspan}" rowspan="{rowspan}">{text}</td>'
    return doc('<table class="ltx_tabular">' + ('<tr class="ltx_tr">' + cell * per_row + "</tr>") * rows + "</table>")


def test_a_table_of_huge_spans_is_fast_and_keeps_every_cell_once():
    md, seconds = timed(lambda: html_to_markdown(spanned_table(rows=600, per_row=20, colspan=100, rowspan=500)))
    assert seconds < LIMIT
    rows = table_rows(md.strip())
    assert len(rows) == 601 and all(len(r) == 20 for r in rows)          # 600 rows and the separator
    assert rows[0] == ["x"] * 20 and rows[1] == ["---"] * 20


def test_spans_that_repeat_a_long_cell_are_dropped_before_the_text_is_copied():
    html = spanned_table(rows=40, per_row=4, colspan=50, rowspan=40, text="long cell " * 500)
    md, seconds = timed(lambda: html_to_markdown(html))
    assert seconds < LIMIT
    assert len(md) < 2 * 40 * 4 * len("long cell " * 500)                # every cell once, not once per position


def test_a_table_past_the_row_or_column_limit_becomes_lines_of_text():
    wide = doc('<table class="ltx_tabular"><tr class="ltx_tr">' + '<td class="ltx_td">c</td>' * (H.MAX_TABLE_COLS + 50) + "</tr></table>")
    md, seconds = timed(lambda: html_to_markdown(wide))
    assert seconds < LIMIT and md.startswith("c | c | c") and not md.startswith("|")
    tall = doc('<table class="ltx_tabular">' + '<tr class="ltx_tr"><td class="ltx_td">a</td><td class="ltx_td">b</td></tr>'
               * (H.MAX_TABLE_ROWS + 500) + "</table>")
    md, seconds = timed(lambda: html_to_markdown(tall))
    assert seconds < LIMIT
    assert md.count("\n") == H.MAX_TABLE_ROWS + 500 and md.startswith("a | b\na | b")
    pushed = doc('<table class="ltx_tabular"><tr class="ltx_tr">' + '<td class="ltx_td" colspan="150">a</td>' * 3 + "</tr></table>")
    assert html_to_markdown(pushed) == "a | a | a\n"                       # 450 columns after the spans


def test_ordinary_spans_are_still_repeated():
    md = html_to_markdown(doc(
        '<table class="ltx_tabular">'
        '<tr class="ltx_tr"><td class="ltx_td" rowspan="2">Store</td><td class="ltx_td" colspan="2">Exact match</td></tr>'
        '<tr class="ltx_tr"><td class="ltx_td">NQ</td><td class="ltx_td">TriviaQA</td></tr>'
        '<tr class="ltx_tr"><td class="ltx_td">Dense</td><td class="ltx_td">44.5</td><td class="ltx_td">56.8</td></tr>'
        "</table>"))
    assert table_rows(md.strip()) == [["Store", "Exact match", "Exact match"], ["---"] * 3,
                                      ["Store", "NQ", "TriviaQA"], ["Dense", "44.5", "56.8"]]
    big = spanned_table(rows=3, per_row=2, colspan=60, rowspan=1)           # 120 columns: inside every limit
    rows = table_rows(html_to_markdown(big).strip())
    assert all(len(r) == 120 for r in rows)


def test_nested_rows_cells_and_notes_are_not_searched_once_per_level():
    nested_rows = '<table class="ltx_equation">' + '<div class="ltx_eqn_row"><div class="ltx_eqn_cell">' * 300 \
        + '<math alttext="a=b"></math>' + "</div></div>" * 300 + "</table>"
    md, seconds = timed(lambda: html_to_markdown(doc(nested_rows * 10)))
    assert seconds < LIMIT and md.count("$$a=b$$") == 10
    notes = '<span class="ltx_note ltx_role_footnote"><span class="ltx_note_content">n ' * 150 + "</span></span>" * 150
    md, seconds = timed(lambda: html_to_markdown(doc(f'<p class="ltx_p">text {notes * 10}</p>')))
    assert seconds < LIMIT and md.startswith("text (Footnote: n (Footnote: n")


def test_markup_nested_deeper_than_the_interpreter_allows_still_gives_the_words():
    md, seconds = timed(lambda: html_to_markdown(doc("<div>" * 3000 + "the words survive" + "</div>" * 3000)))
    assert seconds < LIMIT and md == "the words survive\n"


# ---- 2. sentence splitting ------------------------------------------------------------------------

@pytest.mark.parametrize("unit", ["a. ", "A. ", ".", "e.g. X ", "Fig. 3 ", "x.) ", "$a. B", "word "])
def test_a_200000_character_paragraph_is_split_in_linear_time(unit):
    text = (unit * (200_000 // len(unit) + 1))[:200_000]
    chunks, seconds = timed(lambda: chunk(text, 1000))
    assert seconds < LIMIT
    assert sum(len(c.text) for c in chunks) > 150_000                    # the text is all there
    assert all(200 < len(c.text) <= 1500 for c in chunks)
    paged, seconds = timed(lambda: chunk(pages_to_markdown([text[:100_000], text[100_000:]]), 1000))
    assert seconds < LIMIT and {c.page for c in paged} == {1, 2}


def test_a_paragraph_of_hyphenated_lines_is_joined_in_linear_time():
    md = pages_to_markdown(["co-\n" * 50_000 + "da. " + "The end of it. " * 30])
    chunks, seconds = timed(lambda: chunk(md, 1000))
    assert seconds < LIMIT
    assert chunks[0].text.startswith("cocococo") and chunks[-1].text.endswith("The end of it.")


def test_sentences_are_found_as_before():
    text = ("We follow Smith et al. (2020) and the U.S. baseline, e.g. the one in Fig. 3 of J. Doe. "
            "The loss is $a. B$ by design. It works! Does it? Yes.")
    spans = [text[a:b] for a, b in T._sentence_spans(text)]
    assert spans == ["We follow Smith et al. (2020) and the U.S. baseline, e.g. the one in Fig. 3 of J. Doe.",
                     "The loss is $a. B$ by design.", "It works!", "Does it?", "Yes."]


def test_sentences_across_scan_windows_are_the_same_sentences():
    sentence = "This sentence is one of very many in a paragraph that has no break at all. "
    text = (sentence * 1200).strip()                                       # 90,000 characters: five windows
    assert len(text) > 4 * T._SCAN_WINDOW
    spans = T._sentence_spans(text)
    assert len(spans) == 1200 and {text[a:b] for a, b in spans} == {sentence.strip()}
    chunks = chunk(text, 1000)
    assert all(c.text.endswith("no break at all.") and c.text.startswith("This sentence") for c in chunks)


# ---- 3. the heading pattern -----------------------------------------------------------------------

def test_a_heading_line_of_spaces_is_matched_in_linear_time():
    line = "# x" + " " * 100_000 + "y"
    for text in (line, line + "\n\nBody text.\n", "## Abstract\n\nAn abstract.\n\n" + line.replace("#", "##") + "\n\nbody\n",
                 "# x" + " \t" * 50_000 + "#", "#" + " " * 100_000, ("#" + " " * 2000 + "\n") * 50):
        (_, seconds) = timed(lambda: front(text))
        assert seconds < LIMIT
        (_, seconds) = timed(lambda: chunk(text, 1000))
        assert seconds < LIMIT
    assert T._heading_title(T._MD_HEADING.match(line)) == "x" + " " * 100_000 + "y"


def test_headings_are_read_as_before():
    cases = {"# Title": "Title", "## 1 Introduction  ": "1 Introduction", "### Closed ###": "Closed", "#### a  b\t": "a  b",
             "# #": "#", "###### Deep": "Deep", "#\tTabbed": "Tabbed"}
    for line, title in cases.items():
        assert T._heading_title(T._MD_HEADING.match(line)) == title
    for line in ("#NoSpace", "####### seven", "#", "#   ", "text # not a heading"):
        assert T._MD_HEADING.match(line) is None
    md = "## Abstract   \n\nAn abstract.\n\n## 1 Introduction ##\n\nThe intro.\n\n### 1.1 Sub  \n\nMore.\n\n## 2 Method\n\nNo.\n"
    fr = front(md)
    assert (fr.abstract, fr.intro) == ("An abstract.", "The intro. 1.1 Sub More.")
    assert [c.section for c in chunk(md, 1000, min_chars=5)] == ["Abstract", "1 Introduction", "1.1 Sub", "2 Method"]


# ---- 4. the frozen recipe on long runs of whitespace ----------------------------------------------
# The recipe's own regexes ("\n\s*...", "\s*...\s*") are cubic in the length of a whitespace run.
# They are frozen, so extract_fields shortens such runs in a view and maps positions back.

REF_ABS_START = re.compile(r"\bA\s?B\s?S\s?T\s?R\s?A\s?C\s?T\b|\bAbstract\b", re.I)
REF_ABS_END = re.compile(
    r"\n\s*(?:1|I)\.?\s+Introduction|\n\s*Introduction\s*\n|\bINTRODUCTION\b|"
    r"\bKeywords?\s*[:\-" + chr(0x2014) + r"]|\bIndex Terms\b|\bCCS Concepts\b|\n\s*1\s+Introduction",
)
REF_INTRO_START = re.compile(r"(?:^|\n)\s*(?:1|I)?\.?\s*(?:Introduction|INTRODUCTION)\b")
REF_INTRO_END = re.compile(r"\n\s*(?:2|II)\.?\s+[A-Z][A-Za-z ]{2,40}\n")


def reference_extract_fields(text1: str, text2: str) -> tuple[str, str]:
    """The bake-off's function, copied from scan_papers.py. The oracle; never used on long runs."""
    def clean(t):
        t = t.replace(chr(0xAD), "")
        t = re.sub(r"-\n(?=[a-z])", "", t)
        return re.sub(r"\s+", " ", t).strip()

    both = text1 + "\n" + text2
    abstract = ""
    m = REF_ABS_START.search(both)
    if m:
        rest = both[m.end():]
        e = REF_ABS_END.search(rest)
        abstract = rest[: e.start()] if e and e.start() > 200 else rest[:2000]
        abstract = clean(abstract)[:2500]
    intro = ""
    m2 = REF_INTRO_START.search(both, m.end() if m else 0)
    if m2:
        rest = both[m2.end():]
        e = REF_INTRO_END.search(rest)
        intro = clean(rest[: e.start()] if e and e.start() > 500 else rest)[:2500]
    return abstract, intro


@pytest.mark.parametrize("gap", ["\n", " ", "\n ", " \n", "\t\n", "\r\n", " \n\t "])
def test_the_recipe_is_fast_on_long_runs_of_whitespace(gap):
    run = gap * (200_000 // len(gap))
    for p1, p2 in (("Title\nAbstract" + run + "text", ""), ("Abstract\nwords" + run + "1 Introduction\nmore" + run + "2 Related Work\n", ""),
                   (run + "Introduction" + run, run), ("x" + run, run + "Introduction" + run + "II. Next Section" + run)):
        (_, seconds) = timed(lambda: extract_fields(p1, p2))
        assert seconds < LIMIT
        (_, seconds) = timed(lambda: front(pages_to_markdown([p1, p2])))
        assert seconds < LIMIT


def test_a_page_made_of_many_medium_runs_is_fast_too():
    p1 = "Abstract" + ("\n" * 5 + "I" + "\n" * 40 + "x" + " " * 39 + "\n" + "2 Ab") * 3000
    (_, seconds) = timed(lambda: extract_fields(p1, p1))
    assert seconds < LIMIT


TOKENS = ["Abstract", "ABSTRACT", "A B S T R A C T", "abstract", "Introduction", "INTRODUCTION", "1", "1.", "I", "I.", "2", "2.", "II",
          "II.", "Keywords:", "Keyword -", "Index Terms", "Index", "Terms", "CCS Concepts", "Related Work", "Method", "Proposed Approach",
          "we", "study", "x", ".", "-", "ab-", "A", "Z" * 45, "word " * 45, "filler text " * 20, "1 Introduction", "2 Related Work",
          "II. METHOD", "Introduction\n", "\n2 Background\n", "\nIntroduction\n"]
SPACE = [" ", " ", " ", "\n", "\n", "\t", "\r", chr(0x0B), chr(0x0C), chr(0xA0), chr(0x2028), chr(0x1C)]


def random_gap(rng) -> str:
    kind = rng.random()
    if kind < 0.35:
        return rng.choice([" ", "\n", "\n\n", " \n", "\n ", ""])
    if kind < 0.55:                                                       # spaces, then one other character, then more
        return " " * rng.choice([0, 1, 5, 38, 39, 40, 41, 42, 43]) + rng.choice(SPACE) + "".join(rng.choice(SPACE) for _ in range(rng.randint(0, 8)))
    if kind < 0.7:
        return rng.choice([" ", "\n", "\t"]) * rng.randint(2, 46)
    return "".join(rng.choice(SPACE) for _ in range(rng.randint(2, 46)))


def random_page(rng) -> str:
    return "".join(rng.choice(TOKENS) + random_gap(rng) for _ in range(rng.randint(0, 14)))


def test_the_recipe_gives_the_bakeoff_result_on_random_texts_with_whitespace_runs():
    rng = random.Random(20261204)
    squeezed = 0
    for _ in range(700):
        p1, p2 = random_gap(rng) * rng.randint(0, 1) + random_page(rng), random_page(rng)
        squeezed += T._LONG_GAP.search(p1 + "\n" + p2) is not None
        assert extract_fields(p1, p2) == reference_extract_fields(p1, p2), (p1, p2)
    assert squeezed > 400                                                 # most cases took the shortened view


def test_the_shortened_view_finds_every_match_where_the_text_has_it():
    # Cleaning hides whitespace, so equal fields are not enough: compare the positions themselves.
    rng = random.Random(4)
    found = 0
    for _ in range(600):
        both = random_gap(rng) * rng.randint(0, 1) + random_page(rng) + "\n" + random_page(rng)
        v = T._View(both)
        mo, mv = REF_ABS_START.search(both), REF_ABS_START.search(v.text)
        assert (mo is None) == (mv is None)
        if mo:
            assert (mo.start(), mo.end()) == (v.at(mv.start()), v.at(mv.end())), both
            eo, ev = REF_ABS_END.search(both[mo.end():]), REF_ABS_END.search(v.text[mv.end():])
            assert (eo is None) == (ev is None), both
            if eo:
                assert eo.start() == v.at(mv.end() + ev.start()) - v.at(mv.end()), both
                found += 1
        io, iv = (REF_INTRO_START.search(both, mo.end() if mo else 0), REF_INTRO_START.search(v.text, mv.end() if mv else 0))
        assert (io is None) == (iv is None), both
        if io:
            assert io.end() == v.at(iv.end()), both
            eo, ev = REF_INTRO_END.search(both[io.end():]), REF_INTRO_END.search(v.text[iv.end():])
            assert (eo is None) == (ev is None), both
            if eo:
                assert eo.start() == v.at(iv.end() + ev.start()) - v.at(iv.end()), both
                found += 1
    assert found > 150


def test_the_view_maps_positions_back_to_the_text():
    both = "Abstract" + " " * 60 + "\n" * 30 + "1 Introduction" + "\t" * 20 + "end"
    view = T._View(both)
    assert len(view.text) < len(both) and view.text.replace(" ", "").replace("\n", "").replace("\t", "") == "Abstract1Introductionend"
    assert view.at(0) == 0 and view.at(len("Abstract")) == len("Abstract")
    assert both[view.at(view.text.index("1 Intro"))] == "1" and both[view.at(view.text.index("end")):] == "end"
    assert view.at(view.text.index("\n")) == both.index("\n")             # the run's first newline
    assert view.at(len(view.text)) == len(both)
