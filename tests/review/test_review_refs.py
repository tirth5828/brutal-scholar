"""References in `review integrity`: split one per entry, matched only to the right record, looked up cheapest first.

The ACL-style list below is the text pypdf gave for the reference section of a real ACL paper
(arXiv:2406.13692, CC BY 4.0, the demo folder's draft), cut to the entries that broke the old splitter
and the ones around them, with a page break and a page number left in.
"""
import json
import urllib.parse
from pathlib import Path

import pytest

from brutal_scholar import integrity
from brutal_scholar.integrity import Ref, refs_from_pdf

CROSSREF = "https://api.crossref.org/works?query.bibliographic={q}&rows=5&select=DOI,title,author,container-title,issued,type,abstract,license"
OPENALEX = ("https://api.openalex.org/works?search={q}&per_page=5&select=id,doi,title,publication_year,type,ids,"
            "authorships,primary_location,best_oa_location,locations,open_access,abstract_inverted_index,cited_by_count")
ARXIV = "https://export.arxiv.org/api/query?id_list={ids}"

ACL_PAGE_1 = """Some closing words of the conclusion.
References
Akari Asai, Zeqiu Wu, Yizhong Wang, Avirup Sil, and
Hannaneh Hajishirzi. 2024. Self-RAG: Learning to
retrieve, generate, and critique through self-reflection.
In The Twelfth International Conference on Learning
Representations.
Amos Azaria and Tom Mitchell. 2023. The internal
state of an llm knows when its lying. ArXiv preprint,
abs/2304.13734.
Payal Bajaj, Daniel Campos, Nick Craswell, Li Deng,
Jianfeng Gao, Xiaodong Liu, Rangan Majumder,
Andrew McNamara, Bhaskar Mitra, Tri Nguyen,
et al. 2016. Ms marco: A human generated ma-
chine reading comprehension dataset. ArXiv preprint,
abs/1611.09268.
10"""

ACL_PAGE_2 = """Sebastian Borgeaud, Arthur Mensch, Jordan Hoffmann,
Trevor Cai, Eliza Rutherford, Katie Millican, George
van den Driessche, Jean-Baptiste Lespiau, Bogdan
Damoc, Aidan Clark, Diego de Las Casas, Aurelia
Guy, Jacob Menick, Roman Ring, Tom Hennigan,
Saffron Huang, Loren Maggiore, Chris Jones, Albin
Cassirer, Andy Brock, Michela Paganini, Geoffrey
Irving, Oriol Vinyals, Simon Osindero, Karen Si-
monyan, Jack W. Rae, Erich Elsen, and Laurent Sifre.
2022. Improving language models by retrieving from
trillions of tokens. In International Conference on
Machine Learning, ICML 2022, 17-23 July 2022, Bal-
timore, Maryland, USA, volume 162 of Proceedings
of Machine Learning Research, pages 2206–2240.
PMLR.
Chung-Ching Chang, David Reitter, Renat Aksitov, and
Yun-Hsuan Sung. 2023. Kl-divergence guided tem-
perature sampling. CoRR, abs/2306.01286.
Tianqi Chen and Carlos Guestrin. 2016. Xgboost: A
scalable tree boosting system. In Proceedings of the
22nd ACM SIGKDD International Conference on
Knowledge Discovery and Data Mining, San Fran-
cisco, CA, USA, August 13-17, 2016, pages 785–794.
ACM.
Ori Ram, Yoav Levine, Itay Dalmedigos, Dor Muhlgay,
Amnon Shashua, Kevin Leyton-Brown, and Yoav
Shoham. 2023. In-context retrieval-augmented lan-
guage models. Transactions of the Association for
Computational Linguistics, 11:1316–1331.
S. E. Robertson and S. Walker. 1994. Some simple
effective approximations to the 2-poisson model for
probabilistic weighted retrieval. In SIGIR ’94, pages
232–241, London. Springer London.
Weijia Shi, Sewon Min, Maria Lomeli, Chunting Zhou,
Margaret Li, Xi Victoria Lin, Noah A. Smith, Luke
Zettlemoyer, Wen-tau Yih, and Mike Lewis. 2024b.
In-context pretraining: Language modeling beyond
document boundaries. In The Twelfth International
Conference on Learning Representations, ICLR 2024,
Vienna, Austria, May 7-11, 2024. OpenReview.net.
Liyan Tang, Philippe Laban, and Greg Durrett. 2024.
Minicheck: Efficient fact-checking of llms on ground-
ing documents. arXiv preprint arXiv:2404.10774.
Yelp. 2021. Yelp open dataset.
Yue Zhang, Yafu Li, Leyang Cui, Deng Cai, Lemao Liu,
Tingchen Fu, Xinting Huang, Enbo Zhao, Yu Zhang,
Yulong Chen, et al. 2023. Siren’s song in the ai ocean:
a survey on hallucination in large language models.
ArXiv preprint, abs/2309.01219.
Supplementary Material: Appendices
A SYNCHECK Details
Feature Type Alias Range"""

