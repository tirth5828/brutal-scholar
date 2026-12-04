"""Local BibTeX: a real parser, read as a stream, once per process. The files are generated here."""
import gzip
import io

import pytest

from brutal_scholar import localbib
from brutal_scholar.localbib import LocalBib, clean_tex, iter_entries, parse_fields, split_authors
from brutal_scholar.model import Ids

BIB = r"""% A comment line with an address: someone@example.org
@comment{ignored, title = "not an entry", doi = "10.1/ignored"}
@preamble{ "\newcommand{\noop}[1]{}" }
@string{acl = "Annual Meeting of the Association for Computational Linguistics"}
@STRING{ yr = "2024" }

@inproceedings{doe-etal-2024-zebra,
    title = "Tracking {Z}ebra Migration:
             a {\"U}ber-long study of {S}{\o}ren's herds",
    author = "Doe, Jane  and
      M{\"u}ller, J{\'o}zef and {Barnes and Noble Research} and others",
    booktitle = "Proceedings of the 62nd " # acl # " (Volume 1)",
    year = yr,
    month = aug,
    abstract = "We track zebras. A line that starts oddly:
@inproceedings{not-an-entry, with {balanced} braces} and it stays in the abstract",
    url = "https://aclanthology.org/2024.acl-long.12/",
    doi = "10.18653/v1/2024.acl-long.12",
}

@article{lecun2015deep,
  title={Deep learning},
  author={LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey},
  journal={Nature},
  volume={521}, number={7553}, pages={436--444},
  year={2015},
  doi={10.1038/NATURE14539}
}

@article{broken,
  title = {This entry never closes its brace,
  year = 2001

@article{vaswani2017attention,
  title = {Attention Is All You Need},
  author = {Vaswani, Ashish and Shazeer, Noam},
  journal = {arXiv preprint arXiv:1706.03762},
  year = {2017}
}

@misc(old-style-parens,
  title = "The Large {N} Limit (of Superconformal Field Theories)",
  author = "Juan M. Maldacena",
  eprint = "hep-th/9711200v3", archivePrefix = "arXiv",
  year = 1997
)

@book{no-id, title = {A Book Nobody Can Look Up}, author = {Anon}, year = 1999}
"""


@pytest.fixture
def bib(tmp_path):
    p = tmp_path / "refs.bib"
    p.write_text(BIB, encoding="utf-8", newline="\n")
    return p


@pytest.fixture
def bib_gz(tmp_path):
    p = tmp_path / "refs.bib.gz"
    with gzip.open(p, "wt", encoding="utf-8", newline="\r\n") as fh:      # Windows line endings inside the gz
        fh.write(BIB)
    return p


def _check_all(lb: LocalBib):
    zebra = lb.lookup(Ids(acl="2024.acl-long.12"))
    assert zebra.state == "local"
    assert zebra.title == "Tracking Zebra Migration: a Über-long study of Søren's herds"
    assert [a.name for a in zebra.authors] == ["Jane Doe", "Józef Müller", "Barnes and Noble Research"]
    assert zebra.venue == ("Proceedings of the 62nd Annual Meeting of the Association for Computational "
                           "Linguistics (Volume 1)")
    assert zebra.year == 2024
    assert zebra.ids == Ids(doi="10.18653/v1/2024.acl-long.12", acl="2024.acl-long.12")
    assert zebra.abstract.startswith("We track zebras.") and "stays in the abstract" in zebra.abstract
    assert zebra.sources == {k: "local-bib" for k in ("title", "authors", "venue", "year", "abstract")}
    assert lb.lookup(Ids(doi="10.18653/V1/2024.ACL-long.12")).title == zebra.title          # by its ACL DOI too

    nature = lb.lookup(Ids(doi="https://doi.org/10.1038/nature14539"))
    assert (nature.title, nature.venue, nature.year) == ("Deep learning", "Nature", 2015)
    assert [a.name for a in nature.authors] == ["Yann LeCun", "Yoshua Bengio", "Geoffrey Hinton"]
    assert nature.ids.doi == "10.1038/nature14539" and nature.abstract is None

    attention = lb.lookup(Ids(arxiv="1706.03762"))                 # the entry after the broken one survives
    assert attention.title == "Attention Is All You Need" and attention.venue == "arXiv"
    assert attention.ids.arxiv == "1706.03762"

    old = lb.lookup(Ids(arxiv="hep-th/9711200"))
    assert old.title == "The Large N Limit (of Superconformal Field Theories)" and old.year == 1997
    assert [a.name for a in old.authors] == ["Juan M. Maldacena"]

    assert lb.lookup(Ids(doi="10.1/ignored")) is None              # inside @comment
    assert lb.lookup(Ids(doi="10.9999/absent")) is None
    assert lb.lookup(Ids()) is None
    assert len(lb) == 4                                            # the book has no ID to be found by


def test_lookup_in_a_plain_bib(bib):
    _check_all(LocalBib([str(bib)]))


def test_lookup_in_a_gzipped_bib(bib_gz):
    _check_all(LocalBib([str(bib_gz)]))


def test_tiny_chunks_give_the_same_answers(bib, monkeypatch):
    """Every entry straddles a chunk edge when a chunk is 37 characters."""
    monkeypatch.setattr(localbib, "_CHUNK", 37)
    localbib._PARSED.clear()
    _check_all(LocalBib([str(bib)]))


