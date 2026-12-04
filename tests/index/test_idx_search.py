"""`Index.search` and `Index.similar`: best-row scoring, filters, exact mode, identifiers."""
import pytest
from idxkit import LONG, CountingEmbedder, words

from brutal_scholar.errors import IndexStale, NotFound, UsageError
from brutal_scholar.index import build_where, identifier_ids, parse_filters
from brutal_scholar.model import Ids


@pytest.fixture
def idx(lib, three):
    index = lib.index()
    index.sync()
    return index


def _ids(hits):
    return [h.entry_id for h in hits]


# ------------------------------------------------------------------ vector mode
def test_vector_search_finds_the_paper_and_returns_one_hit_per_entry(idx, three):
    hits = idx.search("satellite collars for zebra herds on the savanna", k=10)
    assert hits[0].entry_id == three.zebra.id and hits[0].mode == "vector"
    assert len(_ids(hits)) == len(set(_ids(hits))) == 3
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
    assert all(-1.0 <= h.score <= 1.0001 for h in hits)
    assert idx.search("superconducting qubits and noise", k=1)[0].entry_id == three.quantum.id


def test_one_strong_chunk_beats_several_weak_rows(lib):
    """A paper's score is its best row, not a sum or an average over its rows."""
    needle = "alpha beta gamma delta epsilon"
    strong = lib.add("An Unrelated Heading", front={
        "abstract": "Nothing here speaks to the question. " + words(260, "sx"),
        "intro": words(1000, "sy") + (needle + " ") * 30 + words(700, "sz")})       # the second chunk is all needle
    weak = lib.add("Alpha Notes", front={
        "abstract": "alpha " + words(300, "wa"),                                     # each row has one needle word
        "intro": "beta " + words(995, "wb") + "gamma " + words(994, "wc") + "delta " + words(994, "wd")})
    index = lib.index()
    index.sync()
    hits = index.search(needle, k=5)
    assert _ids(hits)[:2] == [strong.id, weak.id]
    assert hits[0].tier == 1 and needle in hits[0].text
    assert hits[0].score > 0.8 > 0.3 > hits[1].score
    # The weak paper matches in four rows; had rows been summed it would have gained on the strong one.
    rows = [r for r in lib.rows() if r["entry_id"] == weak.id]
    assert len(rows) == 4 and sum(any(w in r["text"].split() for w in needle.split()) for r in rows) == 4


def test_only_the_query_goes_through_the_query_side_of_the_embedder(lib, three):
    emb = CountingEmbedder()
    index = lib.index(emb)
    index.sync()
    index.search("zebra herds")
    assert emb.query_calls == [["zebra herds"]] and len(emb.doc_calls) == 1


def test_k_is_bounded(lib):
    for i in range(105):
        lib.add(f"Shared Topic Paper {i}", abstract=f"common words here item{i} " + LONG)
    index = lib.index()
    index.sync()
    assert len(index.search("common words here", k=1000)) == 100
    assert len(index.search("common words here", k=0)) == 1
    assert len(index.search("common words here", k=-5)) == 1
    assert len(index.search("common words here")) == 10
    assert len(index.search("common", k=1000, mode="exact")) == 100
    assert len(index.similar(index.search("common words here", k=1)[0].entry_id, k=1000)) == 100


def test_bad_arguments_are_usage_errors(idx):
    with pytest.raises(UsageError):
        idx.search("zebra", mode="hybrid")
    with pytest.raises(UsageError):
        idx.search("   ")
    with pytest.raises(UsageError):
        idx.search("zebra", filters={"colour": "striped"})
    with pytest.raises(UsageError):
        idx.search("zebra", filters={"year": "last year"})
    with pytest.raises(UsageError):
        idx.search("zebra", filters={"kind": "book"})


def test_no_index_is_index_stale(lib, three):
    with pytest.raises(IndexStale):
        lib.index().search("zebra")


# ------------------------------------------------------------------ filters
def test_filter_by_kind(idx, three):
    q = "zebra quantum sourdough"
    assert set(_ids(idx.search(q))) == {three.zebra.id, three.quantum.id, three.bread.id}
    assert _ids(idx.search(q, filters={"kind": "own-paper"})) == [three.quantum.id]
    assert _ids(idx.search(q, filters={"kind": ["draft"]})) == [three.bread.id]
    assert set(_ids(idx.search(q, filters={"kind": ["draft", "reference"]}))) == {three.bread.id, three.zebra.id}
    assert idx.search(q, filters={"kind": "lead"}) == []
    assert _ids(idx.search("zebra quantum sourdough", mode="exact", filters={"kind": "draft"})) == [three.bread.id]


