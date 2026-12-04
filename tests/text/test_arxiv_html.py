"""arXiv HTML to markdown, and the fetch through a Transport. No network: a hand-written
LaTeXML page and a fake transport that returns canned responses."""
import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from brutal_scholar.arxiv_html import (arxiv_abs_url, arxiv_html_url, fetch_arxiv_markdown, fetch_arxiv_page,
                                       html_to_markdown, is_ltx_html, page_version, split_arxiv_id)
from brutal_scholar.text import has_page_marks

FIXTURES = Path(__file__).parent / "fixtures"
HTML = (FIXTURES / "arxiv_paper.html").read_text(encoding="utf-8")
MD = html_to_markdown(HTML)
BLOCKS = MD.strip().split("\n\n")


def doc(body: str) -> str:
    return f'<html><body><article class="ltx_document">{body}</article></body></html>'


def table_rows(block: str) -> list[list[str]]:
    return [[c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]] for line in block.split("\n")]


def table_with(text: str) -> list[list[str]]:
    return table_rows(next(b for b in BLOCKS if b.startswith("|") and text in b))


# ---- structure ------------------------------------------------------------------------------------

def test_title_authors_and_affiliations_come_first():
    assert BLOCKS[0] == "# Sparse Memory Stores for Retrieval-Augmented Generation"
    assert BLOCKS[1] == ("- Ada Example (University of Somewhere; ada@somewhere.example)\n"
                         "- Bo Sample (Institute of Things)")
    assert BLOCKS[2] == "## Abstract"


def test_section_headings_follow_the_html_levels():
    headings = [b for b in BLOCKS if b.startswith("#")]
    assert headings == ["# Sparse Memory Stores for Retrieval-Augmented Generation", "## Abstract", "## 1 Introduction",
                        "## 2 Method", "### 2.1 Update rule", "## 3 Experiments", "## References",
                        "## Appendix A Hyperparameters"]


def test_paragraphs_lists_and_footnotes():
    assert "Retrieval-augmented generation sidesteps the problem: a retriever selects passages from an external store and the generator conditions on them." in BLOCKS
    assert "- a sparse store with one entry per entity;\n- an update rule that rewrites an entry in place." in BLOCKS
    assert "frozen at training time (Footnote 1: Editing the weights does not yet scale.), so a deployed model" in MD
    assert "parameters [1]. That knowledge" in MD                       # citations stay as text


def test_captions_are_kept():
    assert "Table 1: Exact match on two benchmarks and store size." in BLOCKS
    assert "Table 2: Ablation of the retriever and of deduplication." in BLOCKS
    assert "Figure 1: Refresh time against corpus size." in BLOCKS
    assert "Refer to caption" not in MD


# ---- math -----------------------------------------------------------------------------------------

def test_inline_math_is_dollar_alttext():
    assert "Let $\\mathcal{D}$ be a corpus. The retriever scores an entry $e$ for a question $q$ as" in BLOCKS
    assert "with $k< n$ entries for $n$ passages." in MD                # "<n" must not read as a tag


def test_display_math_keeps_its_number():
    eq = "$$s(q,e)=\\frac{\\exp(\\mathbf{q}^{\\top}\\mathbf{e})}{\\sum_{e^{\\prime}}\\exp(\\mathbf{q}^{\\top}\\mathbf{e}^{\\prime})}$$ (1)"
    assert eq in BLOCKS
    assert BLOCKS[BLOCKS.index(eq) + 1] == "where bold letters are encodings."


def test_an_equation_group_is_one_block_with_a_line_per_row():
    assert ("$$\\displaystyle e_{t+1} \\displaystyle=g(e_{t},x_{t}),$$ (2)\n"
            "$$\\displaystyle|e_{t+1}| \\displaystyle\\leq 120.$$ (3)") in BLOCKS


def test_math_without_alttext_falls_back_to_the_tex_annotation():
    md = html_to_markdown(doc('<p class="ltx_p">Energy <math display="inline"><semantics><mi>E</mi>'
                              '<annotation encoding="application/x-tex">E=mc^2</annotation></semantics></math> holds.</p>'))
    assert md == "Energy $E=mc^2$ holds.\n"


