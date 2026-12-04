"""IdentityIndex.find: exact identifiers in a fixed order, then a cautious match on title and first author."""
import pytest

from brutal_scholar.identity import IdentityIndex
from brutal_scholar.model import FileRef, Ids

TITLE = "Tracking Zebra Migration with Low-Cost Collars"


def test_lookup_order(make, store):
    by_sha1 = make("An Entry Known By Its File Hash", files=[FileRef(path="C:/a/hash.pdf", sha1="1" * 40)])
    by_path = make("An Entry Known By Its File Path", files=[FileRef(path="C:/a/Path.pdf", sha1="2" * 40)])
    by_doi = make("An Entry Known By Its DOI", ids=Ids(doi="10.1000/doi"))
    by_arxiv = make("An Entry Known By Its arXiv Identifier", ids=Ids(arxiv="2401.00001"))
    by_acl = make("An Entry Known By Its Anthology Identifier", ids=Ids(acl="2024.acl-long.12"))
    by_openalex = make("An Entry Known By Its OpenAlex Identifier", ids=Ids(openalex="W42"))
    by_title = make("An Entry Known Only By Its Rather Long Title")
    index = IdentityIndex(store)

    # One query that could match all seven: each step answers only when every earlier one has nothing.
    query = dict(sha1="1" * 40, path="c:\\A\\path.pdf", title="An entry known only by its rather long title",
                 first_author="Ada Example")
    ids = Ids(doi="https://doi.org/10.1000/DOI", arxiv="arXiv:2401.00001v3", acl="2024.ACL-long.12",
              openalex="https://openalex.org/W42")
    steps = [("sha1", by_sha1, lambda: query.pop("sha1")), ("path", by_path, lambda: query.pop("path")),
             ("doi", by_doi, lambda: setattr(ids, "doi", None)), ("arxiv", by_arxiv, lambda: setattr(ids, "arxiv", None)),
             ("acl", by_acl, lambda: setattr(ids, "acl", None)),
             ("openalex", by_openalex, lambda: setattr(ids, "openalex", None)), ("fuzzy", by_title, lambda: None)]
    for by, entry, drop_this_clue in steps:
        match = index.find(ids, **query)
        assert (match.by, match.entry_id) == (by, entry.id)
        drop_this_clue()


def test_an_alternative_doi_finds_the_entry(make, store):
    entry = make(ids=Ids(doi="10.1000/journal", alt_dois=["10.1000/preprint"]))
    match = IdentityIndex(store).find(Ids(doi="DOI:10.1000/PREPRINT"))
    assert (match.entry_id, match.by, match.score) == (entry.id, "doi", 1.0)


def test_an_arxiv_doi_finds_the_entry_by_its_arxiv_id(make, store):
    entry = make(ids=Ids(arxiv="1706.03762"))
    match = IdentityIndex(store).find(Ids(doi="10.48550/arXiv.1706.03762"))
    assert (match.entry_id, match.by) == (entry.id, "arxiv")


def test_nothing_known_finds_nothing(make, store):
    make()
    index = IdentityIndex(store)
    assert index.find(Ids(doi="10.1000/other"), sha1="9" * 40, path="C:/elsewhere.pdf") is None
    assert index.find() is None


@pytest.mark.parametrize("title, first_author", [
    ("Tracking zebra migration with low cost collars.", "Ada Example"),
    ("Tracking Zebra Migrations with Low-Cost Collars", "A. Example"),
    ("Tracking Zebra Migration With Low–Cost Collars", "Example, Ada"),
    ("Tracking Zebra Migration with Low-Cost Collars", "EXAMPLE A"),
    ("Tracking Zebra Migration with Low-Cost Collars", None),           # no author on this side: the title decides
])
def test_fuzzy_matches_a_near_identical_title_with_the_same_first_author(make, store, title, first_author):
    entry = make(TITLE, author="Ada Example")
    match = IdentityIndex(store).find(title=title, first_author=first_author)
    assert match is not None and (match.entry_id, match.by) == (entry.id, "fuzzy")
    assert 0.92 <= match.score <= 1.0


def test_fuzzy_needs_the_same_first_author_when_both_are_known(make, store):
    make(TITLE, author="Ada Example")
    assert IdentityIndex(store).find(title=TITLE, first_author="Bo Sample") is None


@pytest.mark.parametrize("stored, asked", [
    ("A Survey of Deep Learning Methods for Graphs, Part I", "A Survey of Deep Learning Methods for Graphs, Part II"),
    ("A Benchmark Suite for Graph Learning Systems v2", "A Benchmark Suite for Graph Learning Systems v3"),
    ("Proceedings of the 2023 Workshop on Zebra Tracking", "Proceedings of the 2024 Workshop on Zebra Tracking"),
    ("Lecture Notes on Convex Optimization: Chapter 3", "Lecture Notes on Convex Optimization: Chapter 13"),
    ("Findings of the Shared Task on Translation, Volume One", "Findings of the Shared Task on Translation, Volume Two"),
])
def test_fuzzy_refuses_titles_that_differ_in_a_number(make, store, stored, asked):
    entry = make(stored, author="Ada Example")
    index = IdentityIndex(store)
    assert index.find(title=asked, first_author="Ada Example") is None
    assert index.find(title=stored.upper(), first_author="Ada Example").entry_id == entry.id   # the guard is the number