def test_filter_by_year_and_range(idx, three):
    q = "zebra quantum sourdough"
    assert _ids(idx.search(q, filters={"year": "2021"})) == [three.zebra.id]
    assert _ids(idx.search(q, filters={"year": 2019})) == [three.quantum.id]
    assert set(_ids(idx.search(q, filters={"year": "2019-2021"}))) == {three.zebra.id, three.quantum.id}
    assert set(_ids(idx.search(q, filters={"year": "2021-2019"}))) == {three.zebra.id, three.quantum.id}
    assert set(_ids(idx.search(q, filters={"year": "2021-"}))) == {three.zebra.id, three.bread.id}
    assert _ids(idx.search(q, filters={"year": "-2019"})) == [three.quantum.id]
    assert idx.search(q, filters={"year": "1999"}) == []


def test_an_unknown_year_never_matches_a_year_filter(lib, three):
    undated = lib.add("Undated Zebra Notes", abstract="zebra herds " + LONG)
    index = lib.index()
    index.sync()
    assert undated.id in _ids(index.search("zebra herds"))
    assert undated.id not in _ids(index.search("zebra herds", filters={"year": "-2030"}))
    assert undated.id not in _ids(index.search("zebra herds", filters={"year": "1900-"}))


def test_filter_by_venue_substring(idx, three):
    q = "zebra quantum sourdough"
    assert _ids(idx.search(q, filters={"venue": "physical review"})) == [three.quantum.id]
    assert _ids(idx.search(q, filters={"venue": "SAVANNA"})) == [three.zebra.id]
    assert set(_ids(idx.search(q, filters={"venue": "olog"}))) == {three.zebra.id, three.bread.id}
    assert idx.search(q, filters={"venue": "100%"}) == []            # no wildcard meaning
    assert idx.search(q, filters={"venue": "_"}) == []


def test_filter_by_project(idx, three):
    q = "zebra quantum sourdough"
    assert _ids(idx.search(q, filters={"project": "herds"})) == [three.zebra.id]
    assert _ids(idx.search(q, filters={"project": "O'Neil's lab"})) == [three.quantum.id]      # a quote in the name
    assert _ids(idx.search(q, filters={"project": "my_project"})) == [three.quantum.id]        # _ is not a wildcard
    assert _ids(idx.search(q, filters={"project": "myXproject"})) == [three.bread.id]
    assert idx.search(q, filters={"project": "herd"}) == []                                     # whole names only
    assert idx.search(q, filters={"project": "%"}) == []
    assert idx.search(q, filters={"project": "x' OR '1'='1"}) == []                             # stays a string
    assert _ids(idx.search("qubits", mode="exact", filters={"project": "O'Neil's lab"})) == [three.quantum.id]


def test_filters_combine(idx, three):
    q = "zebra quantum sourdough"
    assert _ids(idx.search(q, filters={"kind": ["reference", "draft"], "year": "2020-2022"})) == [three.zebra.id]
    assert idx.search(q, filters={"kind": "draft", "project": "herds"}) == []
    assert _ids(idx.search(q, filters={"kind": None, "project": "", "year": None, "venue": "food"})) == [three.bread.id]


def test_build_where_text():
    assert build_where(None) is None
    assert build_where({}, base="tier <= 1") == "(tier <= 1)"
    where = build_where({"kind": ["draft", "lead"], "year": "2019-2023", "venue": "ACL", "project": "it's"},
                        base="tier <= 1")
    assert where == ("(tier <= 1) AND (kind IN ('draft', 'lead')) AND (year >= 2019) AND (year <= 2023) AND "
                     "(contains(lower(venue), 'acl')) AND (contains(projects_s, '|it''s|'))")
    f = parse_filters({"year": "2021"})
    assert (f.year_lo, f.year_hi) == (2021, 2021)


