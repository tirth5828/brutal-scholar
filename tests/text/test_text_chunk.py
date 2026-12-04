"""chunk(): section-aware, page-anchored passages for the full text."""
from pathlib import Path

from brutal_scholar.contracts import CHUNK_MIN_CHARS, CHUNK_SIZE
from brutal_scholar.text import chunk, pages_to_markdown

FIXTURES = Path(__file__).parent / "fixtures"


def sentences(topic, n):
    return " ".join(f"The {topic} experiment number {k} confirms the earlier finding about {topic}." for k in range(1, n + 1))


def wrap(text, width=60):
    """Hard-wrap like a PDF column, so paragraphs arrive as lines."""
    lines, cur = [], ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > width:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    return "\n".join(lines + [cur])


PAGES = [
    "A Study of Zebra Collars\nAda Example\nAbstract\n" + wrap(sentences("abstract", 6))
    + "\n1 Introduction\n" + wrap(sentences("introduction", 14)),
    wrap(sentences("carryover", 5)) + "\n2 Related Work\n" + wrap(sentences("related", 12))
    + "\n2.1 Collar Hardware\n" + wrap(sentences("hardware", 9)),
    "III. METHOD\n" + wrap(sentences("method", 18)),
    "4 Results\n" + wrap(sentences("results", 10)) + "\nCONCLUSION AND OUTLOOK\n" + wrap(sentences("conclusion", 8)),
    "References\n" + "\n".join(f"[{k}] A. Author and B. Writer. A cited work number {k}. In Proceedings, 2020." for k in range(1, 30)),
    "A Appendix\n" + wrap(sentences("appendix", 12)),
]
MD = pages_to_markdown(PAGES)


def test_sizes_are_within_bounds_and_ords_count_up():
    for size in (400, CHUNK_SIZE, 1600):
        chunks = chunk(MD, size)
        assert len(chunks) >= 3
        assert [c.ord for c in chunks] == list(range(len(chunks)))
        for c in chunks:
            assert CHUNK_MIN_CHARS < len(c.text) <= int(size * 1.5), (size, len(c.text))
    sizes = [len(c.text) for c in chunk(MD)]
    assert sum(sizes) / len(sizes) > 0.5 * CHUNK_SIZE         # chunks aim at the target, they are not slivers
    assert sum(1 for s in sizes if s > CHUNK_SIZE) <= len(sizes) // 3


def test_page_anchors_survive():
    chunks = chunk(MD)
    pages = [c.page for c in chunks]
    assert pages == sorted(pages) and pages[0] == 1
    assert set(pages) >= {1, 2, 3, 4}
    for c in chunks:                                            # a chunk starts on the page its first words are on
        first = " ".join(c.text.split()[:6])
        assert first in " ".join(PAGES[c.page - 1].split()), (c.page, first)
    method = next(c for c in chunks if c.text.startswith("III. METHOD"))
    assert method.page == 3


def test_sections_are_attached():
    chunks = chunk(MD)
    by_section = {}
    for c in chunks:
        by_section.setdefault(c.section, []).append(c)
    assert {"1 Introduction", "2 Related Work", "2.1 Collar Hardware", "III. METHOD", "4 Results",
            "CONCLUSION AND OUTLOOK"} <= set(by_section)
    assert all("introduction experiment" in c.text or "carryover experiment" in c.text for c in by_section["1 Introduction"])
    assert all("hardware experiment" in c.text for c in by_section["2.1 Collar Hardware"])
    assert all("method experiment" in c.text for c in by_section["III. METHOD"])
    assert by_section["2 Related Work"][0].text.startswith("2 Related Work\n\nThe related experiment number 1 ")
    # the introduction runs over the page break and stays one section
    assert any("carryover experiment" in c.text for c in by_section["1 Introduction"])


def test_a_new_section_starts_a_new_chunk():
    for c in chunk(MD):
        for title in ("2 Related Work", "2.1 Collar Hardware", "III. METHOD", "4 Results"):
            assert title not in c.text or c.text.startswith(title)


def test_references_and_what_follows_are_dropped_by_default():
    text = "\n".join(c.text for c in chunk(MD))
    assert "A cited work number" not in text and "appendix experiment" not in text
    assert "conclusion experiment number 8" in text
    with_refs = chunk(MD, include_references=True)
    text = "\n".join(c.text for c in with_refs)
    assert "A cited work number 12" in text and "appendix experiment number 3" in text
    assert any(c.section == "References" and c.page == 5 for c in with_refs)


def test_a_references_line_in_a_table_of_contents_does_not_cut_the_document():
    pages = ["Contents\n1 Introduction\n2 Method\nReferences\n" + wrap(sentences("opening", 4))] + PAGES[1:]
    text = "\n".join(c.text for c in chunk(pages_to_markdown(pages)))
    assert "method experiment number 5" in text and "A cited work number" not in text


def test_chunks_end_at_sentence_ends_and_hyphenation_is_undone():
    chunks = chunk(MD)
    assert all(c.text.rstrip().endswith((".", "?", "!")) for c in chunks)
    md = pages_to_markdown(["1 Introduction\n" + wrap(sentences("alpha", 8)) + "\nThe collars are light-\nweight and the bat-\n"
                            "tery lasts a sea-\nson."])
    assert "The collars are lightweight and the battery lasts a season." in chunk(md)[0].text