ACL_EXPECTED = [  # (first author's family name, year, start of the title, arXiv ID)
    ("Asai", 2024, "Self-RAG: Learning to retrieve", None),
    ("Azaria", 2023, "The internal state of an llm", "2304.13734"),
    ("Bajaj", 2016, "Ms marco: A human generated machine reading", "1611.09268"),
    ("Borgeaud", 2022, "Improving language models by retrieving", None),
    ("Chang", 2023, "Kl-divergence guided temperature sampling", "2306.01286"),
    ("Chen", 2016, "Xgboost: A scalable tree boosting system", None),
    ("Ram", 2023, "In-context retrieval-augmented language models", None),
    ("Robertson", 1994, "Some simple effective approximations", None),
    ("Shi", 2024, "In-context pretraining: Language modeling", None),
    ("Tang", 2024, "Minicheck: Efficient fact-checking", "2404.10774"),
    ("Yelp", 2021, "Yelp open dataset", None),
    ("Zhang", 2023, "Siren’s song in the ai ocean", "2309.01219"),
]


def _q(text):
    return urllib.parse.quote(text, safe="")


def _words(title):
    from brutal_scholar.sources import query_words
    return _q(query_words(title))


def _work(title, authors, *, year=2023, kind=None, source="crossref"):
    from brutal_scholar.model import Author, Ids
    from brutal_scholar.sources import Work
    return Work(source=source, title=title, authors=[Author(name=a) for a in authors], year=year, ids=Ids(),
                extra={"type": kind} if kind else {})


def _crossref_item(title, family, given, year, *, doi="10.1000/x", kind="proceedings-article"):
    return {"DOI": doi, "title": [title], "author": [{"given": given, "family": family}],
            "issued": {"date-parts": [[year]]}, "type": kind}


def _crossref_body(*items):
    return json.dumps({"message": {"items": list(items)}})


def _openalex_body(*works):
    return json.dumps({"results": [{"id": f"https://openalex.org/W{i + 1}", "title": t, "publication_year": y,
                                    "type": "article", "authorships": [{"author": {"display_name": a}} for a in au]}
                                   for i, (t, au, y) in enumerate(works)]})


def _atom(*entries):
    """An arXiv API answer: entries of (id, title, [authors], year)."""
    body = "".join(
        f"<entry><id>http://arxiv.org/abs/{i}v1</id><title>{t}</title><published>{y}-01-15T00:00:00Z</published>"
        + "".join(f"<author><name>{a}</name></author>" for a in au) + "</entry>" for i, t, au, y in entries)
    return ('<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom" '
            f'xmlns:arxiv="http://arxiv.org/schemas/atom">{body}</feed>')


def _md_draft(drafts, refs_text: str) -> Path:
    md = drafts / "draft.md"
    md.write_text("# A draft\n\nSome text of the draft.\n\n" + refs_text + "\n", encoding="utf-8")
    return md


def _start(paths, draft, **kw):
    from brutal_scholar import review
    return Path(review.start(paths, draft=str(draft), venue="acl", year=2026, **kw)["dir"])


