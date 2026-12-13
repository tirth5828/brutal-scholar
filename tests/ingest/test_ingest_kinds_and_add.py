"""Kinds and the resolver seam (with fakes), and `brutal-scholar add`."""
import pytest

from brutal_scholar import kinds, resolve
from brutal_scholar.cli.add import detect
from brutal_scholar.config import AuthorIdentity, Config, save_config
from brutal_scholar.ingest import ingest
from brutal_scholar.model import Author, Ids, Resolved
from helpers.pdfgen import PAPERS, make_paper

OWN, DRAFT, NAME_ONLY = "Tracking Zebra", "Error Mitigation", "Fermentation"


@pytest.fixture
def fake_kinds(monkeypatch):
    """own paper (confirmed), draft, own paper by name only (unconfirmed), everything else a reference."""
    seen = []

    def decide_kind(authors, *, has_public_record, identity, is_latex_project=False):
        names = [a.name for a in authors]
        seen.append({"names": names, "public": has_public_record, "identity": identity, "latex": is_latex_project})
        if "Dr Own" in names:
            return "own-paper", True
        if "Dr Draft" in names:
            return "draft", True
        if "Dr Namesake" in names:
            return "own-paper", False
        return "reference", True
    monkeypatch.setattr(kinds, "decide_kind", decide_kind)
    return seen


@pytest.fixture
def sources(monkeypatch):
    """`resolve.default_sources` replaced by a counter that hands back a stand-in."""
    made = []

    def default_sources(paths, config):
        made.append((paths, config))
        return ["a-source"]
    monkeypatch.setattr(resolve, "default_sources", default_sources)
    return made


@pytest.fixture
def fake_resolver(monkeypatch):
    """Counts every call. Offline it knows nothing; online it confirms the record."""
    calls = []

    def fake(entry, *, sources=None, config, offline=False, localbib=None, hints=()):
        calls.append({"title": entry.title, "offline": offline, "sources": sources, "hints": list(hints)})
        if offline:
            return Resolved(state="deferred", note="offline: no source was asked")
        return Resolved(state="resolved", ids=Ids(openalex="W4200000001"), venue="Journal Of Fakes", year=2021,
                        title="A Title The Source Knew" if entry.title_source == "placeholder" else entry.title,
                        sources={"venue": "fake-source", "year": "fake-source", "title": "fake-source",
                                 "ids.openalex": "fake-source"})
    monkeypatch.setattr(resolve, "resolve", fake)
    return calls


def _authored(probes, mapping):
    """Give each PDF the author lines the scanner would have found near its title."""
    for name, authors in mapping.items():
        probes.override[name] = (lambda a: lambda probe: (setattr(probe, "author_lines", [a]) or probe))(authors)


def _corpus(root):
    for name, spec in PAPERS.items():
        make_paper(root / f"{name}.pdf", **spec)
    make_paper(root / "preprint.pdf", title="A Namesake Paper With A Public Record", arxiv_stamp="2503.04567",
               abstract="This preprint is public and carries an arXiv stamp on its first page. " * 4,
               intro="We introduce the namesake problem at some length here. " * 8)
    make_paper(root / "other.pdf", title="Somebody Else Wrote This Paper",
               abstract="A paper by other people about other things entirely, saved by the researcher. " * 4,
               intro="We introduce the other topic at some length here. " * 8)
    return {"zebra.pdf": "Dr Own, Bo Sample", "quantum.pdf": "Dr Draft", "sourdough.pdf": "Dr Namesake, Ada Example",
            "preprint.pdf": "Dr Namesake", "other.pdf": "Ada Example"}


