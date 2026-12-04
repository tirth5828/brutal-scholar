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

    def parse_author_lines(lines):
        return [Author(name=n.strip()) for line in lines for n in line.split(",") if n.strip()]
    monkeypatch.setattr(kinds, "decide_kind", decide_kind)
    monkeypatch.setattr(kinds, "parse_author_lines", parse_author_lines, raising=False)
    return seen


@pytest.fixture
def fake_resolver(monkeypatch):
    """Counts every call. Offline it knows nothing; online it confirms the record."""
    calls = []

    def fake(entry, *, sources=None, config, offline=False, localbib=None):
        calls.append({"title": entry.title, "offline": offline, "sources": sources})
        if offline:
            return Resolved(state="local")
        return Resolved(state="resolved", ids=Ids(openalex="W4200000001"), venue="Journal Of Fakes", year=2021,
                        title=entry.title or "A Title The Source Knew",
                        sources={"venue": "fake-source", "year": "fake-source"})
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


def test_kinds_and_who_may_be_looked_up(root, paths, probes, library, fake_kinds, monkeypatch):
    calls = []

    def fake(entry, *, sources=None, config, offline=False, localbib=None):
        calls.append((entry.title, offline, sources))
        if offline:
            return Resolved(state="local")
        return Resolved(state="resolved", venue="Journal Of Fakes", year=2021, sources={"venue": "fake-source"})
    monkeypatch.setattr(resolve, "resolve", fake)
    monkeypatch.setattr(resolve, "default_sources", lambda config: ["a-source"], raising=False)
    _authored(probes, _corpus(root))
    identity = AuthorIdentity(names=["Dr Own"], orcid="0000-0001-2345-6789")
    report = ingest(paths, [root], offline=False, config=Config(author=identity), sync_index=False)
    assert report["new"] == 5 and "notes" not in report

    def entry(start):
        return next(e for e in library() if e.title.startswith(start))

    def online(start):
        return [c for c in calls if not c[1] and c[0].startswith(start)]

    own, draft, namesake, preprint, other = (entry(OWN), entry(DRAFT), entry(NAME_ONLY), entry("A Namesake"),
                                             entry("Somebody Else"))
    assert (own.kind, own.kind_confirmed, own.resolve_state) == ("own-paper", True, "resolved")
    assert own.venue == "Journal Of Fakes" and own.provenance["venue"] == "fake-source"
    assert own.provenance["kind"] == "author-identity" and own.provenance["authors"] == "pdf-author-lines"
    assert [a.name for a in own.authors] == ["Dr Own", "Bo Sample"]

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

    assert (other.kind, other.kind_confirmed, other.resolve_state) == ("reference", True, "resolved")
    assert other.provenance["kind"] == "default" and len(online("Somebody Else")) == 1
    assert all(c[2] == ["a-source"] for c in calls if not c[1])

    # decide_kind was given the author identity and whether a public record exists.
    def public(*names):
        return [s["public"] for s in fake_kinds if s["names"] == list(names)]

    assert all(s["identity"] is identity for s in fake_kinds)
    assert public("Dr Draft") == [False] and public("Dr Namesake", "Ada Example") == [False]
    assert public("Dr Namesake") == [True, True]                 # an arXiv ID; asked again once the record was confirmed
    assert public("Dr Own", "Bo Sample") == [False, True]


def test_offline_run_never_calls_the_online_resolver(root, paths, probes, library, fake_kinds, fake_resolver, monkeypatch):
    monkeypatch.setattr(resolve, "default_sources", lambda: ["a-source"], raising=False)
    _authored(probes, _corpus(root))
    ingest(paths, [root], offline=True, config=Config(), sync_index=False)
    assert [c for c in fake_resolver if not c["offline"]] == [] and len(fake_resolver) == 4     # none for the draft
    ingest(paths, [root], offline=False, config=Config(offline=True), sync_index=False)     # the config says offline
    assert [c for c in fake_resolver if not c["offline"]] == []
    assert {e.resolve_state for e in library()} == {"local", "skipped"}


def test_without_source_clients_the_online_step_is_skipped(root, paths, probes, library, fake_resolver, monkeypatch):
    monkeypatch.delattr(resolve, "default_sources", raising=False)
    make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    report = ingest(paths, [root], offline=False, config=Config(), sync_index=False)
    assert report["new"] == 1 and [c for c in fake_resolver if not c["offline"]] == []
    assert library()[0].resolve_state == "local"                 # left as the offline step set it


