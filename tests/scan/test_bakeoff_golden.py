"""The hard constraint: the scanner takes exactly the files the bake-off took, with the same IDs and titles.

A folder of PDFs built to sit on every edge of the rule is scanned twice: by the
copy of the bake-off's code (bakeoff_reference.py) and by iter_candidates +
probe_pdf. The two must agree file by file.
"""
import pytest

from brutal_scholar.scan import iter_candidates, probe_pdf

from . import bakeoff_reference as ref
from .pdfs import FILLER, INTRO, make, paper_pages, write_pdf

PERSONAL_LINE = [("Curriculum vitae. Work experience follows on the next page.", 10, "")]

# name -> (keyword arguments for pdfs.make, is it a paper under the bake-off's rule?)
CASES = {
    "plain.pdf": (dict(), True),
    "three-pages.pdf": (dict(n_pages=3), False),
    "four-pages.pdf": (dict(n_pages=4), True),
    "no-refs.pdf": (dict(refs_heading=None), False),
    "refs-only.pdf": (dict(abstract_heading=None), False),
    "2301.12345.pdf": (dict(abstract_heading=None), True),
    "2301.54321v3.pdf": (dict(abstract_heading=None, stamp="2209.00001v7"), True),
    "arxiv_2302.00007v2.pdf": (dict(), True),
    "2024.acl-long.12.pdf": (dict(abstract_heading=None), True),
    "2023.EMNLP-main.7.pdf": (dict(abstract_heading=None), True),
    "stamped.pdf": (dict(abstract_heading=None, stamp="2501.01234v2"), True),
    "stamp-no-refs.pdf": (dict(abstract_heading=None, stamp="2501.01234v2", refs_heading=None), False),
    "personal-text.pdf": (dict(page1_extra=PERSONAL_LINE), False),
    "personal-on-page-2.pdf": (dict(page2_extra=PERSONAL_LINE), True),
    "refs-on-page-2.pdf": (dict(refs_page=2), False),
    "refs-on-page-3.pdf": (dict(refs_page=3), True),
    "abstract-on-page-2.pdf": (dict(abstract_page=2), True),
    "spaced-abstract.pdf": (dict(abstract_heading="A B S T R A C T"), True),
    "caps-refs.pdf": (dict(refs_heading="REFERENCES"), True),
    "numbered-refs.pdf": (dict(refs_heading="7. References"), True),
    "roman-refs.pdf": (dict(refs_heading="VI. REFERENCES"), True),
    "bibliography.pdf": (dict(refs_heading="Bibliography"), True),
    "refs-mid-line.pdf": (dict(refs_heading="See the References"), False),
    "short-title-meta.pdf": (dict(title="Collars", title_size=22, meta_title="Collars: Telemetry for Migrating Herds"),
                             True),
    "short-title-short-meta.pdf": (dict(title="Collars", title_size=22, meta_title="Collars"), True),
    "long-title-meta.pdf": (dict(meta_title="A Different Title Stored in the Metadata"), True),
    "doi.pdf": (dict(doi_line="DOI: 10.1234/Herds.2024.001."), True),
    "doi-in-parens.pdf": (dict(doi_line="(https://doi.org/10.5555/abc-def);"), True),
    "offer_letter_study.pdf": (dict(), False),             # a paper inside, but the name looks personal
    "cv-2301.12345.pdf": (dict(), False),                  # the ID is not at the start of the name
    "owner-locked.pdf": (dict(owner_password="owner-only"), True),
    "user-locked.pdf": (dict(user_password="secret"), False),
    "figures/in-skipped-folder.pdf": (dict(), False),
    ".hidden/in-dot-folder.pdf": (dict(), False),
    "sub/deeper/nested.pdf": (dict(), True),
}


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    root = tmp_path_factory.mktemp("bake off corpus")      # a space in the path, as on a real machine
    for i, (name, (spec, _expected)) in enumerate(CASES.items()):
        # every file gets its own text: the bake-off dropped byte-identical copies, which is not the rule under test
        make(root / name, intro=INTRO + f" This is variant number {i}.", **spec)
    for n in (120, 121):                                   # the upper edge of the page range, with light pages
        write_pdf(root / f"pages-{n}.pdf", paper_pages(intro=INTRO + f" It has {n} pages.", refs_page=3)
                  + [[("An appendix page.", 10, "")] for _ in range(n - 5)])
    write_pdf(root / "thin-first-page.pdf", [[("Collars", 18, "B")]] + paper_pages()[1:])
    write_pdf(root / "blank.pdf", [[] for _ in range(5)])
    write_pdf(root / "slides.pdf", [[(f"Quarterly update, slide {i}. " + FILLER, 12, "")] for i in range(6)])
    (root / "garbage.pdf").write_bytes(b"this is not a pdf at all " * 50)
    (root / "empty.pdf").write_bytes(b"")
    (root / "notes.txt").write_text("not a pdf", encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def records(corpus):
    """What the bake-off's code takes from the folder."""
    return ref.scan([str(corpus)])[0]


@pytest.fixture(scope="module")
def ours(corpus):
    """What the product takes: path -> probe, for every file whose verdict is "paper"."""
    out = {}
    for cand in iter_candidates([corpus]):
        if cand.name_verdict == "personal":
            continue
        probe = probe_pdf(cand.path, cand)
        if probe.verdict == "paper":
            out[cand.path.casefold()] = probe
    return out


def _key(path) -> str:
    return str(path).replace("\\", "/").casefold()


def test_the_reference_takes_the_files_the_cases_expect(corpus, records):
    """Guards the test itself: the generated PDFs sit where they are meant to, on each side of the rule."""
    taken = {_key(r["path"]) for r in records}
    for name, (_spec, expected) in CASES.items():
        assert (_key(corpus / name) in taken) == expected, name
    assert _key(corpus / "pages-120.pdf") in taken and _key(corpus / "pages-121.pdf") not in taken
    assert len(records) == sum(1 for _s, e in CASES.values() if e) + 1


def test_scanner_takes_exactly_the_files_the_bakeoff_took(records, ours):
    assert set(ours) == {_key(r["path"]) for r in records}


def test_ids_and_titles_match_the_bakeoff(records, ours):
    assert records
    for rec in records:
        probe = ours[_key(rec["path"])]
        title, source = ref.final_title(rec)
        assert (probe.title, probe.title_source) == (title, source), rec["file"]
        assert probe.meta_title == rec["meta_title"], rec["file"]
        assert probe.ids.arxiv == rec["arxiv_id"], rec["file"]
        assert probe.ids.doi == rec["doi"], rec["file"]
        assert probe.ids.acl == (rec["acl_id"].lower() if rec["acl_id"] else None), rec["file"]
        assert probe.n_pages == rec["pages"], rec["file"]
        assert probe.sha1[:16] == rec["hash"], rec["file"]


def test_the_golden_values_themselves(ours):
    """A few values pinned by hand, so a mistake copied into both sides would still show."""
    ours = {p.path.rsplit("/", 1)[-1]: p for p in ours.values()}
    assert ours["plain.pdf"].title == "Telemetry Collars for Tracking Migrating Herds"
    assert ours["short-title-meta.pdf"].title == "Collars: Telemetry for Migrating Herds"
    assert ours["short-title-meta.pdf"].title_source == "pdf-metadata"
    assert ours["short-title-short-meta.pdf"].title == "Collars"
    assert ours["long-title-meta.pdf"].title_source == "pdf-largest-font"
    assert ours["2301.54321v3.pdf"].ids.arxiv == "2301.54321"       # the file name wins over the stamp
    assert ours["2301.54321v3.pdf"].arxiv_version == "v3"
    assert ours["stamped.pdf"].ids.arxiv == "2501.01234" and ours["stamped.pdf"].arxiv_version == "v2"
    assert ours["2023.EMNLP-main.7.pdf"].ids.acl == "2023.emnlp-main.7"
    assert ours["doi.pdf"].ids.doi == "10.1234/Herds.2024.001"
    assert ours["doi-in-parens.pdf"].ids.doi == "10.5555/abc-def"