def test_kinds_and_who_may_be_looked_up(root, paths, probes, library, fake_kinds, sources, monkeypatch):
    calls = []

    def fake(entry, *, sources=None, config, offline=False, localbib=None, hints=()):
        calls.append((entry.title, offline, sources, list(hints)))
        if offline:
            return Resolved(state="deferred")
        return Resolved(state="resolved", venue="Journal Of Fakes", year=2021, sources={"venue": "fake-source"})
    monkeypatch.setattr(resolve, "resolve", fake)
    _authored(probes, _corpus(root))
    identity = AuthorIdentity(names=["Dr Own"], orcid="0000-0001-2345-6789")
    config = Config(author=identity)
    report = ingest(paths, [root], offline=False, config=config, sync_index=False)
    assert report["new"] == 5 and "notes" not in report
    assert sources == [(paths, config)]                         # built once for the whole run

    def entry(start):
        return next(e for e in library() if e.title.startswith(start))

    def online(start):
        return [c for c in calls if not c[1] and c[0].startswith(start)]

    own, draft, namesake, preprint, other = (entry(OWN), entry(DRAFT), entry(NAME_ONLY), entry("A Namesake"),
                                             entry("Somebody Else"))
    assert (own.kind, own.kind_confirmed, own.resolve_state) == ("own-paper", True, "resolved")
    assert own.venue == "Journal Of Fakes" and own.provenance["venue"] == "fake-source"
    assert own.provenance["kind"] == "author-identity" and own.provenance["authors"] == "pdf-author-lines"
    assert [a.name for a in own.authors] == ["Dr Own", "Bo Sample"]      # the real parse_author_lines

    # A draft reaches no resolver at all: not the online one, not even the offline one.
    assert (draft.kind, draft.kind_confirmed, draft.resolve_state) == ("draft", True, "skipped")
    assert [c for c in calls if c[0].startswith(DRAFT)] == []
    assert draft.venue is None and draft.provenance["kind"] == "author-identity"
    assert len([c for c in calls if c[1]]) == 4               # every other new entry had its offline step

    # A name-only match with no public ID awaits the researcher, and stays on the machine until then.
    assert (namesake.kind, namesake.kind_confirmed, namesake.resolve_state) == ("own-paper", False, "skipped")
    assert online(NAME_ONLY) == []

    # The same name-only match on a paper that is already public may be looked up.
    assert (preprint.kind, preprint.kind_confirmed, preprint.resolve_state) == ("own-paper", False, "resolved")
    assert preprint.ids.arxiv == "2503.04567" and len(online("A Namesake")) == 1
    assert preprint.provenance["ids.arxiv"] == "pdf-page-1"

    assert (other.kind, other.kind_confirmed, other.resolve_state) == ("reference", True, "resolved")
    assert other.provenance["kind"] == "default" and len(online("Somebody Else")) == 1
    assert all(c[2] == ["a-source"] for c in calls if not c[1])
    assert online("Somebody Else")[0][3] == ["Ada Example"]     # the lines near the title go along as hints

    def public(*names):
        return [s["public"] for s in fake_kinds if s["names"] == list(names)]

    assert all(s["identity"] is identity for s in fake_kinds)
    assert public("Dr Draft") == [False] and public("Dr Namesake", "Ada Example") == [False]
    assert public("Dr Namesake") == [True, True]                 # an arXiv ID; asked again once the record was confirmed
    assert public("Dr Own", "Bo Sample") == [False, True]


def test_offline_run_builds_no_sources_and_never_calls_the_online_resolver(root, paths, probes, library, fake_kinds,
                                                                             fake_resolver, sources):
    _authored(probes, _corpus(root))
    ingest(paths, [root], offline=True, config=Config(), sync_index=False)
    assert [c for c in fake_resolver if not c["offline"]] == [] and len(fake_resolver) == 4     # none for the draft
    ingest(paths, [root], offline=False, config=Config(offline=True), sync_index=False)     # the config says offline
    assert [c for c in fake_resolver if not c["offline"]] == [] and sources == []
    assert {e.resolve_state for e in library()} == {"deferred", "skipped"}


def test_real_kinds_decide_from_the_author_lines_on_page_one(root, paths, probes, library):
    """No fakes: the scanner's author lines, kinds.parse_author_lines and kinds.decide_kind."""
    make_paper(root / "mine.pdf", authors="Ada Example, Bo Sample", **PAPERS["zebra"])
    make_paper(root / "mine-posted.pdf", authors="A. Example and Cy Third", arxiv_stamp="2504.01234",
               **PAPERS["quantum"])
    make_paper(root / "theirs.pdf", authors="Dee Other, Eli Else", **PAPERS["sourdough"])
    identity = AuthorIdentity(names=["Ada Example"])
    report = ingest(paths, [root], config=Config(author=identity), sync_index=False)
    assert report["new"] == 3
    by = {e.title.split()[0]: e for e in library()}
    mine, posted, theirs = by["Tracking"], by["Error"], by["Fermentation"]
    # A name match is never assumed: unconfirmed. No public record: a draft, which is never looked up.
    assert (mine.kind, mine.kind_confirmed, mine.resolve_state) == ("draft", False, "skipped")
    assert [a.name for a in mine.authors][:2] == ["Ada Example", "Bo Sample"]
    assert (posted.kind, posted.kind_confirmed) == ("own-paper", False) and posted.ids.arxiv == "2504.01234"
    assert (theirs.kind, theirs.kind_confirmed) == ("reference", True)


