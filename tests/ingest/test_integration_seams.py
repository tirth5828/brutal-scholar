"""Ingest on the real modules: the scanner's rules and verdicts, the resolver's gates, identity's
title match, the index when the model is missing, and arXiv text with --deep-text."""
import sys
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest

from brutal_scholar import ingest as ingest_mod
from brutal_scholar import resolve, scan
from brutal_scholar import rules as R
from brutal_scholar.config import AuthorIdentity, Config
from brutal_scholar.errors import BSError
from brutal_scholar.fsutil import read_json, read_jsonl, write_json_atomic
from brutal_scholar.identity import IdentityIndex
from brutal_scholar.index import Index
from brutal_scholar.ingest import _guess, ingest
from brutal_scholar.model import Ids, Probe, Resolved
from brutal_scholar.sources import Lookup
from brutal_scholar.store import Store
from helpers.pdfgen import FILLER, PAPERS, make_paper, make_plain

ARXIV_HTML = (Path(__file__).parent.parent / "text" / "fixtures" / "arxiv_paper.html").read_bytes()


def run(paths, root, **kw):
    kw.setdefault("sync_index", False)
    return ingest(paths, [root], config=kw.pop("config", Config()), **kw)


def sha1_of(path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def set_rules(paths, **rules):
    paths.ensure()
    write_json_atomic(paths.rules, rules)


# ============================================================ 1. one rules file, one reading of it
RULES = {
    "schema": 1,
    "skip_folders": ["Slides", {"path": "C:/Users/me/Papers/Old Scans", "why": "all scans"}],
    "skip_name_patterns": [{"pattern": "lecture-*-notes.pdf", "made": "2026-12-04"}, "*/teaching/*.pdf"],
    "treat_as_paper": ["C:/Users/me/Papers/offer_curves.pdf", {"sha1": "3FA9C1D2B7E4"}, "C:/Users/me/Reports", "tr-*.pdf"],
    "treat_as_not_paper": [{"path": "C:/Users/me/Papers/handout.pdf"}, "9b1c0d7e55aa0000"],
    "skip_producers": [{"producer": "PowerPoint"}],
    "reconsider": [{"path": "C:/Users/me/Papers/cover_letter_generation.pdf"}],
    "a_newer_key": {"kept": True},
}


@pytest.mark.xfail(sys.platform != "win32", strict=False,
                   reason="rules match paths with Windows semantics; Linux and macOS matching is an open question")
def test_rules_py_answers_exactly_as_the_scanner_does():
    compiled = scan.Rules.of(RULES)
    full_sha = "3fa9c1d2b7e4" + "0" * 28
    for path in ("C:/Users/me/Papers/offer_curves.pdf", "c:\\users\\ME\\papers\\OFFER_CURVES.PDF",
                 "C:/Users/me/Papers/other.pdf", "C:/Users/me/Papers/handout.pdf",
                 "C:/Users/me/Papers/cover_letter_generation.pdf", "C:/Users/me/Reports/2020/a.pdf", "D:/q/TR-0042.pdf"):
        for sha1 in (None, full_sha, "9b1c0d7e55aa0000" + "f" * 24, "e" * 40):
            assert (R.says_paper(RULES, path, sha1) == "file") == compiled.accepts(path=path, sha1=sha1), (path, sha1)
            assert (R.says_not_paper(RULES, path, sha1) == "file") == compiled.rejects(path=path, sha1=sha1), (path, sha1)
        assert R.wants_reconsider(RULES, path) == compiled.reconsiders(path)
    # What ingest reads beyond the scanner: a folder or a glob in treat_as_paper, for unsure files only.
    assert R.says_paper(RULES, "C:/Users/me/Reports/2020/a.pdf") == "folder" and R.says_paper(RULES, "D:/q/TR-0042.pdf") == "pattern"
    assert not compiled.accepts(path="C:/Users/me/Reports/2020/a.pdf") and not compiled.accepts(path="D:/q/TR-0042.pdf")
    assert R.values(RULES, "skip_producers") == ["PowerPoint"] and compiled.producer_match("Microsoft\u00ae PowerPoint 2019")
    assert sorted(R.KEYS) == sorted(scan.RULE_KEYS) and set(R.FIELDS) == set(scan.RULE_KEYS)


def test_skip_rules_agree_with_the_walk(root, paths):
    for rel in ("a.pdf", "Slides/talk.pdf", "deep/slides/x.pdf", "lecture-03-notes.pdf", "teaching/hw.pdf",
                "keep/lecture-notes.pdf", "old/accepted-lecture-01-notes.pdf"):
        make_plain(root / rel, "x", pages=1)
    accepted = str(root / "teaching" / "hw.pdf").replace("\\", "/")
    rules = {"skip_folders": ["slides", str(root / "old")], "skip_name_patterns": ["lecture-*-notes.pdf", "*/teaching/*.pdf"],
             "treat_as_paper": [accepted]}
    walked = {c.path for c in scan.iter_candidates([root], rules)}
    every = {str(p).replace("\\", "/") for p in root.rglob("*.pdf")}
    assert {p for p in every if R.skips(rules, p) is None} == walked
    assert accepted in walked and len(walked) == 3                     # an accepted path beats a name pattern


def test_load_and_save_keep_object_items_and_unknown_keys(paths):
    set_rules(paths, **RULES)
    rules = R.load_rules(paths)
    assert rules == scan.load_rules(paths.rules)                       # one loader behind both
    assert R.add_rule(rules, "skip_name_patterns", "LECTURE-*-NOTES.pdf") is False      # already there, as an object
    assert R.add_rule(rules, "treat_as_not_paper", "C:/Users/me/Papers/handout.pdf") is False
    assert R.remove_rule(rules, "reconsider", "c:/users/me/papers/COVER_LETTER_GENERATION.pdf") is True
    assert R.add_rule(rules, "skip_folders", "C:/new") is True
    R.save_rules(paths, rules)
    back = read_json(paths.rules)
    assert back["a_newer_key"] == {"kept": True} and back["reconsider"] == [] and back["schema"] == 1
    assert back["skip_folders"][1] == {"path": "C:/Users/me/Papers/Old Scans", "why": "all scans"}


def test_a_producer_the_researcher_skips_is_not_a_paper(tree, paths, probes, library):
    def powerpoint(probe):
        probe.producer = "Microsoft\u00ae PowerPoint\u00ae 2019"
        return probe
    probes.override["quantum.pdf"] = powerpoint
    set_rules(paths, skip_producers=["powerpoint"])
    report = run(paths, tree)
    assert (report["new"], report["not_paper"]) == (2, 2)
    assert sorted(e.title.split()[0] for e in library()) == ["Fermentation", "Tracking"]
    probes.calls.clear()
    assert run(paths, tree)["not_paper"] == 2 and probes.calls == []


def test_a_file_accepted_by_its_hash_is_opened_a_second_time_for_its_text(root, paths, probes, library):
    note = make_plain(root / "one-pager.pdf", "A Short Workshop Note On River Otters. " + FILLER * 4, pages=2)
    set_rules(paths, treat_as_paper=[sha1_of(note)[:16]])               # the scanner takes a hash by its first digits
    report = run(paths, root)
    assert (report["new"], report["not_paper"], report["opened"]) == (1, 0, 2)
    assert probes.names() == ["one-pager.pdf", "one-pager.pdf"]
    assert [c.name_verdict for c in probes.candidates] == [None, "paper"]
    (entry,) = library()
    text = paths.entry_dir(entry.slug) / "text" / f"{entry.files[0].sha1[:12]}.pypdf.md"
    assert "River Otters" in text.read_text(encoding="utf-8") and entry.files[0].pages == 2
    probes.calls.clear()
    assert run(paths, root)["known"] == 1 and probes.calls == []


def test_a_path_the_researcher_accepted_is_read_once_whatever_its_name(root, paths, probes, library):
    paper = make_paper(root / "cover_letter_generation.pdf", **PAPERS["zebra"])     # a paper with a personal-looking name
    assert run(paths, root)["personal"] == 1 and probes.calls == []
    assert ingest_mod.forget_skipped(paths, [str(paper)])["forgotten"]
    R_rules = R.load_rules(paths)
    R.add_rule(R_rules, "treat_as_paper", str(paper).replace("\\", "/"))
    R.save_rules(paths, R_rules)
    report = run(paths, root)
    assert (report["new"], report["personal"], report["opened"]) == (1, 0, 1)
    assert [c.name_verdict for c in probes.candidates] == ["paper"]
    assert library()[0].title.startswith("Tracking Zebra")


def test_a_file_the_researcher_rejected_by_hash_is_not_ingested(root, paths, probes, library):
    paper = make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    make_paper(root / "quantum.pdf", **PAPERS["quantum"])
    set_rules(paths, treat_as_not_paper=[{"sha1": sha1_of(paper)}])
    report = run(paths, root)
    assert (report["new"], report["not_paper"]) == (1, 1) and [e.title.split()[0] for e in library()] == ["Error"]


def test_the_rules_file_must_be_readable(root, paths):
    paths.ensure()
    paths.rules.write_text("{not json", encoding="utf-8")
    with pytest.raises(BSError) as err:
        run(paths, root)
    assert err.value.code == "BAD_RULES" and not paths.ingest_lock.exists()


# ============================================================ 3. the resolver's privacy gates, end to end
class RecordingSources:
    """Source clients that know nothing and write down what they were asked."""

    def __init__(self):
        self.asked = []
        self.transport = None
        for name in ("arxiv", "openalex", "crossref"):
            setattr(self, name, SimpleNamespace(
                by_id=self._lookup(name, "id"), by_doi=self._lookup(name, "doi"),
                search=self._lookup(name, "search"), search_title=self._lookup(name, "search")))

    def _lookup(self, name, kind):
        def ask(value):
            self.asked.append((name, kind, value))
            return Lookup("not_found", source=name)
        return ask

    def searched(self):
        return [a[2] for a in self.asked if a[1] == "search"]


def test_no_own_or_draft_title_ever_reaches_a_source(root, paths, probes, library, monkeypatch):
    """The real resolver and the real kinds; only the network is replaced."""
    recording = RecordingSources()
    monkeypatch.setattr(resolve, "default_sources", lambda paths, config: recording)
    make_paper(root / "draft.pdf", authors="Ada Example, Bo Sample", **PAPERS["zebra"])
    make_paper(root / "posted.pdf", authors="A. Example and Cy Third", arxiv_stamp="2504.01234", **PAPERS["quantum"])
    make_paper(root / "theirs.pdf", authors="Dee Other, Eli Else", **PAPERS["sourdough"])
    config = Config(author=AuthorIdentity(names=["Ada Example"]))
    report = ingest(paths, [root], offline=False, config=config, sync_index=False)
    assert report["new"] == 3 and "notes" not in report

    by = {e.title.split()[0]: e for e in library()}
    assert recording.searched() == [PAPERS["sourdough"]["title"]] * 2          # OpenAlex, then arXiv: the reference only
    assert ("arxiv", "id", "2504.01234") in recording.asked                    # the posted paper: by its ID, no title
    said = " ".join(str(a[2]) for a in recording.asked)
    assert "Zebra" not in said and "Error Mitigation" not in said
    assert (by["Tracking"].kind, by["Tracking"].resolve_state) == ("draft", "skipped")
    assert (by["Error"].kind, by["Error"].resolve_state) == ("own-paper", "skipped")     # only its title was left to try
    assert (by["Fermentation"].kind, by["Fermentation"].resolve_state) == ("reference", "failed")


def test_ingest_never_calls_a_source_client_itself():
    import inspect
    source = inspect.getsource(ingest_mod)
    for call in ("search_title", ".by_id(", ".by_doi(", ".by_ids(", ".openalex.", ".crossref.", ".arxiv."):
        assert call not in source, call


# ============================================================ 4. identity: careful with a title match
def near(title, **more):
    return {**PAPERS["zebra"], "title": title, "intro": PAPERS["zebra"]["intro"] + " A different closing.", **more}


def test_a_title_95_alike_joins_the_entry(root, paths, probes, library):
    make_paper(root / "a.pdf", **PAPERS["zebra"])
    make_paper(root / "b.pdf", **near("Tracking the Zebra Migration with Low-Cost Collars"))          # 0.958
    report = run(paths, root)
    assert (report["new"], report["attached"], report["possible_duplicates"]) == (1, 1, 0)
    assert len(library()) == 1 and len(library()[0].files) == 2


def test_a_title_between_92_and_95_alike_is_its_own_entry_that_names_the_other(root, paths, probes, library):
    make_paper(root / "a.pdf", **PAPERS["zebra"])
    make_paper(root / "b.pdf", **near("Tracking Zebra Migrations with the Low-Cost Colars"))          # 0.938
    report = run(paths, root)
    assert (report["new"], report["attached"], report["possible_duplicates"]) == (2, 0, 1)
    first, second = sorted(library(), key=lambda e: e.files[0].path)
    assert second.provenance["possible_duplicate_of"] == first.id and "possible_duplicate_of" not in first.provenance
    probes.calls.clear()
    assert run(paths, root)["possible_duplicates"] == 0 and probes.calls == [] and len(library()) == 2


def test_a_different_first_author_is_a_different_work(root, paths, probes, library):
    make_paper(root / "a.pdf", **PAPERS["zebra"])
    make_paper(root / "b.pdf", **near(PAPERS["zebra"]["title"], authors="Dee Other, Eli Else"))
    assert run(paths, root)["new"] == 2 and len(library()) == 2


def test_a_path_whose_new_bytes_are_another_work_by_title_gets_its_own_entry(root, paths, probes, library):
    target = make_paper(root / "download.pdf", **PAPERS["zebra"])
    run(paths, root)
    make_paper(target, **PAPERS["sourdough"])                            # no IDs at all: only the title says so
    report = run(paths, root)
    assert (report["new"], report["attached"], report["superseded"]) == (1, 0, 1)
    by = {e.title.split()[0]: e for e in library()}
    assert by["Tracking"].files[0].missing is True and by["Fermentation"].files[0].missing is False
    assert by["Tracking"].files[0].path == by["Fermentation"].files[0].path


def test_a_retitled_draft_saved_in_place_stays_one_entry(root, paths, probes, library):
    target = make_paper(root / "my draft.pdf", **PAPERS["zebra"])
    run(paths, root)
    make_paper(target, **near("Tracking Zebra Migration with Cheap Satellite Collars"))               # 76 alike
    report = run(paths, root)
    assert (report["new"], report["attached"]) == (0, 1)
    (entry,) = library()
    assert [f.missing for f in entry.files] == [True, False]


def test_an_arxiv_id_that_two_entries_now_share_merges_them_and_keeps_identity_in_step(cli, root, paths, probes,
                                                                                         library, monkeypatch):
    doi = "10.5555/zebra.2025"
    cli("add", "arXiv:2501.01234", "--as", "lead", "--offline", "--no-index")            # entry A: the arXiv ID only
    make_paper(root / "a-published.pdf", doi=doi, **PAPERS["zebra"])
    assert run(paths, root)["new"] == 1                                                  # entry B: the DOI only
    lead = next(e for e in library() if e.ids.arxiv)
    paper = next(e for e in library() if e.ids.doi)

    removed = []
    real_remove = IdentityIndex.remove
    monkeypatch.setattr(IdentityIndex, "remove", lambda self, eid: (removed.append(eid), real_remove(self, eid))[1])
    make_paper(root / "b-both.pdf", doi=doi, arxiv_stamp="2501.01234", **near(PAPERS["zebra"]["title"]))
    make_paper(root / "c-preprint.pdf", arxiv_stamp="2501.01234v1",
               **near("An Earlier Preprint Under Quite Another Name", intro="Other text entirely. " * 20))
    report = run(paths, root)
    assert (report["new"], report["attached"], report["merged"]) == (0, 2, 1)
    (entry,) = library()
    assert entry.id == paper.id and (entry.ids.doi, entry.ids.arxiv) == (doi, "2501.01234") and len(entry.files) == 3
    assert lead.id in removed and Store(paths).get_raw(lead.id).merged_into == paper.id
    assert IdentityIndex(Store(paths)).find(Ids(arxiv="2501.01234")).entry_id == paper.id
    assert entry.provenance["ids.arxiv"] == "pdf-page-1"


def test_a_doi_another_entry_holds_is_not_copied_from_page_one(root, paths, probes, library):
    """A DOI on page 1 may be a cited paper's: it never merges two entries, it only leaves a note."""
    make_paper(root / "a.pdf", doi="10.5555/zebra.2025", **PAPERS["zebra"])
    target = make_paper(root / "b.pdf", **PAPERS["quantum"])
    run(paths, root)
    zebra, quantum = sorted(library(), key=lambda e: e.files[0].path)
    make_paper(target, doi="10.5555/zebra.2025", **{**PAPERS["quantum"], "intro": PAPERS["quantum"]["intro"] + " More."})
    report = run(paths, root)
    assert (report["attached"], report["merged"]) == (1, 0)
    quantum = Store(paths).get(quantum.id)
    assert quantum.ids.doi is None and quantum.provenance["possible_duplicate_of"] == zebra.id and len(library()) == 2


# ============================================================ 5. the quarantine guess, from facts
def test_the_guess_reads_the_probe_not_the_wording_of_its_reasons(root, paths, library):
    """The real scanner on three kinds of unsure file, then the same probes with their reasons blanked."""
    refs = "\nReferences\n[1] A. Author and B. Writer. A cited work. In Proceedings, 2020.\n"
    chapter = make_plain(root / "chapter.pdf", "Chapter seven of the handbook. " + FILLER * 3 + refs, pages=5)
    proposal = make_paper(root / "proposal.pdf", title="A Proposal With An Abstract And No Reference List",
                          abstract="We propose to study river otters for a season. " * 5,
                          intro="Otters are interesting. " * 20, references=False)
    cover = make_plain(root / "front-page.pdf", "Volume 12", pages=5)
    expected = {chapter: "paper", proposal: "not-paper", cover: "unsure"}
    for path, guess in expected.items():
        probe = scan.probe_pdf(path)
        assert probe.verdict == "unsure", (path.name, probe.reasons)
        assert _guess(probe) == guess, path.name
        probe.reasons = ["worded some other way entirely"]
        assert _guess(probe) == guess, path.name
    report = run(paths, root)
    assert report["unsure"] == 3 and library() == []
    assert {os.path.basename(q["path"]): q["guess"] for q in read_jsonl(paths.quarantine)} == {
        "chapter.pdf": "paper", "proposal.pdf": "not-paper", "front-page.pdf": "unsure"}


def test_the_guess_from_flags_and_ids():
    def probe(**kw):
        return Probe(path="C:/x.pdf", sha1="a" * 40, size=1, mtime_ns=1, n_pages=6, verdict="unsure", **kw)
    long_page = "word " * 80
    assert _guess(probe(flags=[scan.FLAG_NO_TEXT_LAYER], pages=["", ""])) == "unsure"
    assert _guess(probe(ids=Ids(arxiv="2401.01234"), pages=[long_page, long_page, long_page])) == "paper"
    assert _guess(probe(pages=None)) == "unsure"
    assert _guess(probe(pages=[long_page, "Abstract " + long_page, long_page])) == "not-paper"
    assert _guess(probe(pages=[long_page, long_page, "\nReferences\n[1] x"])) == "paper"
    personal = probe(pages=None)
    personal.verdict = "personal"
    assert _guess(personal) == "personal"


# ============================================================ 6. the index: progress, and a missing model
def test_progress_reaches_the_index_sync(root, paths, probes):
    make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    said = []
    report = ingest(paths, [root], config=Config(), progress=said.append)
    assert report["index"]["added"] == 1 and "warnings" not in report["index"]
    assert "building the search index" in said and any(m.startswith("index: 1 entries written") for m in said)


@pytest.fixture
def no_model(monkeypatch):
    def missing(self, progress=None, *, dry_run=False):
        raise BSError("The embedding model BAAI/bge-small-en-v1.5 is not on this machine.",
                      "Run `brutal-scholar models pull` (about 67 MB, once).", code="MODEL_MISSING")
    monkeypatch.setattr(Index, "sync", missing)


def test_ingest_succeeds_without_the_embedding_model(cli, tree, paths, probes, library, no_model):
    code, out = cli("ingest", tree, "--offline")
    assert code == 0, out
    assert out["data"]["new"] == 3 and out["data"]["index"] == {"skipped": "MODEL_MISSING"}
    assert any("models pull" in w and "index sync" in w for w in out["warnings"])
    assert len(library()) == 3                                           # the plain files are written
    code, out = cli("ingest", tree, "--offline")
    assert code == 0 and out["data"]["known"] == 3 and out["data"]["index"] == {"skipped": "MODEL_MISSING"}


def test_add_and_answer_succeed_without_the_embedding_model(cli, tree, paths, probes, library, no_model):
    code, out = cli("add", "Attention is all you need", "--offline")
    assert code == 0 and out["data"]["added"] is True and out["data"]["index"] == {"skipped": "MODEL_MISSING"}
    assert any("models pull" in w for w in out["warnings"])
    cli("ingest", tree, "--offline", "--no-index")
    code, out = cli("quarantine", "answer", "1", "--as", "paper", "--offline")
    assert code == 0 and out["data"]["items"][0]["ingested"] is True
    assert out["data"]["index"] == {"skipped": "MODEL_MISSING"} and any("models pull" in w for w in out["warnings"])


def test_another_index_error_is_still_an_error(cli, tree, probes, monkeypatch):
    def broken(self, progress=None, *, dry_run=False):
        raise BSError("The embedding model could not be loaded.", "pull it again", code="MODEL_BROKEN")
    monkeypatch.setattr(Index, "sync", broken)
    code, out = cli("ingest", tree, "--offline")
    assert code == 1 and out["error"]["code"] == "MODEL_BROKEN"


def test_index_warnings_become_warnings_of_the_command(cli, tree, probes, monkeypatch):
    from brutal_scholar.model import SyncReport
    monkeypatch.setattr(Index, "sync", lambda self, progress=None, dry_run=False: SyncReport(
        added=3, warnings=["The index was not compacted (PermissionError)."]))
    code, out = cli("ingest", tree, "--offline")
    assert code == 0 and "The index was not compacted (PermissionError)." in out["warnings"]
    assert out["data"]["index"]["added"] == 3 and "warnings" not in out["data"]["index"]


# ============================================================ 9. arXiv's own text, with --deep-text
@dataclass
class FakeResponse:
    status: int = 200
    headers: dict = field(default_factory=lambda: {"Content-Type": "text/html; charset=utf-8"})
    body: bytes = b""
    url: str = ""
    from_cache: bool = False


class FakeTransport:
    def __init__(self, status=200, body=ARXIV_HTML):
        self.status, self.body, self.calls = status, body, []

    def get(self, url, *, accept="application/json", purpose=""):
        self.calls.append(url)
        return FakeResponse(status=self.status, body=self.body, url=url)


@pytest.fixture
def online(monkeypatch):
    """Sources whose transport is a fake, and a resolver that confirms nothing (the fetch is what is tested)."""
    transport = FakeTransport()
    made = []

    def default_sources(paths, config):
        made.append(1)
        return SimpleNamespace(transport=transport)
    monkeypatch.setattr(resolve, "default_sources", default_sources)
    monkeypatch.setattr(resolve, "resolve", lambda entry, **kw: Resolved(state="deferred"))
    return SimpleNamespace(transport=transport, made=made)


def _arxiv_text(paths, entry):
    return paths.entry_dir(entry.slug) / "text" / f"{entry.files[0].sha1[:12]}.arxiv-html.md"


def test_deep_text_stores_the_arxiv_html_of_the_exact_version(root, paths, probes, library, online):
    make_paper(root / "preprint.pdf", arxiv_stamp="2403.01234v2", **PAPERS["zebra"])
    make_paper(root / "no-version.pdf", arxiv_stamp="2403.05678", **PAPERS["quantum"])
    make_paper(root / "not-arxiv.pdf", **PAPERS["sourdough"])
    report = ingest(paths, [root], offline=False, config=Config(), sync_index=False, deep_text=True)
    assert (report["new"], report["deep_text"]) == (3, 1)
    assert online.transport.calls == ["https://arxiv.org/html/2403.01234v2"] and online.made == [1]
    entry = next(e for e in library() if e.ids.arxiv == "2403.01234")
    stored = _arxiv_text(paths, entry).read_text(encoding="utf-8")
    assert stored.startswith("# Sparse Memory Stores for Retrieval-Augmented Generation")
    store = Store(paths)
    assert store.best_text(entry.id).parser == "arxiv-html"              # the better text, for reading
    # The index still embeds the pypdf front: the measured recipe is untouched.
    assert Index(paths, store)._text_for(entry) == store.text_for(entry.id, "pypdf").markdown

    again = ingest(paths, [root], offline=False, config=Config(), sync_index=False, deep_text=True)
    assert again["deep_text"] == 0 and len(online.transport.calls) == 1   # already there: not asked again


def test_deep_text_is_off_by_default_and_never_runs_offline(cli, root, paths, probes, library, online):
    make_paper(root / "preprint.pdf", arxiv_stamp="2403.01234v2", **PAPERS["zebra"])
    assert ingest(paths, [root], offline=False, config=Config(), sync_index=False)["deep_text"] == 0
    assert online.transport.calls == []
    (entry,) = library()
    code, out = cli("ingest", root, "--deep-text", "--offline", "--no-index")
    assert code == 0 and out["data"]["deep_text"] == 0 and online.transport.calls == []
    assert any("--deep-text needs the network" in w for w in out["warnings"])

    # A later run with the flag fetches for a file settled earlier, without opening the PDF again.
    probes.calls.clear()
    code, out = cli("ingest", root, "--deep-text", "--no-index")
    assert code == 0 and out["data"]["deep_text"] == 1 and probes.calls == []
    assert _arxiv_text(paths, entry).is_file()


def test_deep_text_keeps_the_pypdf_text_when_arxiv_has_no_html(root, paths, probes, library, online):
    online.transport.status, online.transport.body = 404, b"<html><body>No HTML for this paper</body></html>"
    make_paper(root / "preprint.pdf", arxiv_stamp="2403.01234v2", **PAPERS["zebra"])
    report = ingest(paths, [root], offline=False, config=Config(), sync_index=False, deep_text=True)
    (entry,) = library()
    assert report["deep_text"] == 0 and len(online.transport.calls) == 1 and not _arxiv_text(paths, entry).exists()
    assert Store(paths).best_text(entry.id).parser == "pypdf"


def test_deep_text_never_fetches_for_a_draft(root, paths, probes, library, online):
    """A draft with an arXiv-looking stamp is still a draft: nothing about it is asked of anyone."""
    from brutal_scholar import kinds
    make_paper(root / "preprint.pdf", arxiv_stamp="2403.01234v2", **PAPERS["zebra"])
    with pytest.MonkeyPatch.context() as m:
        m.setattr(kinds, "decide_kind", lambda authors, **kw: ("draft", True))
        report = ingest(paths, [root], offline=False, config=Config(), sync_index=False, deep_text=True)
    assert report["new"] == 1 and report["deep_text"] == 0 and online.transport.calls == [] and online.made == []
