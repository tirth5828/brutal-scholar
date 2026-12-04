"""`index_rows` golden tests: the frozen retrieval recipe, text for text."""
import copy
import json

from idxkit import LONG, words

from brutal_scholar.contracts import RECIPE
from brutal_scholar.index import entry_fingerprint, fts_text, index_rows, intro_chunks
from brutal_scholar.model import Author, Entry


def _entry(**kw):
    kw.setdefault("id", "e-0000000001")
    kw.setdefault("title", "A Study of Things")
    return Entry(**kw)


def _md(abstract="", intro=""):
    return json.dumps({"abstract": abstract, "intro": intro})


def test_recipe_name_is_the_measured_one():
    assert RECIPE == "ta+intro3x1000/v1"


def test_document_text_is_title_dot_space_abstract(json_front):
    assert len(LONG) >= 200
    rows = index_rows(_entry(), _md(abstract=LONG))
    assert len(rows) == 1
    r = rows[0]
    assert r.text == "A Study of Things. " + LONG
    assert (r.row_id, r.entry_id, r.tier, r.ord) == ("e-0000000001:0:0", "e-0000000001", 0, 0)


def test_an_abstract_of_exactly_200_chars_stands_alone(json_front):
    abstract = words(200)
    rows = index_rows(_entry(), _md(abstract=abstract, intro=words(150, "i")))
    assert rows[0].text == "A Study of Things. " + abstract


def test_an_abstract_under_200_chars_gets_the_first_1500_of_the_intro(json_front):
    abstract, intro = words(199, "a"), words(3000, "i")
    rows = index_rows(_entry(), _md(abstract=abstract, intro=intro))
    assert rows[0].text == "A Study of Things. " + (abstract + " " + intro[:1500]).strip()
    assert rows[0].text.startswith("A Study of Things. a0 a1 ") and " i0 i1 " in rows[0].text
    assert len("A Study of Things. ") + 199 + 1 + 1490 < len(rows[0].text) <= len("A Study of Things. ") + 199 + 1 + 1500


def test_no_abstract_at_all_falls_back_to_the_intro(json_front):
    intro = words(3000, "i")
    rows = index_rows(_entry(), _md(intro=intro))
    assert rows[0].text == "A Study of Things. " + intro[:1500].strip()


def test_intro_is_cut_in_1000_char_slices(json_front):
    intro = words(2350, "i")
    rows = index_rows(_entry(), _md(abstract=LONG, intro=intro))
    chunks = [r for r in rows if r.tier == 1]
    assert [r.text for r in chunks] == [intro[0:1000], intro[1000:2000], intro[2000:2350]]
    assert [r.row_id for r in chunks] == ["e-0000000001:1:0", "e-0000000001:1:1", "e-0000000001:1:2"]
    assert [r.ord for r in chunks] == [0, 1, 2]


def test_at_most_three_chunks(json_front):
    intro = words(5000, "i")
    chunks = [r.text for r in index_rows(_entry(), _md(abstract=LONG, intro=intro)) if r.tier == 1]
    assert chunks == [intro[0:1000], intro[1000:2000], intro[2000:3000]]


def test_a_slice_must_be_longer_than_200_chars():
    assert [len(c) for c in intro_chunks(words(2200))] == [1000, 1000]          # a 200-char tail is dropped
    assert [len(c) for c in intro_chunks(words(2201))] == [1000, 1000, 201]     # 201 is kept
    assert intro_chunks(words(200)) == []
    assert [len(c) for c in intro_chunks(words(201))] == [201]
    assert intro_chunks("") == []


def test_rows_carry_the_entry_metadata(json_front):
    e = _entry(kind="own-paper", year=2021, venue="NeurIPS", projects=["alpha", "O'Neil's lab"])
    rows = index_rows(e, _md(abstract=LONG, intro=words(1300, "i")))
    assert len(rows) == 3
    for r in rows:
        assert (r.kind, r.year, r.venue, r.projects_s) == ("own-paper", 2021, "NeurIPS", "|alpha|O'Neil's lab|")
    bare = index_rows(_entry(), _md(abstract=LONG))[0]
    assert (bare.kind, bare.year, bare.venue, bare.projects_s) == ("reference", 0, "", "")


def test_an_empty_entry_has_no_rows(json_front):
    assert index_rows(Entry(id="e-1"), None) == []
    assert index_rows(Entry(id="e-1", title="", abstract=""), _md()) == []
    assert index_rows(Entry(id="e-1", title="   ", abstract="  "), None) == []


def test_a_merged_entry_has_no_rows(json_front):
    assert index_rows(_entry(abstract=LONG, merged_into="e-0000000002"), _md(abstract=LONG, intro=words(900))) == []