def test_an_empty_identity_makes_everything_a_reference(root, paths, probes, library):
    make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    ingest(paths, [root], config=Config(), sync_index=False)
    assert [(e.kind, e.kind_confirmed, e.provenance["kind"]) for e in library()] == [("reference", True, "default")]


def test_a_latex_project_is_passed_to_decide_kind(root, paths, probes, fake_kinds):
    make_paper(root / "thesis" / "main.pdf", **PAPERS["zebra"])                  # beside its own build file
    (root / "thesis" / "main.tex").write_text("\\documentclass{article}", encoding="utf-8")
    make_paper(root / "paper" / "build" / "out.pdf", **PAPERS["sourdough"])      # scan.in_latex_project: .tex and .bib
    (root / "paper" / "paper.tex").write_text("\\documentclass{article}", encoding="utf-8")
    (root / "paper" / "refs.bib").write_text("", encoding="utf-8")
    make_paper(root / "downloads" / "quantum.pdf", **PAPERS["quantum"])
    ingest(paths, [root], config=Config(), sync_index=False)
    assert sorted(s["latex"] for s in fake_kinds) == [False, True, True]


def test_a_draft_in_a_latex_project_with_no_author_is_asked_about(root, paths, probes, library):
    """The real rule 4: no author known, a LaTeX project, no public record -> a draft, unconfirmed."""
    make_paper(root / "paper" / "main.pdf", authors="Anonymous Authors", **PAPERS["zebra"])
    (root / "paper" / "main.tex").write_text("\\documentclass{article}", encoding="utf-8")
    ingest(paths, [root], config=Config(author=AuthorIdentity(names=["Ada Example"])), sync_index=False)
    (entry,) = library()
    assert (entry.kind, entry.kind_confirmed, entry.resolve_state) == ("draft", False, "skipped")


def test_a_paper_that_cannot_be_stored_does_not_stop_the_run(tree, paths, probes, library, monkeypatch):
    from brutal_scholar.store import Store
    real_create = Store.create

    def picky(self, entry):
        if entry.title.startswith("Error Mitigation"):
            raise PermissionError("the folder is locked")
        return real_create(self, entry)
    monkeypatch.setattr(Store, "create", picky)
    said = []
    report = ingest(paths, [tree], config=Config(), sync_index=False, progress=said.append)
    assert (report["new"], report["failed"], report["complete"]) == (2, 1, True)
    assert any("could not be stored" in n for n in report["notes"]) and any("quantum.pdf" in m for m in said)
    monkeypatch.setattr(Store, "create", real_create)
    probes.calls.clear()
    again = ingest(paths, [tree], config=Config(), sync_index=False)
    assert probes.names() == ["quantum.pdf"] and again["new"] == 1 and len(library()) == 3


def test_a_resolver_that_fails_does_not_stop_the_run(root, paths, probes, library, monkeypatch):
    def boom(entry, **kw):
        raise RuntimeError("bad record")
    monkeypatch.setattr(resolve, "resolve", boom)
    make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    report = ingest(paths, [root], config=Config(), sync_index=False)
    assert report["new"] == 1 and any("resolver failed" in n for n in report["notes"])


def test_work_the_resolver_names_joins_the_entry_that_has_it(root, paths, probes, library, sources, monkeypatch):
    """Two different PDFs (a preprint and the published version) of one work: the resolved DOI joins them."""
    def fake(entry, *, sources=None, config, offline=False, localbib=None, hints=()):
        return Resolved(state="deferred") if offline else Resolved(state="resolved", ids=Ids(doi="10.5555/zebra.2025"))
    monkeypatch.setattr(resolve, "resolve", fake)
    make_paper(root / "a-preprint.pdf", **PAPERS["zebra"])
    make_paper(root / "b-published.pdf", **{**PAPERS["zebra"], "title": "Collars That Track Zebra Herds Cheaply",
                                             "intro": PAPERS["zebra"]["intro"] + " Camera-ready text."})
    report = ingest(paths, [root], offline=False, config=Config(), sync_index=False)
    assert (report["new"], report["attached"]) == (1, 1)
    (entry,) = library()
    assert entry.ids.doi == "10.5555/zebra.2025" and len(entry.files) == 2