@pytest.mark.parametrize("stored, asked", [
    ("Effects of a High-Fat Diet on Gut Microbiota Composition and Insulin Resistance in Mice",
     "Effects of a High-Fat Diet on Gut Microbiota Composition and Insulin Resistance in Rats"),
    ("Supervised Learning of Universal Sentence Representations from Natural Language Data",
     "Unsupervised Learning of Universal Sentence Representations from Natural Language Data"),
    ("Attention Is All You Need for Long Document Summarization",
     "Attention Is Not All You Need for Long Document Summarization"),
    ("Tracking Zebra Migration with Low-Cost Collars and Satellite Uplinks in the Serengeti",
     "Erratum: Tracking Zebra Migration with Low-Cost Collars and Satellite Uplinks in the Serengeti"),
    ("Tracking Zebra Migration with Low-Cost Collars and Satellite Uplinks in the Serengeti",
     "Tracking Zebra Migration with Low-Cost Collars and Satellite Uplinks in the Serengeti: Supplementary Material"),
])
def test_fuzzy_refuses_titles_that_differ_in_a_word(make, store, stored, asked):
    make(stored, author="Ada Example")
    index = IdentityIndex(store)
    assert index.find(title=asked, first_author="Ada Example") is None
    assert index.find(title=asked) is None


@pytest.mark.parametrize("stored, asked", [
    ("Modelling the Behaviour of Coloured Noise in Neural Networks", "Modeling the Behavior of Colored Noise in Neural Network"),
    ("Tracking Zebra Migration with Low-Cost Collars", "Tracking Zebra Migra- tion with Low-Cost Collars"),     # a line break
    ("Tracking Zebra Migration with Low-Cost Collars", "Tracking Zebra Migration with Lowcost Collars"),
    ("Tracking Zebra Migration with Low-Cost Collars", "The Tracking of Zebra Migration with Low-Cost Collars"),
    ("Tracking Zebra Migration with Low-Cost Collars", "Tracking Zebra Migraton with Low-Cost Collars"),        # a typo
])
def test_fuzzy_accepts_titles_that_differ_only_in_spelling(make, store, stored, asked):
    entry = make(stored, author="Ada Example")
    match = IdentityIndex(store).find(title=asked, first_author="Ada Example")
    assert match is not None and (match.entry_id, match.by) == (entry.id, "fuzzy")


@pytest.mark.parametrize("title", ["Deep Learning", "Generative Adversarial Networks", "On the Nature of the Mind"])
def test_fuzzy_refuses_a_short_title(make, store, title):
    make(title, author="Ada Example")
    assert IdentityIndex(store).find(title=title, first_author="Ada Example") is None


def test_fuzzy_refuses_two_different_arxiv_records(make, store):
    make(TITLE, ids=Ids(arxiv="2401.00001"))
    index = IdentityIndex(store)
    assert index.find(Ids(arxiv="2402.99999"), title=TITLE, first_author="Ada Example") is None
    assert index.find(Ids(doi="10.1000/published"), title=TITLE, first_author="Ada Example").by == "fuzzy"


def test_fuzzy_does_not_match_a_different_paper(make, store):
    make(TITLE)
    assert IdentityIndex(store).find(title="Error Mitigation for Shallow Quantum Circuits", first_author="Ada Example") is None


def test_add_and_remove(make, store):
    index = IdentityIndex(store)
    entry = make(TITLE, ids=Ids(doi="10.1000/first"), files=[FileRef(path="C:/a/z.pdf", sha1="1" * 40)])
    assert index.find(Ids(doi="10.1000/first")) is None                 # made after the index was built
    index.add(entry)
    assert index.find(Ids(doi="10.1000/first")).entry_id == entry.id

    entry.ids.doi = "10.1000/corrected"                                  # the entry changed: the old key must go
    index.add(store.update(entry))
    assert index.find(Ids(doi="10.1000/first")) is None
    assert index.find(Ids(doi="10.1000/corrected")).entry_id == entry.id

    index.remove(entry.id)
    assert index.find(Ids(doi="10.1000/corrected"), sha1="1" * 40, path="C:/a/z.pdf", title=TITLE) is None


def test_the_first_entry_to_hold_an_identifier_keeps_it(make, store):
    first = make("The Entry That Came First In The Library", ids=Ids(doi="10.1000/shared"))
    make("The Entry That Came Later To The Library", ids=Ids(doi="10.1000/shared"))
    assert IdentityIndex(store).find(Ids(doi="10.1000/shared")).entry_id == first.id


def test_after_a_merge_every_old_clue_leads_to_the_survivor(make, store):
    keep = make(TITLE, ids=Ids(arxiv="2401.00001"), files=[FileRef(path="C:/a/keep.pdf", sha1="1" * 40)])
    drop = make("Zebra Collars: A Completely Different Looking Title", ids=Ids(arxiv="2402.99999", openalex="W7"),
                files=[FileRef(path="C:/a/drop.pdf", sha1="2" * 40)])
    store.merge(keep.id, drop.id)
    index = IdentityIndex(store)
    assert index.find(sha1="2" * 40).entry_id == keep.id
    assert index.find(Ids(openalex="W7")).entry_id == keep.id
    assert index.find(Ids(arxiv="2402.99999")).entry_id == keep.id      # lost its slot to the kept arXiv id
    assert index.find(title="Zebra Collars: A Completely Different Looking Title") is None    # a tombstone has no title to match
