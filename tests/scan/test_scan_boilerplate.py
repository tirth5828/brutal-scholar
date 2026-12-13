"""Template boilerplate ("A template for the arxiv style", "Preprint. Under review.", a venue header)
is never taken for a paper's title, nor for one of its author lines."""
import pytest

from brutal_scholar.scan import author_lines_from_page, is_boilerplate_title, probe_pdf, small_caps_title

from . import demo_page1 as demo
from .pdfs import make


@pytest.mark.parametrize("text", [
    "A template for the arxiv style", "A Template for the arXiv Style",
    "Preprint.", "Preprint", "A PREPRINT", "Preprint. Under review.", "Preprint. Work in progress.",
    "Published as a conference paper at ICLR 2025", "Under review as a conference paper at ICLR 2024",
    "Published as a workshop paper at ICLR 2024",
    "Proceedings of the 62nd Annual Meeting of the Association for Computational Linguistics",
    "  Preprint. Under review.  ",
])
def test_template_boilerplate_is_recognised(text):
    assert is_boilerplate_title(text)


@pytest.mark.parametrize("text", [
    "", "Preprint Servers and the Speed of Science", "A Template-Based Approach to Relation Extraction",
    "Published Benchmarks Overstate Progress", "Proceedings-Level Summaries of Shared Tasks",
    *(p["title"] for p in demo.SMALL_CAPS),
])
def test_a_real_title_is_not_boilerplate(text):
    assert not is_boilerplate_title(text)


def test_author_lines_skip_the_boilerplate_between_title_and_authors():
    page = demo.RAG_END2END
    title = small_caps_title(demo.segments(page), True, demo.height(page), page["text"])
    assert author_lines_from_page(page["text"], title) == [
        "Shamane Siriwardhana", "Auckland Bioengineering Instutute", "Rivindu Weerasekera",
        "The University of Auckland", "June 23, 2021"]                  # "A PREPRINT" left out


@pytest.mark.parametrize("header", ["Preprint. Under review.", "Published as a conference paper at ICLR 2025"])
def test_author_lines_without_a_title_skip_a_header(header):
    assert author_lines_from_page(f"{header}\nAda Example\nAbstract\nWe study herds.", "") == ["Ada Example"]


def test_a_template_metadata_title_never_stands_in_for_a_short_title(tmp_path):
    probe = probe_pdf(make(tmp_path / "p.pdf", title="Collars", title_size=22,
                           meta_title="A template for the arxiv style"))
    assert (probe.title, probe.title_source) == ("Collars", "pdf-largest-font")
    assert probe.meta_title == "A template for the arxiv style"          # the PDF's own field, as it is


def test_a_boilerplate_line_in_the_largest_font_is_not_the_title(tmp_path):
    probe = probe_pdf(make(tmp_path / "p.pdf", title="Preprint. Under review.", title_size=22,
                           meta_title="Collars: Telemetry for Migrating Herds"))
    assert (probe.title, probe.title_source) == ("Collars: Telemetry for Migrating Herds", "pdf-metadata")
