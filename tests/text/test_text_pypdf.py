"""The text functions on what pypdf really returns. The scanner opens the PDF; this module never does."""
import pytest

from brutal_scholar.scan import probe_pdf
from brutal_scholar.text import chunk, extract_fields, front, pages_to_markdown, split_pages
from helpers.pdfgen import PAPERS, make_paper


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    path = make_paper(tmp_path_factory.mktemp("pdf") / "zebra.pdf", **PAPERS["zebra"], arxiv_stamp="2501.01234v3")
    probe = probe_pdf(path)
    assert probe.verdict == "paper" and len(probe.pages) == 5
    return probe.pages


def test_round_trip_and_front_on_real_page_texts(pages):
    md = pages_to_markdown(pages)
    assert split_pages(md) == pages
    fr = front(md)
    assert (fr.abstract, fr.intro) == extract_fields(pages[0], pages[1])
    assert fr.abstract.startswith("Zebra herds cross the savanna every season")
    assert fr.intro.startswith("Large herbivores shape the grasslands")


def test_chunks_of_a_real_paper(pages):
    chunks = chunk(pages_to_markdown(pages))
    assert [c.ord for c in chunks] == list(range(len(chunks)))
    assert [c.page for c in chunks] == sorted(c.page for c in chunks)
    sections = [c.section for c in chunks]
    for title in ("1 Introduction", "2 Method", "3 Experiments part 1", "4 Experiments part 2"):
        assert title in sections
    assert next(c for c in chunks if c.section == "2 Method").page == 2
    assert all(200 < len(c.text) <= 1500 for c in chunks)
    assert all("A cited work number" not in c.text for c in chunks)                # the references page is dropped
    assert any("A cited work number 8" in c.text for c in chunk(pages_to_markdown(pages), include_references=True))