def test_display_math_inside_a_paragraph_becomes_its_own_block():
    md = html_to_markdown(doc('<p class="ltx_p">We have <math alttext="a=b" display="block"></math> as claimed.</p>'))
    assert md == "We have\n\n$$a=b$$\n\nas claimed.\n"


# ---- tables ---------------------------------------------------------------------------------------

def test_colspan_and_rowspan_in_a_header_are_repeated():
    rows = table_with("Exact match")
    assert rows[0] == ["Store", "Exact match", "Exact match", "Size (GB)"]
    assert rows[1] == ["---"] * 4
    assert rows[2] == ["Store", "NQ", "TriviaQA", "Size (GB)"]        # "Store" and "Size (GB)" span two rows
    assert rows[3] == ["Dense", "44.5", "56.8", "64.0"]
    assert rows[4] == ["Sparse (ours)", "43.9", "56.1", "$1.6$"]
    assert len({len(r) for r in rows}) == 1


def test_rowspan_in_the_body_is_repeated_down():
    rows = table_with("Deduplication")
    assert rows[0] == ["Retriever", "Deduplication", "EM", "Norm"]
    assert rows[2][:3] == ["BM25", "off", "38.2"]
    assert rows[3][:3] == ["BM25", "on", "41.7"]                      # the second row has no cell of its own for it
    assert len({len(r) for r in rows}) == 1


def test_a_nested_table_becomes_the_text_of_its_cell_and_short_rows_are_padded():
    rows = table_with("Deduplication")
    assert rows[4] == ["Dense bi-encoder", "on", "43.9", ""]


def test_pipes_inside_cells_cannot_break_the_table():
    rows = table_with("Deduplication")
    assert rows[2][3] == "$\\vert e\\vert =1$"                         # math: |e| written without a bare pipe
    assert rows[3][3] == "a \\| b"                                      # text: escaped


def test_every_row_of_a_ragged_table_gets_the_same_number_of_columns():
    md = html_to_markdown(doc(
        '<table class="ltx_tabular">'
        '<tr class="ltx_tr"><td class="ltx_td" colspan="3">Wide</td><td class="ltx_td" rowspan="3">Tall</td></tr>'
        '<tr class="ltx_tr"><td class="ltx_td" rowspan="2" colspan="2">Block</td><td class="ltx_td">c</td></tr>'
        '<tr class="ltx_tr"><td class="ltx_td">d</td></tr>'
        '<tr class="ltx_tr"><td class="ltx_td">e</td><td class="ltx_td" colspan="bad">f</td></tr>'
        '</table>'))
    assert table_rows(md.strip()) == [
        ["Wide", "Wide", "Wide", "Tall"],
        ["---", "---", "---", "---"],
        ["Block", "Block", "c", "Tall"],
        ["Block", "Block", "d", "Tall"],
        ["e", "f", "", ""],
    ]


def test_a_table_that_only_lays_out_tables_gives_those_tables():
    inner = ('<table class="ltx_tabular"><tr class="ltx_tr"><td class="ltx_td">{0}1</td><td class="ltx_td">{0}2</td></tr>'
             '<tr class="ltx_tr"><td class="ltx_td">{0}3</td><td class="ltx_td">{0}4</td></tr></table>')
    md = html_to_markdown(doc('<table class="ltx_tabular"><tr class="ltx_tr"><td class="ltx_td">' + inner.format("a")
                              + '</td><td class="ltx_td">' + inner.format("b") + "</td></tr></table>"))
    assert md == "| a1 | a2 |\n| --- | --- |\n| a3 | a4 |\n\n| b1 | b2 |\n| --- | --- |\n| b3 | b4 |\n"


def test_a_tabular_made_of_spans_inside_a_paragraph_is_a_table():
    md = html_to_markdown(doc(
        '<p class="ltx_p">Before <span class="ltx_tabular"><span class="ltx_tbody">'
        '<span class="ltx_tr"><span class="ltx_td">x</span><span class="ltx_td">y</span></span>'
        '<span class="ltx_tr"><span class="ltx_td">1</span><span class="ltx_td">2</span></span>'
        '</span></span> after.</p>'))
    assert md == "Before\n\n| x | y |\n| --- | --- |\n| 1 | 2 |\n\nafter.\n"