def _scan(paths, rdir, transport, **kw):
    from brutal_scholar.config import Config
    out = integrity.scan(paths, rdir, config=Config(), transport=transport, **kw)
    return out, json.loads((rdir / "integrity.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- 1. splitting


def test_an_acl_style_list_is_split_at_every_author_list():
    refs = refs_from_pdf([ACL_PAGE_1, ACL_PAGE_2])
    got = [(r.authors[0] if r.authors else None, r.year, r.title, r.arxiv) for r in refs]
    assert len(refs) == len(ACL_EXPECTED), [g[0] for g in got]
    for (fam, year, title, arxiv), r in zip(ACL_EXPECTED, refs):
        assert r.authors == [fam], r.raw[:80]
        assert r.year == year and r.title.startswith(title), (r.title, r.raw[:80])
        assert r.arxiv == arxiv, r.raw[-60:]
        assert r.parsed == "pdf-unnumbered"
    assert all("Azaria" not in r.raw for r in refs if r.authors != ["Azaria"])   # never merged into a neighbour
    assert refs[4].raw.startswith("Chung-Ching Chang") and refs[5].raw.endswith("pages 785–794. ACM.")
    assert not any("SYNCHECK" in r.raw or r.raw.strip() == "10" for r in refs)    # the appendix and page number


def test_a_names_first_list_with_title_case_titles_is_split_per_reference():
    page = """References
Ashish Vaswani, Noam Shazeer, Niki Parmar, Jakob Uszkoreit, Llion Jones, Aidan N.
Gomez, Lukasz Kaiser, and Illia Polosukhin.
Attention Is All You Need.
In Advances in Neural Information Processing Systems, pages 5998-6008, 2017.
Ian Goodfellow, Jean Pouget-Abadie, Mehdi Mirza, Bing Xu, David Warde-Farley, Sherjil Ozair,
Aaron Courville, and Yoshua Bengio.
Generative Adversarial Nets.
In Advances in Neural Information Processing Systems, 2014.
Diederik P. Kingma and Jimmy Ba. Adam: A method for stochastic optimization. In ICLR, 2015.
A Proofs
Proof of Theorem 1. The claim follows from the lemma."""
    refs = refs_from_pdf([page])
    assert [(r.authors, r.year) for r in refs] == [(["Vaswani"], 2017), (["Goodfellow"], 2014), (["Kingma"], 2015)]
    assert [r.title for r in refs] == ["Attention Is All You Need", "Generative Adversarial Nets",
                                       "Adam: A method for stochastic optimization"]
    assert "Proof of Theorem" not in refs[-1].raw


def test_a_numbered_list_keeps_going_after_lost_labels_and_finds_a_label_mid_line():
    page = "\n".join(["References",
                      "[1] Ada Lovelace. Notes on the analytical engine. Journal of Imaginary Learning, 1843.",
                      "[2] Alan Turing. Computing machinery and intelligence. Mind, 1950.",
                      # [3] and [4] lost by the text extraction: their text ran into [2]'s
                      "Claude Shannon. A mathematical theory of communication. 1948.",
                      "[5] Grace Hopper. The education of a computer. 1952. [6] John McCarthy. Recursive functions",
                      "of symbolic expressions. Communications of the ACM, 1960.",
                      "[7] Edsger Dijkstra. Go to statement considered harmful. 1968."])
    refs = refs_from_pdf([page])
    assert [r.authors for r in refs] == [["Lovelace"], ["Turing"], ["Hopper"], ["McCarthy"], ["Dijkstra"]]
    assert refs[3].title == "Recursive functions of symbolic expressions"      # the label found mid-line
    assert refs[4].year == 1968                                              # the old splitter stopped at [5]


# --------------------------------------------------------------------------- 3 and 4. identifiers and years


@pytest.mark.parametrize("text, arxiv", [
    ("Amos Azaria and Tom Mitchell. 2023. The internal state. ArXiv preprint, abs/2304.13734.", "2304.13734"),
    ("A. Author. 2024. A title. arXiv:2310.12345.", "2310.12345"),
    ("A. Author. 2024. A title. arXiv preprint arXiv:2310.12345, 2024.", "2310.12345"),
    ("A. Author. 2024. A title. CoRR abs/2310.12345.", "2310.12345"),
    ("A. Author. 2024. A title. CoRR, abs/2306.01286.", "2306.01286"),
    ("A. Author. 2024. A title. https://arxiv.org/abs/2310.12345v2.", "2310.12345"),
    ("A. Author. 2019. A title. arXiv:hep-th/9711200.", "hep-th/9711200"),
])
def test_every_way_of_writing_an_arxiv_id_is_parsed(text, arxiv):
    ref = refs_from_pdf(["References\n" + text])[0]
    assert ref.arxiv == arxiv


def test_an_arxiv_doi_and_a_dblp_style_bib_entry_give_the_arxiv_id(tmp_path):
    assert integrity.ref_ids(Ref(n=1, doi="10.48550/arxiv.2310.12345")) == ("2310.12345", None)
    assert integrity.ref_ids(Ref(n=1, doi="10.18653/v1/n19-1423", arxiv="2310.12345v3")) == ("2310.12345",
                                                                                           "10.18653/v1/n19-1423")
    bib = tmp_path / "refs.bib"
    bib.write_text("@article{dblp,\n  title = {A Title},\n  author = {Doe, Jane},\n  journal = {CoRR},\n"
                   "  volume = {abs/2306.01286},\n  year = {2023}\n}\n", encoding="utf-8")
    assert integrity.refs_from_bib([str(bib)], ["dblp"])[0].arxiv == "2306.01286"


@pytest.mark.parametrize("raw, title, year", [
    ("Weijia Shi, Sewon Min, and Mike Lewis. 2024b. In-context pretraining: Language modeling beyond document "
     "boundaries. In ICLR.", "In-context pretraining: Language modeling beyond document boundaries", 2024),
    ("Ori Ram and Yoav Shoham. 2023. In-context retrieval-augmented language models. Transactions of the ACL.",
     "In-context retrieval-augmented language models", 2023),
    ("Jane Doe. 2024b. In Proceedings of a workshop.", "", 2024),
])
def test_a_year_token_never_becomes_a_title(raw, title, year):
    got_title, _, got_year = integrity._guess(raw)
    assert got_title == title and got_year == year


def test_a_year_with_a_letter_is_read_and_an_arxiv_number_is_not_a_year():
    assert integrity._year("Shi et al. 2024b. A title") == 2024
    assert integrity._year("CoRR abs/2012.12345") is None


# --------------------------------------------------------------------------- 2. what counts as verified


def test_a_neighbouring_entry_or_another_first_author_never_verifies():
    asai = Ref(n=1, title="Self-RAG: Learning to retrieve, generate, and critique through self-reflection",
               authors=["Asai"], year=2024, parsed="pdf-unnumbered",
               raw="Akari Asai, Zeqiu Wu. 2024. Self-RAG: Learning to retrieve, generate, and critique through "
                   "self-reflection. In ICLR.")
    neighbour = _work("The Internal State of an LLM Knows When It's Lying", ["Amos Azaria", "Tom Mitchell"])
    assert integrity._judge(asai, neighbour) is None
    same_title = _work("Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection",
                       ["Someone Else", "Akari Asai"], year=2024)
    v = integrity._judge(asai, same_title)
    assert v["status"] == "mismatch" and v["differs"] == ["authors"] and "first author" in v["notes"][0]
    right = _work("Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection",
                  ["Akari Asai", "Zeqiu Wu"], year=2023)
    assert integrity._judge(asai, right)["status"] == "verified"


def test_a_title_inside_a_longer_one_is_not_the_same_title():
    assert integrity.title_similarity("Attention is all you need",
                                      "Attention is all you need in speech separation") < 90
    assert integrity.title_similarity("RE- COMP: improving retrieval-augmented lms with context compression and "
                                      "selective augmentation", "RECOMP: Improving Retrieval-Augmented LMs with "
                                      "Compression and Selective Augmentation") >= 90


def test_a_proceedings_volume_never_verifies_a_paper():
    see = Ref(n=1, title="Get to the point: Summarization with pointer-generator networks", authors=["See"],
              year=2017, parsed="pdf-unnumbered", raw="Abigail See, Peter J. Liu. 2017. Get to the point: "
              "Summarization with pointer-generator networks. In Proceedings of the 55th Annual Meeting of the ACL.")
    volume = _work("Proceedings of the 55th Annual Meeting of the Association for Computational Linguistics "
                   "(Volume 1: Long Papers)", ["Regina Barzilay"], year=2017, kind="proceedings")
    assert integrity._judge(see, volume) is None
    typed = _work("Get to the point: Summarization with pointer-generator networks", ["Abigail See"], year=2017,
                  kind="proceedings")
    assert integrity._judge(see, typed) is None                     # its type alone rules it out
    named = _work("Proceedings of the 55th Annual Meeting of the ACL", ["Abigail See"], year=2017)
    assert integrity._judge(see, named) is None                     # and so does a volume's name
    by_id = integrity._judge(see, volume, by_id=True)
    assert by_id["status"] == "mismatch" and "proceedings volume" in by_id["notes"][0]
    paper = _work("Get To The Point: Summarization with Pointer-Generator Networks", ["Abigail See"], year=2017,
                  kind="proceedings-article")
    assert integrity._judge(see, paper)["status"] == "verified"


# --------------------------------------------------------------------------- 3 and 5. the order of the lookups


ARXIV_ONLY = """References
Amos Azaria and Tom Mitchell. 2023. The internal
state of an llm knows when its lying. ArXiv preprint,
abs/2304.13734.
Liyan Tang, Philippe Laban, and Greg Durrett. 2024.
Minicheck: Efficient fact-checking of llms on ground-
ing documents. arXiv preprint arXiv:2404.10774."""


def test_arxiv_ids_are_looked_up_at_arxiv_in_one_batch_and_cost_no_openalex_budget(paths, drafts):
    from brutal_scholar.http import ReplayTransport
    replay = ReplayTransport(budget=50)
    replay.add(ARXIV.format(ids="2304.13734,2404.10774") + "&max_results=2", body=_atom(
        ("2304.13734", "The Internal State of an LLM Knows When It's Lying", ["Amos Azaria", "Tom Mitchell"], 2023),
        ("2404.10774", "MiniCheck: Efficient Fact-Checking of LLMs on Grounding Documents",
         ["Liyan Tang", "Philippe Laban", "Greg Durrett"], 2024)))
    rdir = _start(paths, _md_draft(drafts, ARXIV_ONLY))
    out, data = _scan(paths, rdir, replay)
    assert [r["status"] for r in data["references"]] == ["verified", "verified"]
    assert all(r["record"]["source"] == "arxiv" and r["checked"] == [{"source": "arxiv", "status": "ok"}]
               for r in data["references"])
    assert [r["url"] for r in replay.requests] == [ARXIV.format(ids="2304.13734,2404.10774") + "&max_results=2"]
    assert data["summary"]["openalex_units"] == 0 and data["openalex"]["units_spent"] == 0
    assert out["openalex"]["searches_left_before"] == 50


def test_crossref_is_asked_before_openalex_and_the_units_spent_are_reported(paths, drafts):
    from brutal_scholar.http import ReplayTransport
    text = ("References\nJane Quorble and Ann Example. 2021. Folding gradients for sparse hypergraphs. In "
            "Proceedings of an imaginary conference.\nAbigail See, Peter J. Liu, and Christopher D. Manning. 2017. "
            "Get to the point: Summarization with pointer-generator networks. In Proceedings of ACL.")
    rdir = _start(paths, _md_draft(drafts, text))
    from brutal_scholar.text import split_pages
    refs = refs_from_pdf(split_pages((rdir / "draft.md").read_text(encoding="utf-8")))
    q1, q2 = (integrity._Checker._query(r) for r in refs)
    replay = ReplayTransport(budget=50)
    # Quorble: Crossref has only a neighbour; OpenAlex has the paper (one title search: one unit).
    replay.add(CROSSREF.format(q=_q(q1)), body=_crossref_body(
        _crossref_item("Get to the point: Summarization with pointer-generator networks", "See", "Abigail", 2017)))
    replay.add(OPENALEX.format(q=_words(refs[0].title)), body=_openalex_body(
        ("Folding Gradients for Sparse Hypergraphs", ["Jane Quorble", "Ann Example"], 2021)),
        headers={"Content-Type": "application/json"})
    # See: Crossref has the proceedings volume first and the paper second; OpenAlex is never asked.
    replay.add(CROSSREF.format(q=_q(q2)), body=_crossref_body(
        _crossref_item("Proceedings of the 55th Annual Meeting of the Association for Computational Linguistics",
                       "Barzilay", "Regina", 2017, doi="10.18653/v1/p17-1", kind="proceedings"),
        _crossref_item("Get To The Point: Summarization with Pointer-Generator Networks", "See", "Abigail", 2017,
                       doi="10.18653/v1/p17-1099")))
    out, data = _scan(paths, rdir, replay)
    quorble, see = data["references"]
    assert [c["source"] for c in quorble["checked"]] == ["crossref", "openalex"] and quorble["status"] == "verified"
    assert quorble["record"]["source"] == "openalex"
    assert [c["source"] for c in see["checked"]] == ["crossref"] and see["status"] == "verified"
    assert see["record"]["doi"] == "10.18653/v1/p17-1099"           # the paper, not its proceedings volume
    assert data["summary"]["openalex_units"] == 1 and data["openalex"]["units_spent"] == 1
    assert out["summary"]["openalex_units"] == 1


def test_a_low_openalex_budget_is_reported_before_the_scan_and_spent_searches_are_deferred(paths, drafts):
    from brutal_scholar.http import ReplayTransport
    text = "References\nJane Quorble and Ann Example. 2021. Folding gradients for sparse hypergraphs. In Proc. X."
    rdir = _start(paths, _md_draft(drafts, text))
    from brutal_scholar.text import split_pages
    ref = refs_from_pdf(split_pages((rdir / "draft.md").read_text(encoding="utf-8")))[0]
    replay = ReplayTransport(budget=0)
    replay.add(CROSSREF.format(q=_q(integrity._Checker._query(ref))), body=_crossref_body())
    out, data = _scan(paths, rdir, replay)
    assert any("sources budget" in w and "0 more title search" in w for w in data["warnings"])
    r = data["references"][0]
    assert r["status"] == "deferred" and any("budget" in n for n in r["notes"])
    assert not any("openalex" in q["url"] for q in replay.requests)   # nothing was sent to OpenAlex


def test_a_doi_is_asked_at_crossref_and_openalex_only_when_crossref_does_not_have_it(paths, tmp_path, replay):
    from rvkit import latex_project
    bib = r"""
@article{lecun2015deep,
  title = {Deep learning},
  author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey},
  journal = {Nature},
  year = {2015},
  doi = {10.1038/nature14539}
}
"""
    main = latex_project(tmp_path / "proj", bib=bib, cite=r"\cite{lecun2015deep}")
    rdir = _start(paths, main)
    _, data = _scan(paths, rdir, replay)
    ref = data["references"][0]
    assert ref["status"] == "verified" and [c["source"] for c in ref["checked"]] == ["crossref"]
    assert not any("openalex" in q["url"] for q in replay.requests)


# --------------------------------------------------------------------------- crafted reference sections


def _timed(pages) -> float:
    import time
    start = time.perf_counter()
    refs_from_pdf(pages)
    return time.perf_counter() - start


CRAFTED = {
    "arxiv-words": lambda: "arxiv " * 50000,                          # 300 KB of the identifier's lead word
    "preprint-words": lambda: "arXiv " + "preprint " * 25000,         # optional words with no ID after them
    "spaces-and-commas": lambda: "arXiv " + "preprint  , " * 20000 + "arXiv .",
    "one-word-a-line": lambda: "arxiv\n" * 40000,
    "initials": lambda: "A. B. " * 35000,                             # full stops, all after initials
    "lines-that-end": lambda: ("Ab. " * 30 + "\n") * 1600,            # every line can end a reference
    "mid-line-labels": lambda: "[1] " + "".join(f"Author. Title. [{n}] " for n in range(2, 12000)),
    "hyphen-joins": lambda: "Jane Doe. 2020. " + "x-\n" * 60000,
    "padded-heading": lambda: "References" + " " * 100000 + ":" + " " * 100000 + "x",
}


@pytest.mark.parametrize("name", list(CRAFTED))
def test_a_crafted_reference_section_is_parsed_in_under_two_seconds(name):
    section = CRAFTED[name]()
    assert len(section) >= 150_000
    assert _timed(["References\n" + section]) < 2.0


def test_one_huge_reference_full_of_initials_is_parsed_in_under_two_seconds():
    reference = "J. " * 20000 + "K. Smith. 2020. " + "A. B. C. " * 10000      # about 160 KB, one reference
    assert _timed(["References\n" + reference]) < 2.0
    assert _timed(["References\n" + reference.replace(" ", "\n")]) < 2.0       # and as one word a line
    import time
    start = time.perf_counter()
    title, families, year = integrity._guess(reference)
    assert time.perf_counter() - start < 2.0
    assert len(title) <= 300 and year is None              # the year lies 60 KB in, past what one reference may be


def test_the_integrity_skill_checks_the_budget_first_and_says_how_to_hand_check_a_reference():
    body = (Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills" / "integrity-scan"
            / "SKILL.md").read_text(encoding="utf-8")
    step1 = body[body.index("## Step 1."):body.index("## Step 2.")]
    assert step1.index("brutal-scholar sources budget --json") < step1.index("brutal-scholar review integrity")
    assert "fewer than 20 searches are left" in step1 and "`openalex_units`" in step1
    assert "brutal-scholar sources get <DOI or arXiv ID> --purpose <review tag> --json" in body
    assert "the same first author" in body and "proceedings volume" in body
