"""A title set in small capitals is read whole, in the case of its source.

The bake-off's largest-font title is kept as it is (test_bakeoff_golden.py); this repair is
made on top of it. Tested on page 1 of the demo papers whose folder names came out garbled
(demo_page1.py) and on a hand-made PDF.
"""
from pathlib import Path

import pytest

from brutal_scholar.kinds import parse_author_lines
from brutal_scholar.model import Entry
from brutal_scholar.scan import _title_from_segments, author_lines_from_page, probe_pdf, small_caps_title
from brutal_scholar.store import slugify

from . import demo_page1 as demo
from .pdfs import raw_pdf, text_ops


def _repaired(page, text=None):
    return small_caps_title(demo.segments(page), True, demo.height(page), page["text"] if text is None else text)


# -- small capitals ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("page, fragments", [
    (demo.SELF_RAG, ": L , G -R"),
    (demo.RANDLORA, "RA: F"),
    (demo.TRAIN_SMALL, ", I : M -E RA T"),
    (demo.RECOMP, "RECOMP: I -A LM"),
    (demo.RAG_END2END, "RAG A DPR -A"),
])
def test_the_largest_font_title_of_a_small_caps_page_is_its_capitals_only(page, fragments):
    """The cause, kept as the bake-off has it: only the full-size pieces of two characters or more."""
    assert _title_from_segments(demo.segments(page), True, demo.height(page)) == fragments


@pytest.mark.parametrize("page, title", [
    (demo.SELF_RAG, "Self-rag: Learning to Retrieve, Generate, and Critique through Self-Reflection"),
    (demo.RANDLORA, "RandLoRA: Full-rank parameter-efficient fine-tuning of large models"),
    (demo.TRAIN_SMALL, "Train Small, Infer Large: Memory-Efficient LoRA Training for Large Language Models"),
    (demo.RECOMP, "RECOMP: Improving Retrieval-Augmented LMs with Compression and Selective Augmentation"),
    (demo.RAG_END2END, "Fine-tune the Entire RAG Architecture (including DPR retriever) for Question-Answering"),
    (demo.REFCHECKER, "RefChecker: Reference-based Fine-grained Hallucination Checker and Benchmark for "
                      "Large Language Models"),
])
def test_a_small_caps_title_is_read_whole_in_the_case_of_its_source(page, title):
    """A full-size letter is a capital and a small capital is lower case, as the source has them."""
    assert _repaired(page) == title
    assert title.casefold() == page["title"].casefold()      # the title arXiv records (Self-RAG wrote "rag" small)


@pytest.mark.parametrize("page", [demo.LLM_ADAPTERS])
def test_an_ordinary_title_is_left_to_the_largest_font_rule(page):
    assert _repaired(page) == ""


@pytest.mark.parametrize("pieces", [
    # a subtitle in a smaller size on the title's line, in upper and lower case: not small capitals
    [(17.2, 700.0, "Herds"), (13.8, 700.0, "and Their Routes Across the Plains")],
    # one small capital is a mark, not a title in small capitals
    [(17.2, 700.0, "Telemetry Collars for Herds"), (13.8, 700.0, "A")],
    # smaller capitals on another line are an author line or a heading, not part of the title
    [(17.2, 700.0, "Telemetry Collars for Herds"), (13.8, 680.0, "ADA EXAMPLE")],
    # the largest size runs on for more lines than a title has: body text, with an acronym set smaller
    [(17.2, 700.0 - 20 * i, f"Line {i} of a page printed large") for i in range(6)] + [(13.8, 700.0, "NASA")],
])
def test_text_that_is_not_small_capitals_is_not_repaired(pieces):
    segs = [(size, y, text, False) for size, y, text in pieces]
    assert small_caps_title(segs, True, 792.0, "\n".join(t for _s, _y, t in pieces)) == ""


def test_nothing_is_repaired_when_the_page_could_not_be_read():
    assert small_caps_title(demo.segments(demo.SELF_RAG), False, demo.HEIGHT, demo.SELF_RAG["text"]) == ""
    assert small_caps_title([], True, demo.HEIGHT, "") == ""