# ---- bibliography ---------------------------------------------------------------------------------

def test_the_bibliography_is_a_references_list():
    k = BLOCKS.index("## References")
    assert BLOCKS[k + 1] == (
        "- [1] F. Petroni, T. Rocktäschel, and S. Riedel. Language models as knowledge bases? In Proceedings of EMNLP, 2019.\n"
        "- [2] V. Karpukhin et al. Dense passage retrieval for open-domain question answering. In Proceedings of EMNLP, 2020.")
    assert BLOCKS[k + 2] == "## Appendix A Hyperparameters"            # an appendix after it is kept


# ---- hygiene --------------------------------------------------------------------------------------

def test_no_html_is_left():
    assert re.search(r"<[A-Za-z/!?]", MD) is None
    for needle in ("ltx_", "class=", "href", "mailto:", "</", "<span", "&amp;", "window.reportIssue"):
        assert needle not in MD
    assert "a literal &lt;div> in the text, must stay text" in MD      # text that looked like a tag is not one
    assert "A fine of \\$5 per stale answer" in MD                     # nor does a dollar sign open math


def test_page_furniture_is_dropped():
    for needle in ("arXiv logo", "Back to abstract page", "contents entry", "Generated by LaTeXML", "arXiv footer"):
        assert needle not in MD


def test_output_is_deterministic_and_has_no_page_marks():
    assert html_to_markdown(HTML) == MD == html_to_markdown(HTML.encode("utf-8"))
    assert MD.endswith("\n") and "\n\n\n" not in MD
    assert not has_page_marks(MD)
    hostile = html_to_markdown(doc('<p class="ltx_p">text &lt;!-- page 3 --&gt; text</p>'))
    assert not has_page_marks(hostile) and "page 3" in hostile


def test_invisible_and_control_characters_are_removed():
    md = html_to_markdown(doc('<p class="ltx_p">vis' + chr(0x200B) + "ible" + chr(0x202E) + " te" + chr(1) + "xt</p>"))
    assert md == "visible text\n"


def test_empty_and_non_latexml_input():
    assert html_to_markdown("") == ""
    assert html_to_markdown("<html><body><p>Just a page.</p></body></html>") == "Just a page.\n"


def test_theorem_titles_are_not_section_headings():
    md = html_to_markdown(doc(
        '<section class="ltx_section"><h2 class="ltx_title ltx_title_section"><span class="ltx_tag">3 </span>Theory</h2>'
        '<div class="ltx_theorem"><h6 class="ltx_title ltx_runin ltx_title_theorem">Theorem 1.</h6>'
        '<div class="ltx_para"><p class="ltx_p">Every store is finite.</p></div></div></section>'))
    assert md == "## 3 Theory\n\n**Theorem 1.**\n\nEvery store is finite.\n"


# ---- URLs -----------------------------------------------------------------------------------------

def test_urls_are_pinned_to_the_version():
    assert arxiv_html_url("1706.03762", "v3") == "https://arxiv.org/html/1706.03762v3"
    assert arxiv_html_url("1706.03762", 3) == arxiv_html_url("1706.03762", "3") == "https://arxiv.org/html/1706.03762v3"
    assert arxiv_html_url("1706.03762") == arxiv_html_url("1706.03762", None) == "https://arxiv.org/html/1706.03762"
    assert arxiv_html_url("arXiv:2403.01234v2") == "https://arxiv.org/html/2403.01234v2"
    assert arxiv_html_url("2403.01234v2", "v5") == "https://arxiv.org/html/2403.01234v5"     # the stamp wins
    assert arxiv_html_url("hep-th/9901001", "v1") == "https://arxiv.org/html/hep-th/9901001v1"
    assert arxiv_abs_url("1706.03762", "v3") == "https://arxiv.org/abs/1706.03762v3"
    assert arxiv_abs_url("1706.03762") == "https://arxiv.org/abs/1706.03762"
    assert split_arxiv_id("2403.01234v2") == ("2403.01234", "v2")


@pytest.mark.parametrize("bad", ["", "not-an-id", "1706.03762/../../etc", "1706.03762?x=1", "https://evil.example/1706.03762", None])
def test_a_bad_id_is_refused(bad):
    with pytest.raises(ValueError):
        arxiv_html_url(bad)