def test_running_heads_and_page_numbers_are_not_text_or_headings():
    pages = [f"ZEBRA COLLARS UNDER REVIEW\n{body}\n{n}" for n, body in enumerate(
        [p for p in PAGES[:4]], start=1)]
    chunks = chunk(pages_to_markdown(pages))
    assert all("ZEBRA COLLARS UNDER REVIEW" not in c.text for c in chunks)
    assert all(c.section != "ZEBRA COLLARS UNDER REVIEW" for c in chunks)
    assert any(c.section == "1 Introduction" and "carryover experiment" in c.text for c in chunks)


def test_deterministic():
    a, b = chunk(MD), chunk(MD)
    assert a == b and [c.text for c in a] == [c.text for c in chunk(pages_to_markdown(PAGES))]


def test_empty_and_tiny_input():
    assert chunk("") == [] and chunk("   \n\n") == []
    assert chunk(pages_to_markdown(["too short to keep"])) == []
    assert chunk(pages_to_markdown(["", "", ""])) == []


def test_text_without_sentence_ends_is_cut_at_spaces_within_the_bounds():
    md = pages_to_markdown(["12.5 44.1 0.93 " * 400])          # a table that pypdf flattened into numbers
    chunks = chunk(md, 500)
    assert len(chunks) > 5
    assert all(CHUNK_MIN_CHARS < len(c.text) <= 750 for c in chunks)
    assert all(not c.text.startswith(" ") and not c.text.endswith(" ") for c in chunks)
    assert "".join(c.text.replace(" ", "") for c in chunks) == ("12.5 44.1 0.93 " * 400).replace(" ", "")


# ---- markdown without page marks (arXiv HTML) ------------------------------------------------------

EQUATION = "$$s(q,e)=\\frac{\\exp(\\mathbf{q}^{\\top}\\mathbf{e})}{\\sum_{e^{\\prime}}\\exp(\\mathbf{q}^{\\top}\\mathbf{e}^{\\prime})}$$ (1)"
MULTILINE_EQUATION = "$$\n\\begin{aligned}\na &= b + c \\\\\nd &= e. \\quad F = ma\n\\end{aligned}\n$$"
TABLE = "\n".join(["| Store | NQ | TriviaQA | Size |", "| --- | --- | --- | --- |"]
                  + [f"| Variant number {k} of the store | 4{k}.5 | 5{k}.8 | {k}.0 GB |" for k in range(1, 9)])

ARXIV_MD = f"""# A Study of Zebra Collars

- Ada Example (University of Somewhere)

## Abstract

{sentences("abstract", 5)}

## 1 Introduction

{sentences("introduction", 5)}

{sentences("motivation", 6)}

## 2 Method

{sentences("method", 5)} The score is

{EQUATION}

where bold letters are encodings. {sentences("scoring", 5)}

{MULTILINE_EQUATION}

### 2.1 Update rule

{sentences("update", 6)}

Table 1: Exact match and store size.

{TABLE}

{sentences("table", 6)}

## References

- [1] A. Author. A cited work number 1.
- [2] B. Writer. A cited work number 2.

## Appendix A Details

{sentences("appendix", 6)}
"""


def test_an_equation_and_a_table_stay_whole():
    for size in (300, 500, 800, CHUNK_SIZE):
        chunks = chunk(ARXIV_MD, size)
        text = [c.text for c in chunks]
        assert sum(EQUATION in t for t in text) == 1, size
        assert sum(MULTILINE_EQUATION in t for t in text) == 1, size
        assert sum(TABLE in t for t in text) == 1, size
        for t in text:                                          # no chunk holds a part of either
            assert t.count("$$") % 2 == 0
            assert ("| --- |" in t) == (TABLE in t)
            assert ("Variant number 8" in t) == (TABLE in t)


def test_a_table_longer_than_the_cap_is_still_one_chunk():
    chunks = chunk(ARXIV_MD, 300)
    assert len(TABLE) > 450
    holder = next(c for c in chunks if TABLE in c.text)
    assert holder.section == "2.1 Update rule"
    for c in chunks:
        if c is not holder and "$$" not in c.text:
            assert len(c.text) <= 450


def test_markdown_headings_give_sections_and_no_pages():
    chunks = chunk(ARXIV_MD, 600)
    assert all(c.page is None for c in chunks)
    sections = [c.section for c in chunks]
    assert "Abstract" in sections and "1 Introduction" in sections and "2 Method" in sections and "2.1 Update rule" in sections
    assert all("#" not in c.text.split("\n")[0] for c in chunks)          # headings are kept as plain titles
    text = "\n".join(c.text for c in chunks)
    assert "A cited work number" not in text and "appendix experiment" not in text
    assert "appendix experiment number 2" in "\n".join(c.text for c in chunk(ARXIV_MD, 600, include_references=True))


def test_chunks_prefer_paragraph_boundaries():
    chunks = chunk(ARXIV_MD, 600)
    intro = [c for c in chunks if c.section == "1 Introduction"]
    assert len(intro) == 2
    assert intro[0].text.endswith("introduction experiment number 5 confirms the earlier finding about introduction.")
    assert intro[1].text.startswith("The motivation experiment number 1 ")


def test_chunks_of_converted_arxiv_html():
    from brutal_scholar.arxiv_html import html_to_markdown
    md = html_to_markdown((FIXTURES / "arxiv_paper.html").read_text(encoding="utf-8"))
    chunks = chunk(md, 400, min_chars=100)
    text = "\n".join(c.text for c in chunks)
    assert "Dense passage retrieval for open-domain" not in text          # the bibliography is dropped
    assert any(c.section == "2 Method" and "$$s(q,e)=" in c.text and c.text.count("$$") == 2 for c in chunks)
    assert sum("| Sparse (ours) | 43.9 | 56.1 | $1.6$ |" in c.text and "| Store | Exact match | Exact match | Size (GB) |" in c.text
               for c in chunks) == 1