# -- add ---------------------------------------------------------------------------------
@pytest.mark.parametrize("given, kind, value", [
    ("10.1145/3292500.3330701", "doi", "10.1145/3292500.3330701"),
    ("https://doi.org/10.1145/3292500.3330701", "doi", "10.1145/3292500.3330701"),
    ("http://dx.doi.org/10.1145/3292500.3330701.", "doi", "10.1145/3292500.3330701."),
    ("doi: 10.1145/3292500.3330701", "doi", "10.1145/3292500.3330701"),
    ("https://dl.acm.org/doi/10.1145/3292500.3330701", "doi", "10.1145/3292500.3330701"),
    ("1706.03762", "arxiv", "1706.03762"),
    ("arXiv:1706.03762v5", "arxiv", "1706.03762"),
    ("https://arxiv.org/abs/1706.03762v2", "arxiv", "1706.03762"),
    ("arxiv.org/pdf/1706.03762.pdf", "arxiv", "1706.03762"),
    ("https://arxiv.org/abs/hep-th/9901001", "arxiv", "hep-th/9901001"),
    ("https://aclanthology.org/2024.acl-long.12/", "acl", "2024.acl-long.12"),
    ("2024.acl-long.12", "acl", "2024.acl-long.12"),
    ("https://openalex.org/W2963403868", "openalex", "W2963403868"),
    ("Attention is all you need", "title", "Attention is all you need"),
    ("  Attention   is all\tyou need ", "title", "Attention is all you need"),
    ("A survey of 10.1145/3292500 style identifiers", "title", "A survey of 10.1145/3292500 style identifiers"),
])
def test_detect(given, kind, value):
    what, ids, title = detect(given)
    assert what == kind
    assert (title if kind == "title" else getattr(ids, kind)) == value


def test_add_by_doi_offline(cli, library):
    code, out = cli("add", "https://doi.org/10.1145/3292500.3330701", "--offline")
    assert code == 0, out
    d = out["data"]
    assert d["added"] is True and d["already_in_library"] is False and d["given"]["as"] == "doi"
    e = d["entry"]
    assert e["ids"] == {"doi": "10.1145/3292500.3330701"} and e["kind"] == "reference"
    assert e["resolve_state"] == "deferred" and e["provenance"]["ids.doi"] == "user"
    assert [x.ids.doi for x in library()] == ["10.1145/3292500.3330701"]


def test_add_by_arxiv_url(cli, library):
    code, out = cli("add", "https://arxiv.org/abs/1706.03762v5", "--offline")
    assert code == 0 and out["data"]["given"]["as"] == "arxiv"
    assert out["data"]["entry"]["ids"] == {"arxiv": "1706.03762"}
    code, out = cli("add", "10.48550/arXiv.1706.03762", "--offline")          # the arXiv DOI of the same preprint
    assert out["data"]["added"] is False and out["data"]["matched_by"] == "arxiv" and len(library()) == 1


def test_add_by_id_offline_gets_a_placeholder_title_the_resolver_replaces(cli, library, paths):
    code, out = cli("add", "arXiv:2401.01234", "--offline", "--no-index")
    e = out["data"]["entry"]
    assert code == 0 and e["title"] == "(unresolved) arXiv:2401.01234" and e["title_source"] == "placeholder"
    assert e["slug"] == "unresolved-arxiv-2401-01234" and e["provenance"]["title"] == "placeholder"
    _, out = cli("add", "10.1145/3292500.3330701", "--offline", "--no-index")
    assert out["data"]["entry"]["title"] == "(unresolved) doi:10.1145/3292500.3330701"

    (entry,) = [x for x in library() if x.ids.arxiv]
    found = Resolved(state="resolved", title="The Real Title Of The Paper", sources={"title": "arxiv"})
    entry = resolve.apply_resolved(entry, found)
    assert (entry.title, entry.title_source, entry.provenance["title"]) == ("The Real Title Of The Paper", "arxiv", "arxiv")