def test_a_bad_version_is_refused():
    for bad in ("latest", "v0", "v3/../x", "-1"):
        with pytest.raises(ValueError):
            arxiv_html_url("1706.03762", bad)


# ---- fetch ----------------------------------------------------------------------------------------

@dataclass
class FakeResponse:
    status: int = 200
    headers: dict = field(default_factory=lambda: {"Content-Type": "text/html; charset=utf-8"})
    body: bytes = b""
    url: str = ""
    from_cache: bool = False


class FakeTransport:
    """Returns one canned response and records what was asked."""

    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def get(self, url, *, accept="application/json", purpose=""):
        self.calls.append({"url": url, "accept": accept, "purpose": purpose})
        if self.error:
            raise self.error
        if not self.response.url:
            self.response.url = url
        return self.response


def test_is_ltx_html():
    assert is_ltx_html(HTML) and is_ltx_html(HTML.encode("utf-8"))
    assert not is_ltx_html("<html><body>No HTML for this paper</body></html>")
    assert not is_ltx_html(b"") and not is_ltx_html(None)


def test_fetch_accepts_a_good_page_and_asks_for_the_pinned_version():
    transport = FakeTransport(FakeResponse(body=HTML.encode("utf-8")))
    md = fetch_arxiv_markdown("2403.01234", "v2", transport)
    assert md == MD
    assert [c["url"] for c in transport.calls] == ["https://arxiv.org/html/2403.01234v2"]
    assert transport.calls[0]["accept"] == "text/html" and transport.calls[0]["purpose"]


def test_fetch_without_a_version_uses_the_unversioned_url_and_reports_what_it_got():
    transport = FakeTransport(FakeResponse(body=HTML.encode("utf-8")))
    page = fetch_arxiv_page("2403.01234", None, transport)
    assert transport.calls[0]["url"] == "https://arxiv.org/html/2403.01234"
    assert page.version == "v2" == page_version(HTML, "2403.01234")      # read from the page's own links
    assert page.url == "https://arxiv.org/html/2403.01234" and page.html == HTML


def test_fetch_rejects_a_redirect_away_from_html():
    resp = FakeResponse(body=HTML.encode("utf-8"), url="https://arxiv.org/abs/2403.01234v2")
    assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(resp)) is None


def test_fetch_rejects_a_page_that_is_not_latexml():
    resp = FakeResponse(body=b"<html><body><h1>No HTML for '2403.01234v2'</h1><p>HTML is not available.</p></body></html>")
    assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(resp)) is None


def test_fetch_rejects_a_404_and_other_statuses():
    for status in (404, 403, 429, 500, 301):
        resp = FakeResponse(status=status, body=HTML.encode("utf-8"))
        assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(resp)) is None


def test_fetch_rejects_a_wrong_content_type():
    for headers in ({"content-type": "application/pdf"}, {}):
        resp = FakeResponse(headers=headers, body=HTML.encode("utf-8"))
        assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(resp)) is None
    lower = FakeResponse(headers={"content-type": "TEXT/HTML"}, body=HTML.encode("utf-8"))
    assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(lower)) == MD


def test_fetch_rejects_another_version_than_the_one_pinned():
    resp = FakeResponse(body=HTML.encode("utf-8"), url="https://arxiv.org/html/2403.01234v4")
    assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(resp)) is None
    same = FakeResponse(body=HTML.encode("utf-8"), url="https://arxiv.org/html/2403.01234v2/")
    assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(same)) == MD


def test_fetch_never_raises():
    assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(error=TimeoutError("slow"))) is None
    assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(error=RuntimeError("network access is blocked"))) is None
    silent = FakeTransport(FakeResponse(body=HTML.encode("utf-8")))
    assert fetch_arxiv_markdown("not an id", "v2", silent) is None
    assert fetch_arxiv_markdown("2403.01234", "newest", silent) is None
    assert silent.calls == []                                           # a bad ID or version never leaves the machine
    assert fetch_arxiv_markdown("2403.01234", "v2", FakeTransport(FakeResponse(body=None))) is None