def test_a_file_is_parsed_lazily_and_only_once_per_process(bib, monkeypatch):
    localbib._PARSED.clear()
    parses = []
    real = localbib.build_index
    monkeypatch.setattr(localbib, "build_index", lambda p: (parses.append(p), real(p))[1])
    first = LocalBib([str(bib)])
    assert parses == []                                            # making it reads nothing
    assert first.lookup(Ids()) is None and parses == []            # nothing to look up: still nothing read
    assert first.lookup(Ids(arxiv="1706.03762")) is not None and len(parses) == 1
    first.lookup(Ids(doi="10.1038/nature14539"))
    second = LocalBib([str(bib)])                                  # ingest and resolve each make their own
    assert second.lookup(Ids(arxiv="1706.03762")) is not None
    assert len(parses) == 1

    bib.write_text(BIB.replace("Deep learning", "Deeper learning"), encoding="utf-8", newline="\n")
    assert LocalBib([str(bib)]).lookup(Ids(doi="10.1038/nature14539")).title == "Deeper learning"
    assert len(parses) == 2                                        # the file changed: read again


def test_missing_and_damaged_files_are_ignored(tmp_path, bib):
    broken = tmp_path / "broken.bib.gz"
    broken.write_bytes(b"\x1f\x8b\x08\x00 this is not gzip data")
    lb = LocalBib([str(tmp_path / "absent.bib"), str(broken), str(tmp_path), str(bib)])
    assert lb.lookup(Ids(arxiv="1706.03762")).title == "Attention Is All You Need"
    assert LocalBib([]).lookup(Ids(arxiv="1706.03762")) is None


def test_the_first_file_that_has_the_work_wins(tmp_path, bib):
    mine = tmp_path / "mine.bib"
    mine.write_text('@article{x, title = "My Own Wording", doi = "10.1038/nature14539", year = 2015}\n',
                    encoding="utf-8")
    assert LocalBib([str(mine), str(bib)]).lookup(Ids(doi="10.1038/nature14539")).title == "My Own Wording"


def test_a_large_file_keeps_compact_records_and_no_abstracts(tmp_path, monkeypatch):
    """20,000 entries in a .bib.gz: streamed, found, and held as one small bytes record each."""
    monkeypatch.setattr(localbib, "_ABSTRACTS_UP_TO_GZ", 1000)
    p = tmp_path / "anthology.bib.gz"
    venue = "Proceedings of the 2024 Conference on Empirical Methods in Natural Language Processing"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        for i in range(20000):
            fh.write(f'@inproceedings{{k{i},\n    title = "Paper Number {i} on {{T}}hings",\n'
                     f'    author = "Author, A{i} and Writer, B{i}",\n    booktitle = "{venue}",\n'
                     f'    year = "2024",\n    abstract = "{"Long abstract text. " * 20}",\n'
                     f'    url = "https://aclanthology.org/2024.emnlp-main.{i}",\n'
                     f'    doi = "10.18653/v1/2024.emnlp-main.{i}",\n}}\n')
    lb = LocalBib([str(p)])
    found = lb.lookup(Ids(acl="2024.emnlp-main.19999"))
    assert found.title == "Paper Number 19999 on Things" and found.venue == venue and found.abstract is None
    assert [a.name for a in found.authors] == ["A19999 Author", "B19999 Writer"]
    assert lb.lookup(Ids(doi="10.18653/v1/2024.emnlp-main.7")).title == "Paper Number 7 on Things"
    index = lb._load()[0]
    assert len(index.records) == 20000 and len(index.venues) == 1          # the venue string is stored once
    assert index.doi == {}                                                 # ACL DOIs are found through the ACL ID
    assert sum(len(r) for r in index.records) / 20000 < 150                # bytes per entry


def test_parse_fields_handles_quotes_braces_macros_and_concatenation():
    body = ('key, title = "A {B}racketed {\\"u}mlaut and a {"}quote{"} title", note = {nested {braces {deep}} here}, '
            'pages = 12, month = jan # "~1", publisher = unknownmacro, empty = "",')
    f = parse_fields(body, {"jan": "January"}, keep=None)
    assert f["title"] == 'A {B}racketed {\\"u}mlaut and a {"}quote{"} title'   # a quote inside braces is text
    assert f["note"] == "nested {braces {deep}} here"
    assert (f["pages"], f["month"], f["publisher"], f["empty"]) == ("12", "January~1", "unknownmacro", "")
    assert parse_fields("no fields at all", {}) == {}
    assert parse_fields("k, title = {never closed", {}, keep=None) == {"title": "never closed"}


def test_iter_entries_types_and_resynchronising():
    text = '@Article{a, title={One}}  junk @ junk  @book{b, title="Two"} @misc{c, title={unclosed  @misc{d, title={Four}}'
    got = list(iter_entries(io.StringIO(text)))
    assert [k for k, _ in got] == ["article", "book", "misc"]
    assert parse_fields(got[2][1], {}, keep=None) == {"title": "Four"}


def test_clean_tex_and_split_authors():
    assert clean_tex(r"Na{\"\i}ve {B}ayes \& Friends: 50\% of $\alpha$-stable sets, 2019--2021, in \emph{italics}") == \
        "Naïve Bayes & Friends: 50% of alpha-stable sets, 2019-2021, in italics"
    assert clean_tex(r"\v{S}af{\'a}\v{r}, G{\"o}del, \c{C}a\u{g}lar, \L{}ukasiewicz, Stra{\ss}e, \AA ngstr\o m") == \
        "Šafář, Gödel, Çağlar, Łukasiewicz, Straße, Ångstrøm"
    assert clean_tex(None) == "" and clean_tex("  plain   text ") == "plain text"
    assert split_authors("King, Jr., Martin Luther and {van der Maaten}, Laurens and others") == \
        ["Martin Luther King Jr.", "Laurens van der Maaten"]
    assert split_authors("") == []