def test_a_latex_build_beside_the_pdf_is_passed_to_decide_kind(root, paths, probes, fake_kinds):
    make_paper(root / "thesis" / "main.pdf", **PAPERS["zebra"])
    (root / "thesis" / "main.tex").write_text("\\documentclass{article}", encoding="utf-8")
    make_paper(root / "downloads" / "quantum.pdf", **PAPERS["quantum"])
    ingest(paths, [root], config=Config(), sync_index=False)
    assert sorted(s["latex"] for s in fake_kinds) == [False, True]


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


def test_work_the_resolver_names_joins_the_entry_that_has_it(root, paths, probes, library, monkeypatch):
    """Two different PDFs (a preprint and the published version) of one work: the resolved DOI joins them."""
    def fake(entry, *, sources=None, config, offline=False, localbib=None):
        return Resolved(state="local") if offline else Resolved(state="resolved", ids=Ids(doi="10.5555/zebra.2025"))
    monkeypatch.setattr(resolve, "resolve", fake)
    monkeypatch.setattr(resolve, "default_sources", lambda: ["a-source"], raising=False)
    make_paper(root / "a-preprint.pdf", **PAPERS["zebra"])
    make_paper(root / "b-published.pdf", **{**PAPERS["zebra"], "title": "Tracking Zebra Migration With Collars",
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
    assert e["resolve_state"] == "deferred" and e["provenance"]["doi"] == "user"
    assert [x.ids.doi for x in library()] == ["10.1145/3292500.3330701"]


def test_add_by_arxiv_url(cli, library):
    code, out = cli("add", "https://arxiv.org/abs/1706.03762v5", "--offline")
    assert code == 0 and out["data"]["given"]["as"] == "arxiv"
    assert out["data"]["entry"]["ids"] == {"arxiv": "1706.03762"}
    code, out = cli("add", "10.48550/arXiv.1706.03762", "--offline")          # the arXiv DOI of the same preprint
    assert out["data"]["added"] is False and out["data"]["matched_by"] == "arxiv" and len(library()) == 1


def test_add_by_title_offline_is_deferred_and_keeps_the_title(cli, library):
    code, out = cli("add", "Attention", "is", "all", "you", "need", "--offline")
    assert code == 0, out
    e = out["data"]["entry"]
    assert e["title"] == "Attention is all you need" and e["title_source"] == "user"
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
    assert e["resolve_state"] == "deferred"                          # the online lookup is still owed


def test_add_looks_up_online_when_sources_exist(cli, library, fake_resolver, monkeypatch):
    monkeypatch.setattr(resolve, "default_sources", lambda paths, config: ["a-source"], raising=False)
    code, out = cli("add", "10.1145/3292500.3330701", "--no-index")
    e = out["data"]["entry"]
    assert code == 0 and e["resolve_state"] == "resolved" and e["venue"] == "Journal Of Fakes"
    assert e["title"] == "A Title The Source Knew" and e["ids"]["openalex"] == "W4200000001"
    assert [c["offline"] for c in fake_resolver] == [True, False] and fake_resolver[1]["sources"] == ["a-source"]
    # A title that resolves to a work already in the library returns that entry.
    code, out = cli("add", "Some", "other", "wording", "of", "it", "--no-index")
    assert out["data"]["added"] is False and out["data"]["matched_by"] == "openalex" and len(library()) == 1


def test_add_an_own_paper_gets_its_kind_from_author_identity(cli, library, monkeypatch):
    def fake(entry, *, sources=None, config, offline=False, localbib=None):
        return Resolved(state="local") if offline else Resolved(state="resolved", title="My Own Paper",
                                                                authors=[Author(name="Dr Own")])
    monkeypatch.setattr(resolve, "resolve", fake)
    monkeypatch.setattr(resolve, "default_sources", lambda: ["a-source"], raising=False)
    monkeypatch.setattr(kinds, "decide_kind", lambda authors, **kw: ("own-paper", True))
    code, out = cli("add", "10.1234/mine", "--no-index")
    assert out["data"]["entry"]["kind"] == "own-paper" and out["data"]["entry"]["provenance"]["kind"] == "author-identity"


def test_add_needs_something(cli):
    code, out = cli("add", "   ")
    assert code == 2 and out["error"]["code"] == "USAGE"