def test_a_placeholder_title_is_never_sent_to_a_source(paths):
    """The real resolver, with source clients that record what they are asked."""
    from types import SimpleNamespace

    from brutal_scholar.model import Entry
    from brutal_scholar.sources import Lookup
    asked = []

    def client(name):
        def lookup(kind):
            return lambda value: asked.append((name, kind, value)) or Lookup("not_found", source=name)
        return SimpleNamespace(by_id=lookup("id"), by_doi=lookup("doi"), search=lookup("search"),
                               search_title=lookup("search"))
    fake = SimpleNamespace(arxiv=client("arxiv"), openalex=client("openalex"), crossref=client("crossref"))
    entry = Entry(kind="reference", kind_confirmed=True, ids=Ids(arxiv="2401.01234"),
                  title="(unresolved) arXiv:2401.01234", title_source="placeholder")
    found = resolve.resolve(entry, sources=fake, config=Config(), offline=False)
    assert found.state == "failed" and asked and not [a for a in asked if a[1] == "search"]
    entry.title, entry.title_source = "A Real Title Somebody Typed In", "given"
    resolve.resolve(entry, sources=fake, config=Config(), offline=False)
    assert ("openalex", "search", "A Real Title Somebody Typed In") in asked


def test_add_by_title_offline_is_deferred_and_keeps_the_title(cli, library):
    code, out = cli("add", "Attention", "is", "all", "you", "need", "--offline")
    assert code == 0, out
    e = out["data"]["entry"]
    assert e["title"] == "Attention is all you need" and e["title_source"] == "given"
    assert e["provenance"]["added-from"] == "title: Attention is all you need"
    assert e["resolve_state"] == "deferred" and e["ids"] == {} and e["kind"] == "reference"
    assert out["data"]["index"]["added"] == 1
    code, out = cli("search", "attention is all you need", "-k", "1")
    assert out["data"]["hits"][0]["id"] == e["id"]


def test_add_the_same_thing_twice_returns_the_same_entry(cli, library):
    _, first = cli("add", "10.1145/3292500.3330701", "--offline", "--no-index")
    code, again = cli("add", "doi:10.1145/3292500.3330701", "--offline", "--no-index")
    assert code == 0 and again["data"]["added"] is False and again["data"]["already_in_library"] is True
    assert again["data"]["entry"]["id"] == first["data"]["entry"]["id"] and again["data"]["matched_by"] == "doi"
    _, t1 = cli("add", "Attention is all you need", "--offline", "--no-index")
    _, t2 = cli("add", "attention is ALL you need!", "--offline", "--no-index")
    assert t2["data"]["added"] is False and t2["data"]["entry"]["id"] == t1["data"]["entry"]["id"]
    assert len(library()) == 2


def test_add_a_similar_title_is_its_own_entry_that_names_the_other(cli, library):
    _, first = cli("add", "Tracking Zebra Migration with Low-Cost Collars", "--offline", "--no-index")
    code, near = cli("add", "Tracking the Zebra Migration with Low-Cost Collars", "--offline", "--no-index")   # 0.96
    assert near["data"]["added"] is False and near["data"]["matched_by"] == "fuzzy"
    code, far = cli("add", "Tracking Zebra Migrations with the Low-Cost Colars", "--offline", "--no-index")    # 0.94
    assert far["data"]["added"] is True and len(library()) == 2
    assert far["data"]["entry"]["provenance"]["possible_duplicate_of"] == first["data"]["entry"]["id"]
    assert any("very similar title" in w for w in far["warnings"])


def test_add_as_lead_with_a_project_then_saved_as_reference(cli, library):
    code, out = cli("add", "1706.03762", "--as", "lead", "--project", "transformers", "--offline", "--no-index")
    e = out["data"]["entry"]
    assert code == 0 and e["kind"] == "lead" and e["projects"] == ["transformers"]
    assert library()[0].touched == ""                               # a lead the researcher has not used yet
    code, out = cli("add", "arXiv:1706.03762", "--project", "reading-group", "--offline", "--no-index")
    e = out["data"]["entry"]
    assert out["data"]["added"] is False and out["data"]["promoted_from_lead"] is True
    assert e["kind"] == "reference" and e["projects"] == ["transformers", "reading-group"]
    assert len(library()) == 1 and library()[0].touched != ""