# ------------------------------------------------------------------ exact mode
def test_exact_matches_words_in_the_text(idx, three):
    hits = idx.search("superconducting", mode="exact")
    assert _ids(hits) == [three.quantum.id] and hits[0].mode == "exact" and hits[0].score > 0
    assert idx.search("nonexistentword", mode="exact") == []
    assert idx.search("???", mode="exact") == []


def test_exact_matches_a_title_word_an_author_family_name_and_a_venue(idx, three):
    assert _ids(idx.search("fermentation", mode="exact")) == [three.bread.id]          # title
    assert _ids(idx.search("Lovelace", mode="exact")) == [three.zebra.id]              # family name
    assert _ids(idx.search("o'brien", mode="exact")) == [three.quantum.id]
    assert _ids(idx.search("microbiology", mode="exact")) == [three.bread.id]          # venue
    assert _ids(idx.search("2019", mode="exact")) == [three.quantum.id]                # year
    hit = idx.search("lovelace", mode="exact")[0]
    assert "Lovelace" not in hit.text and hit.text.startswith("Tracking Zebra Migration")   # the embedded text only


def test_author_and_venue_words_do_not_leak_into_the_vectors(lib, three):
    emb = CountingEmbedder()
    lib.index(emb).sync()
    assert not any("Lovelace" in t or "Savanna Ecology" in t for t in emb.doc_texts)


def test_exact_is_one_hit_per_entry_best_first(idx, three):
    hits = idx.search("zebra herds quantum", mode="exact", k=5)
    assert len(_ids(hits)) == len(set(_ids(hits)))
    assert hits[0].entry_id == three.zebra.id
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


def test_a_row_added_in_a_later_sync_is_found_by_exact_mode(lib, three, idx):
    assert idx.search("okapi", mode="exact") == []
    late = lib.add("A Late Paper", authors=["Zed Quixote"], venue="Forest Letters",
                   front={"abstract": "Okapi live in dense forests. " + LONG, "intro": "giraffids " + words(1500, "ok")})
    report = lib.index().sync()
    assert report.added == 1
    fresh = lib.index()
    assert _ids(fresh.search("okapi", mode="exact")) == [late.id]
    assert _ids(fresh.search("quixote", mode="exact")) == [late.id]
    assert _ids(fresh.search("giraffids", mode="exact")) == [late.id]
    assert fresh.search("giraffids", mode="exact")[0].tier == 1


# ------------------------------------------------------------------ identifiers
@pytest.mark.parametrize("query, expected", [
    ("10.1109/TVCG.2011.107", Ids(doi="10.1109/TVCG.2011.107")),
    ("https://doi.org/10.1109/tvcg.2011.107", Ids(doi="10.1109/tvcg.2011.107")),
    ("doi:10.18653/v1/2024.acl-long.12", Ids(doi="10.18653/v1/2024.acl-long.12")),
    ("1706.03762", Ids(arxiv="1706.03762")),
    ("arXiv:1706.03762v5", Ids(arxiv="1706.03762")),
    ("https://arxiv.org/abs/2602.04770v2", Ids(arxiv="2602.04770")),
    ("https://arxiv.org/pdf/2602.04770.pdf", Ids(arxiv="2602.04770")),
    ("hep-th/9901001", Ids(arxiv="hep-th/9901001")),
    ("2025.findings-emnlp.1196", Ids(acl="2025.findings-emnlp.1196")),
    ("https://aclanthology.org/2024.acl-long.12/", Ids(acl="2024.acl-long.12")),
    ("P19-1234", Ids(acl="p19-1234")),
    ("W2963403868", Ids(openalex="W2963403868")),
    ("attention is all you need", None),
    ("transformers 2017", None),
    ("1706", None),
    ("e-3fa9c1d2b7", None),
])
def test_what_counts_as_an_identifier(query, expected):
    assert identifier_ids(query) == expected


@pytest.fixture
def with_ids(lib, three):
    by_doi = lib.add("Morse Set Refinement", abstract="planar flow fields. " + LONG, year=2011, kind="reference",
                     ids=Ids(doi="10.1109/tvcg.2011.107"))
    by_arxiv = lib.add("Attention Is All You Need", abstract="transformers. " + LONG, year=2017,
                       ids=Ids(arxiv="1706.03762"))
    by_acl = lib.add("An Anthology Paper", abstract="parsing. " + LONG, year=2024, kind="own-paper",
                     ids=Ids(acl="2024.acl-long.12"))
    index = lib.index()
    index.sync()
    return dict(index=index, doi=by_doi, arxiv=by_arxiv, acl=by_acl)