@pytest.mark.parametrize("page, title", [
    (demo.SELF_RAG, "Self-rag: Learning to Retrieve, Generate, and Critique through Self-Reflection"),
    (demo.RECOMP, "RECOMP: Improving Retrieval-Augmented LMs with Compression and Selective Augmentation"),
    (demo.RAG_END2END, "Fine-tune the Entire RAG Architecture (including DPR retriever) for Question-Answering"),
])
def test_without_matching_page_text_the_pieces_are_joined_by_rule(page, title):
    """A lone capital joins the small capitals after it, no space before punctuation or around a hyphen."""
    assert _repaired(page, text="") == title
    assert _repaired(page, text=page["text"].replace("\n", "\n1 ", 1)) == title   # a mark the pieces lack


@pytest.mark.parametrize("page, slug", [
    (demo.SELF_RAG, "asai-self-rag-learning-to-retrieve"),                # was learning-l-g-r
    (demo.RANDLORA, "albert-randlora-full-rank-parameter-efficient"),     # was efficient-ra-f
    (demo.TRAIN_SMALL, "zhang-train-small-infer-large-memory"),           # was small-i-m-e-ra-t
    (demo.RECOMP, "xu-recomp-improving-retrieval-augmented-lms"),         # was improving-recomp-i-a-lm
    (demo.RAG_END2END, "siriwardhana-fine-tune-the-entire-rag"),          # was siriwardhana-a-template-for-the-arxiv
])
def test_page_one_alone_now_names_the_folder_after_the_paper(page, slug):
    """Offline, with no year and no source: the title and the first author page 1 gives."""
    title = _repaired(page)
    authors = parse_author_lines(author_lines_from_page(page["text"], title))
    assert slugify(Entry(title=title, authors=authors)) == slug


# -- author lines after a repaired title ---------------------------------------------------------------
def test_author_lines_start_after_a_repaired_title():
    title = _repaired(demo.SELF_RAG)
    assert author_lines_from_page(demo.SELF_RAG["text"], title) == ["Akari Asai†, Zeqiu Wu†, Yizhong Wang†§",
                                                                   "†University of Washington"]


# -- the probe ---------------------------------------------------------------------------------------------
def _small_caps_line(y: int, pieces: list[tuple[str, bool]]) -> str:
    """One title line set as LaTeX sets small capitals: full-size capitals, the rest at 80 percent."""
    ops = " ".join(f"/F1 {17 if full else 13.6} Tf ({text}) Tj" for text, full in pieces)
    return f"BT 72 {y} Td {ops} ET"


def _small_caps_paper(path: Path) -> Path:
    first = "\n".join([
        "BT /F1 9 Tf 72 760 Td (Preprint. Under review.) Tj ET",
        _small_caps_line(700, [("S", True), ("ELF", False), ("-", True), ("RAG", False), (": L", True),
                               ("EARNING TO ", False), ("R", True), ("ETRIEVE", False), (", G", True),
                               ("ENERATE", False), (",", True), (" AND", False)]),
        _small_caps_line(680, [("C", True), ("RITIQUE THROUGH ", False), ("S", True), ("ELF", False),
                               ("-R", True), ("EFLECTION", False)]),
    ]).encode("latin-1")
    first += b"\n" + text_ops(["Akari Asai, Zeqiu Wu and Avirup Sil", "University of Washington"], top=650)
    first += b"\n" + text_ops(["Abstract"] + [f"Line {i} of an ordinary page about retrieval, generation and "
                                              "critique." for i in range(6)], top=600)
    rest = [text_ops([f"Page {i} of the body text."]) for i in range(2, 5)]
    rest.append(text_ops(["References", "[1] A. Author. A cited work. In Proceedings, 2020."]))
    return raw_pdf(path, [first] + rest)


def test_the_probe_reads_a_small_caps_title_whole(tmp_path):
    probe = probe_pdf(_small_caps_paper(tmp_path / "self-rag.pdf"))
    assert probe.verdict == "paper"
    assert probe.title == "Self-rag: Learning to Retrieve, Generate, and Critique through Self-Reflection"
    assert probe.title_source == "pdf-small-caps"
    assert probe.author_lines == ["Akari Asai, Zeqiu Wu and Avirup Sil", "University of Washington"]