def test_add_resolves_from_a_local_bib_file(cli, paths, tmp_path, library):
    bib = tmp_path / "refs.bib"
    bib.write_text('@inproceedings{k19,\n  title = "A Paper In The Bibliography",\n  author = "Writer, Ada and Author, Bo",\n'
                   '  booktitle = "Proceedings of Things",\n  year = "2019",\n  doi = "10.1234/bib.2019",\n}\n',
                   encoding="utf-8")
    paths.ensure()
    save_config(paths, Config(bib_files=[str(bib)]))
    code, out = cli("add", "10.1234/BIB.2019", "--offline", "--no-index")
    e = out["data"]["entry"]
    assert code == 0 and e["title"] == "A Paper In The Bibliography" and e["year"] == 2019
    assert e["authors"] == ["Ada Writer", "Bo Author"] and e["provenance"]["title"] == "local-bib"
    assert e["title_source"] == "local-bib" and e["resolve_state"] == "deferred"     # the online lookup is still owed


def test_ingest_names_the_folder_from_a_local_bib_record(root, paths, tmp_path, library, probes):
    """Ordinary ingest resolves before the entry is stored, so the folder is named from the record found
    (year and first author included), not from page 1. Offline, with no source, page 1 names it."""
    bib = tmp_path / "refs.bib"
    bib.write_text('@article{w19,\n  title = "Tracking Zebra Migration with Low-Cost Collars",\n'
                   '  author = "Writer, Ada and Author, Bo",\n  year = "2019",\n  doi = "10.1234/zebra.2019",\n}\n',
                   encoding="utf-8")
    make_paper(root / "zebra.pdf", doi="10.1234/zebra.2019", **PAPERS["zebra"])
    make_paper(root / "quantum.pdf", **PAPERS["quantum"])
    ingest(paths, [root], offline=True, config=Config(bib_files=[str(bib)]), sync_index=False)
    slugs = {e.title.split()[0]: (e.slug, e.title_source) for e in library()}
    assert slugs == {"Tracking": ("2019-writer-tracking-zebra-migration-with-low", "local-bib"),
                     "Error": ("example-error-mitigation-for-shallow-quantum", "pdf-largest-font")}


def test_add_looks_up_online_when_allowed(cli, library, fake_resolver, sources):
    code, out = cli("add", "10.1145/3292500.3330701", "--no-index")
    e = out["data"]["entry"]
    assert code == 0 and e["resolve_state"] == "resolved" and e["venue"] == "Journal Of Fakes"
    assert e["title"] == "A Title The Source Knew" and e["ids"]["openalex"] == "W4200000001"
    assert e["title_source"] == "fake-source" and e["provenance"]["ids.openalex"] == "fake-source"
    assert [c["offline"] for c in fake_resolver] == [True, False] and fake_resolver[1]["sources"] == ["a-source"]
    # A title that resolves to a work already in the library returns that entry.
    code, out = cli("add", "Some", "other", "wording", "of", "it", "--no-index")
    assert out["data"]["added"] is False and out["data"]["matched_by"] == "openalex" and len(library()) == 1


def test_add_offline_builds_no_sources(cli, fake_resolver, sources):
    cli("add", "10.1145/3292500.3330701", "--offline", "--no-index")
    assert sources == [] and [c["offline"] for c in fake_resolver] == [True]


def test_add_an_own_paper_gets_its_kind_from_author_identity(cli, library, paths, sources, monkeypatch):
    def fake(entry, *, sources=None, config, offline=False, localbib=None, hints=()):
        return Resolved(state="deferred") if offline else Resolved(
            state="resolved", title="My Own Paper", sources={"title": "openalex"},
            authors=[Author(name="Ada Example", orcid="0000-0002-1825-0097")])
    monkeypatch.setattr(resolve, "resolve", fake)
    paths.ensure()
    save_config(paths, Config(author=AuthorIdentity(names=["Ada Example"], orcid="0000-0002-1825-0097")))
    code, out = cli("add", "10.1234/mine", "--no-index")
    e = out["data"]["entry"]
    assert (e["kind"], e["kind_confirmed"], e["provenance"]["kind"]) == ("own-paper", True, "author-identity")


def test_add_needs_something(cli):
    code, out = cli("add", "   ")
    assert code == 2 and out["error"]["code"] == "USAGE"