@pytest.mark.parametrize("query, which", [
    ("10.1109/TVCG.2011.107", "doi"),
    ("https://doi.org/10.1109/tvcg.2011.107", "doi"),
    ("1706.03762", "arxiv"),
    ("arXiv:1706.03762v7", "arxiv"),
    ("https://arxiv.org/abs/1706.03762", "arxiv"),
    ("2024.acl-long.12", "acl"),
    ("https://aclanthology.org/2024.acl-long.12/", "acl"),
    ("10.18653/v1/2024.acl-long.12", "acl"),
    ("10.48550/arXiv.1706.03762", "arxiv"),
])
def test_an_identifier_query_returns_that_entry(with_ids, query, which):
    hits = with_ids["index"].search(query, mode="exact")
    assert len(hits) == 1
    hit, entry = hits[0], with_ids[which]
    assert (hit.entry_id, hit.score, hit.mode, hit.tier) == (entry.id, 1.0, "exact", 0)
    assert hit.text.startswith(entry.title + ". ")


def test_an_entry_id_or_slug_returns_that_entry(with_ids, three):
    index = with_ids["index"]
    for ref in (three.bread.id, three.bread.slug):
        hits = index.search(ref, mode="exact")
        assert [(h.entry_id, h.score) for h in hits] == [(three.bread.id, 1.0)]


def test_an_identifier_follows_a_merge(lib, with_ids, three):
    old = lib.store.get(with_ids["arxiv"].id)
    old.merged_into = three.zebra.id
    lib.store.update(old)
    lib.index().sync()
    hits = lib.index().search(old.id, mode="exact")
    assert [(h.entry_id, h.score) for h in hits] == [(three.zebra.id, 1.0)]


def test_an_unknown_identifier_falls_back_to_words(with_ids, three):
    index = with_ids["index"]
    assert index.search("10.9999/zzz.qqq", mode="exact") == []
    assert index.search("2301.00001", mode="exact") == []
    assert index.search("e-0000000000", mode="exact") == []
    hits = index.search("10.9999/sourdough", mode="exact")            # not an entry's DOI, so its words are searched
    assert hits[0].entry_id == three.bread.id and hits[0].score != 1.0


def test_an_identifier_respects_the_filters(with_ids):
    index = with_ids["index"]
    assert len(index.search("1706.03762", mode="exact", filters={"year": "2017"})) == 1
    assert index.search("1706.03762", mode="exact", filters={"year": "2020-2024"}) == []
    assert index.search("2024.acl-long.12", mode="exact", filters={"kind": "reference"}) == []
    assert len(index.search("2024.acl-long.12", mode="exact", filters={"kind": "own-paper"})) == 1


def test_identifiers_are_not_special_in_vector_mode(with_ids):
    hits = with_ids["index"].search("1706.03762")
    assert all(h.mode == "vector" and h.score < 1.0 for h in hits)


# ------------------------------------------------------------------ more like this
def test_similar_excludes_the_source_entry(lib, three):
    twin = lib.add("Zebra Herd Routes Revisited", year=2022, kind="reference", front={
        "abstract": "Zebra herds cross the savanna every season and satellite collars log their routes. " + LONG,
        "intro": "zebra herds grazing rainfall fences crossing " + words(1200, "zb")})
    index = lib.index()
    index.sync()
    hits = index.similar(three.zebra.id, k=10)
    assert three.zebra.id not in _ids(hits)
    assert hits[0].entry_id == twin.id and hits[0].mode == "like"
    assert set(_ids(hits)) == {twin.id, three.quantum.id, three.bread.id}
    assert _ids(index.similar(three.zebra.slug, k=1)) == [twin.id]                    # a slug works too
    assert _ids(index.similar(three.zebra.id, filters={"kind": "draft"})) == [three.bread.id]
    assert twin.id not in _ids(index.similar(twin.id))


def test_similar_needs_a_known_entry_with_indexed_text(lib, three):
    blank = lib.add("")
    index = lib.index()
    index.sync()
    with pytest.raises(NotFound):
        index.similar("e-doesnotexist")
    with pytest.raises(NotFound) as err:
        index.similar(blank.id)
    assert "no text in the index" in err.value.message