def test_a_lead_with_only_a_stored_abstract(json_front):
    lead = _entry(kind="lead", abstract=LONG)
    rows = index_rows(lead, None)
    assert [r.text for r in rows] == ["A Study of Things. " + LONG]
    assert rows[0].kind == "lead" and rows[0].tier == 0


def test_a_lead_with_a_short_stored_abstract_and_no_text(json_front):
    rows = index_rows(_entry(kind="lead", abstract="Short one."), None)
    assert [r.text for r in rows] == ["A Study of Things. Short one."]


def test_a_title_alone_still_makes_one_row(json_front):
    # Recorded behaviour: a lead known only by its title stays findable by that title.
    rows = index_rows(_entry(title="MojoBench"), None)
    assert [r.text for r in rows] == ["MojoBench. "]


def test_no_title_means_the_abstract_alone(json_front):
    rows = index_rows(_entry(title="", abstract=LONG), None)
    assert rows[0].text == LONG


def test_local_text_wins_over_the_stored_abstract(json_front):
    local = "Local words. " + LONG
    rows = index_rows(_entry(abstract="From a web source. " + LONG), _md(abstract=local))
    assert rows[0].text == "A Study of Things. " + local
    # ... and the stored abstract fills in when the local text has none.
    stored = "From a web source. " + LONG
    rows = index_rows(_entry(abstract=stored), _md(intro=words(1200, "i")))
    assert rows[0].text == "A Study of Things. " + stored
    assert len(rows) == 2


def test_index_rows_is_pure(json_front):
    e = _entry(abstract=LONG, projects=["p"], authors=[Author(name="Ada Lovelace")])
    before = copy.deepcopy(e)
    md = _md(abstract=LONG, intro=words(2500, "i"))
    assert index_rows(e, md) == index_rows(e, md)
    assert e == before


def test_through_the_real_front_extractor():
    """No patching: page-marked pypdf-style text in, the recipe's texts out."""
    from brutal_scholar.text import front, pages_to_markdown
    abstract = "We study things in depth. " * 12
    intro = "Things matter because they are everywhere. " * 60
    page1 = f"A Study of Things\nAda Example\nAbstract\n{abstract}\n1 Introduction\n{intro}\n"
    md = pages_to_markdown([page1, "2 Method\nWe do the work.\n", "3 Results\nIt worked.\n"])
    fr = front(md)
    assert fr.abstract == abstract.strip() and len(fr.abstract) >= 200
    assert len(fr.intro) == 2500 and fr.intro.startswith("Things matter because")      # capped at INTRO_MAX
    rows = index_rows(_entry(), md)
    assert [r.text for r in rows] == ["A Study of Things. " + fr.abstract,
                                      fr.intro[0:1000], fr.intro[1000:2000], fr.intro[2000:2500]]
    assert [(r.tier, r.ord) for r in rows] == [(0, 0), (1, 0), (1, 1), (1, 2)]


def test_fts_text_adds_authors_venue_and_year_to_the_front_row_only(json_front):
    e = _entry(authors=[Author(name="Ada Lovelace"), Author(name="Niels O'Brien")], venue="NeurIPS", year=2021)
    rows = index_rows(e, _md(abstract=LONG, intro=words(1200, "i")))
    front_fts = fts_text(e, rows[0])
    assert front_fts == rows[0].text + "\nAda Lovelace\nNiels O'Brien\nNeurIPS\n2021"
    assert rows[0].text == "A Study of Things. " + LONG                 # the embedded text is untouched
    assert fts_text(e, rows[1]) == rows[1].text
    assert fts_text(_entry(), rows[0]) == rows[0].text


def test_the_fingerprint_changes_with_any_part_of_an_entry(json_front):
    def fp(entry, md, embedder="fake:384"):
        rows = index_rows(entry, md)
        return entry_fingerprint(rows, [fts_text(entry, r) for r in rows], embedder)
    md = _md(abstract=LONG, intro=words(1200, "i"))
    base = fp(_entry(), md)
    assert base == fp(_entry(), md)
    key, texts, meta = base.split(":")
    # a new title changes the text part; a new project, author or venue only the metadata part
    k1, t1, _m1 = fp(_entry(title="Another Title"), md).split(":")
    assert k1 == key and t1 != texts
    for changed in (_entry(projects=["p"]), _entry(authors=[Author(name="Ada Lovelace")]), _entry(venue="ACL"),
                    _entry(year=2020), _entry(kind="draft")):
        k2, t2, m2 = fp(changed, md).split(":")
        assert (k2, t2) == (key, texts) and m2 != meta
    # another embedder changes the key and nothing else
    k3, t3, m3 = fp(_entry(), md, embedder="other:384").split(":")
    assert k3 != key and (t3, m3) == (texts, meta)
