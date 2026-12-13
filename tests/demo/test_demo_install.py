"""`brutal-scholar demo install`: the records, the config, the papers, reruns and refusals."""
import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from demokit import replay_for, snapshot
from helpers.pdfgen import make_plain

PROJECT_KEYS = {"id", "title", "stage", "venues", "deadline", "folders", "drafts", "ideas", "team", "pin",
                "waiting_on_me", "blockers", "created", "updated"}
EXPERIMENT_KEYS = {"id", "project", "title", "supports", "status", "depends_on", "compute", "storage_gb",
                   "start", "end", "results"}


def _records(folder: Path, sub: str) -> dict:
    from brutal_scholar.records import read_record
    return {p.relative_to(folder).as_posix(): read_record(p) for p in sorted((folder / sub).rglob("*.md"))}


def test_demo_on_an_empty_data_folder(install, no_network):
    """--no-fetch into a new folder: every record, the config, no request, no pointer."""
    from brutal_scholar.paths import pointer_file
    code, out, folder = install("--no-fetch")
    assert code == 0, out
    rec = out["data"]["records"]
    assert (rec["projects"], rec["experiments"], rec["teams"], rec["people"], rec["inbox"], rec["watch_list"]) \
        == (2, 5, 1, 2, 2, 2)
    assert len(list((folder / "projects").glob("*/project.md"))) == 2
    assert len(list((folder / "experiments").glob("exp-*.md"))) == 5
    assert len(list((folder / "inbox").glob("*.md"))) == 2
    config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    assert config["paper_folders"] == [str(folder / "papers-demo").replace("\\", "/")]
    assert config["author"]["names"] == ["Riley Example"]
    assert (folder / "state" / "demo.json").is_file()
    assert out["data"]["papers"]["in_manifest"] == 21 and "skipped" in out["data"]["papers"]
    assert out["data"]["library"]["entries"] == 0
    assert not pointer_file().exists() and out["data"]["pointer"]["changed"] is False
    assert any("without --no-fetch" in s for s in out["data"]["next_steps"])


def test_projects_and_experiments_have_the_fields_the_board_reads(install, no_network):
    code, out, folder = install("--no-fetch")
    projects = _records(folder, "projects")
    assert set(projects) == {"projects/rag-faithfulness/project.md", "projects/lora-budget/project.md"}
    stages = {}
    for path, (meta, body) in projects.items():
        assert PROJECT_KEYS <= set(meta), path
        assert meta["id"] == path.split("/")[1]
        stages[meta["id"]] = meta["stage"]
        assert isinstance(meta["deadline"], str) and date.fromisoformat(meta["deadline"]) > date.today()
        for v in meta["venues"]:
            assert set(v) == {"key", "year", "track"} and isinstance(v["year"], int)
        assert meta["team"] == "faithful-rag" and body.strip()
    assert stages == {"rag-faithfulness": "writing", "lora-budget": "experiments"}
    writing = projects["projects/rag-faithfulness/project.md"][0]
    assert 19 <= (date.fromisoformat(writing["deadline"]) - date.today()).days <= 23   # about three weeks out
    assert writing["drafts"] == [str(folder / "papers-demo/drafts/faithfulness-draft.pdf").replace("\\", "/")]

    experiments = _records(folder, "experiments")
    ids = {meta["id"] for meta, _ in experiments.values()}
    assert {Path(p).stem for p in experiments} == ids
    for path, (meta, _) in experiments.items():
        assert EXPERIMENT_KEYS <= set(meta), path
        assert meta["project"] in stages
        assert set(meta["depends_on"]) <= ids
        assert set(meta["compute"]) == {"gpu_type", "gpu_count", "hours", "memory_gb"}
        assert isinstance(meta["start"], str) and isinstance(meta["end"], str)
    assert [m["status"] for m, _ in experiments.values()].count("ready") == 1
    assert any(m["depends_on"] for m, _ in experiments.values())
    assert any((m["compute"]["gpu_count"] or 0) > 0 for m, _ in experiments.values())
    assert {m["project"] for m, _ in experiments.values()} == set(stages)


def test_the_team_its_people_and_the_watch_list(install, no_network):
    code, out, folder = install("--no-fetch")
    teams = _records(folder, "collab/teams")
    people = _records(folder, "collab/people")
    (team, _), = teams.values()
    assert set(team) == {"id", "name", "projects", "people"}
    assert set(team["projects"]) == {"rag-faithfulness", "lora-budget"}
    assert {f"collab/people/{slug}.md" for slug in team["people"]} == set(people)
    for meta, _ in people.values():
        assert set(meta) == {"email", "name", "teams"}
        assert meta["email"].endswith("@example.org") and meta["teams"] == [team["id"]]
    watch = json.loads((folder / "venues" / "watch.json").read_text(encoding="utf-8"))
    assert watch["schema"] == 1
    keys = {"key", "year", "title", "dates", "timezone", "link", "sources", "updated"}
    for v in watch["venues"]:
        assert set(v) == keys
        assert set(v["dates"]) == {"abstract", "paper"}
        assert v["key"] in ("acl", "icml") and v["timezone"] == "AoE"      # ccfddl ids, so `venue show` works
        for name, day in v["dates"].items():
            date.fromisoformat(day)
            assert v["sources"][name] == "demo, not real"
    target = _records(folder, "projects")["projects/rag-faithfulness/project.md"][0]
    acl = next(v for v in watch["venues"] if v["key"] == target["venues"][0]["key"])
    assert acl["dates"]["paper"] == target["deadline"] and acl["year"] == target["venues"][0]["year"]


def test_two_seeds_wait_in_the_inbox(install, no_network):
    code, out, folder = install("--no-fetch")
    seeds = _records(folder, "inbox")
    assert len(seeds) == 2 and sorted(out["data"]["seeds"]) == sorted(seeds)
    for path, (meta, body) in seeds.items():
        assert re.fullmatch(r"inbox/\d{8}-\d{6}-[0-9a-f]{4}\.md", path)
        assert set(meta) == {"captured", "via"} and meta["via"] == "shortcut"
        captured = datetime.fromisoformat(meta["captured"])
        assert Path(path).name.startswith(captured.strftime("%Y%m%d-%H%M%S"))
        assert body.strip()
    bodies = " ".join(body for _, body in seeds.values())
    assert "laura" in bodies                                  # the dictated seed with a jargon error
    assert "Hypothesis" in bodies                             # the crisp one


def test_install_with_fetch_gives_the_library_and_the_draft(install, replay, manifest):
    from brutal_scholar.store import Store
    from brutal_scholar.paths import DataPaths
    code, out, folder = install()
    assert code == 0, out
    data = out["data"]
    assert data["papers"]["fetched"] == 21 and data["papers"]["failed"] == []
    assert sorted(r["url"] for r in replay.requests) == sorted(p["pdf"] for p in manifest["papers"])
    assert all(r["accept"] == "application/pdf" for r in replay.requests)
    lib = data["library"]
    assert (lib["entries"], lib["references"], lib["drafts"]) == (21, 20, 1)
    assert lib["draft"]["kind"] == "draft" and lib["draft"]["path"].endswith("papers-demo/drafts/faithfulness-draft.pdf")
    assert lib["index"] and "skipped" not in lib["index"]
    entries = list(Store(DataPaths(folder)).iter_entries())
    assert len(entries) == 21
    by_arxiv = {e.ids.arxiv: e for e in entries}
    for p in manifest["papers"]:
        e = by_arxiv[p["arxiv"]]
        assert e.title == p["title"] and e.year == p["year"] and e.oa.license == p["licence"]
        assert e.kind == ("draft" if p["role"] == "draft" else "reference")
        assert e.provenance["title"] == "demo-manifest"
    assert by_arxiv[manifest["draft"]].kind_confirmed is True
    for p in manifest["papers"]:
        assert (folder / "papers-demo" / p["file"]).read_bytes()[:5] == b"%PDF-"


def _slug_for(paper: dict) -> str:
    """The folder name the manifest's record (arXiv's) gives."""
    from brutal_scholar.model import Author, Entry
    from brutal_scholar.store import slugify
    return slugify(Entry(title=paper["title"], authors=[Author(name=n) for n in paper["authors"]],
                         year=paper["year"]))


def _folders(folder: Path) -> list[str]:
    return sorted(p.name for p in (folder / "library").iterdir())


def test_each_folder_is_named_from_the_manifest(install, replay, manifest):
    """A folder is named once, when its entry is made: from arXiv's title, authors and year, not page 1."""
    from brutal_scholar.paths import DataPaths
    from brutal_scholar.store import Store
    code, out, folder = install()
    assert code == 0, out
    by_arxiv = {e.ids.arxiv: e for e in Store(DataPaths(folder)).iter_entries()}
    assert {p["arxiv"]: by_arxiv[p["arxiv"]].slug for p in manifest["papers"]} == \
        {p["arxiv"]: _slug_for(p) for p in manifest["papers"]}
    assert _folders(folder) == sorted(_slug_for(p) for p in manifest["papers"])
    assert by_arxiv["2310.11511"].slug == "2023-asai-self-rag-learning-to-retrieve"
    assert by_arxiv["2502.00987"].slug == "2025-albert-randlora-full-rank-parameter"
    assert by_arxiv["2106.11517"].slug == "2021-siriwardhana-fine-tune-the-entire-rag"


def test_a_page_one_that_reads_badly_does_not_name_the_folder(install, replay, monkeypatch, manifest):
    """As page 1 of the real Self-RAG PDF once read: capitals only, and the title lines taken for authors."""
    from brutal_scholar import scan
    real = scan.probe_pdf
    self_rag = next(p for p in manifest["papers"] if p["arxiv"] == "2310.11511")

    def probe_pdf(path, candidate=None):
        probe = real(path, candidate)
        if str(path).replace("\\", "/").endswith(self_rag["file"]):
            probe.title, probe.title_source, probe.meta_title = ": L , G -R", "pdf-largest-font", ""
            probe.author_lines = ["Preprint.", "SELF-RAG: LEARNING TO RETRIEVE, GENERATE, AND",
                                  "CRITIQUE THROUGH SELF-REFLECTION", "Akari Asai, Zeqiu Wu"]
        return probe
    monkeypatch.setattr(scan, "probe_pdf", probe_pdf)
    code, out, folder = install()
    assert code == 0, out
    assert (folder / "library" / "2023-asai-self-rag-learning-to-retrieve" / "entry.md").is_file()
    assert _folders(folder) == sorted(_slug_for(p) for p in manifest["papers"])


def test_folders_an_older_install_named_keep_their_names(install, tiny_pdfs, monkeypatch, manifest):
    """No migration: a rerun names only the entries it makes. (An older install named folders from page 1.)"""
    from brutal_scholar import demo
    late = manifest["papers"][2]
    first = replay_for(tiny_pdfs, override={late["pdf"]: (404, "text/html", b"not found")})
    named_by_manifest = demo._manifest_prefill
    monkeypatch.setattr(demo, "make_transport", lambda paths, config: first)
    monkeypatch.setattr(demo, "_manifest_prefill", lambda folder, papers: None)
    code, out, folder = install()
    assert code == 0 and out["data"]["library"]["entries"] == 20
    older = _folders(folder)
    assert _slug_for(manifest["papers"][0]) not in older                  # page 1 has no year

    monkeypatch.setattr(demo, "make_transport", lambda paths, config: replay_for(tiny_pdfs))
    monkeypatch.setattr(demo, "_manifest_prefill", named_by_manifest)
    code, out, _ = install()
    assert code == 0 and out["data"]["library"]["entries"] == 21
    assert _folders(folder) == sorted(older + [_slug_for(late)])


def test_a_second_install_changes_nothing(install, replay):
    code, first, folder = install()
    assert code == 0
    sent = len(replay.requests)
    before = snapshot(folder)
    code, second, _ = install()
    assert code == 0 and second["data"]["rerun"] is True
    assert len(replay.requests) == sent                       # nothing fetched again
    assert second["data"]["records"]["written"] == 0 and second["data"]["records"]["kept"] == 13
    assert second["data"]["papers"]["already_there"] == 21
    assert second["data"]["library"]["ingest"] is None and second["data"]["library"]["entries"] == 21
    assert snapshot(folder) == before


def test_records_only_first_then_the_papers(install, replay):
    code, out, folder = install("--no-fetch")
    assert code == 0 and not replay.requests
    (folder / "projects" / "lora-budget" / "project.md").write_text("---\nid: lora-budget\nstage: paused\n---\n",
                                                                   encoding="utf-8")
    code, out, _ = install()
    assert code == 0 and out["data"]["library"]["entries"] == 21
    assert "stage: paused" in (folder / "projects" / "lora-budget" / "project.md").read_text(encoding="utf-8")


def test_a_failed_download_is_reported_and_the_rest_ingested(install, tiny_pdfs, manifest, monkeypatch):
    from brutal_scholar import demo
    url = manifest["papers"][3]["pdf"]
    broken = replay_for(tiny_pdfs, override={url: (200, "text/html", b"<html>verifying your browser</html>")})
    monkeypatch.setattr(demo, "make_transport", lambda paths, config: broken)
    code, out, folder = install()
    assert code == 0
    assert [f["arxiv"] for f in out["data"]["papers"]["failed"]] == [url.rsplit("/", 1)[1]]
    assert out["data"]["library"]["entries"] == 20
    assert any("could not be fetched" in w for w in out["warnings"])
    fixed = replay_for(tiny_pdfs)
    monkeypatch.setattr(demo, "make_transport", lambda paths, config: fixed)
    code, out, _ = install()
    assert [r["url"] for r in fixed.requests] == [url]       # only the missing one
    assert out["data"]["library"]["entries"] == 21


def _misread(monkeypatch, name: str, verdict: str):
    """The real probe, except that one file reads as `verdict` (as a real arXiv paper did: "personal")."""
    from brutal_scholar import scan
    real = scan.probe_pdf

    def probe_pdf(path, candidate=None):
        probe = real(path, candidate)
        if str(path).replace("\\", "/").endswith(name):
            probe.verdict, probe.reasons = verdict, ["pinned by the test"]
        return probe
    monkeypatch.setattr(scan, "probe_pdf", probe_pdf)


@pytest.mark.parametrize("verdict", ["unsure", "personal", "not-paper"])
def test_a_demo_paper_the_scanner_misreads_is_still_ingested(install, replay, monkeypatch, manifest, verdict):
    _misread(monkeypatch, manifest["papers"][0]["file"], verdict)
    code, out, folder = install()
    assert code == 0
    assert out["data"]["library"]["entries"] == 21
    assert _folders(folder) == sorted(_slug_for(p) for p in manifest["papers"])
    assert not (folder / "state" / "skip-list.jsonl").exists() or \
        manifest["papers"][0]["file"] not in (folder / "state" / "skip-list.jsonl").read_text(encoding="utf-8")


def test_a_demo_paper_answered_from_the_quarantine_is_named_from_the_manifest(install, replay, monkeypatch,
                                                                              manifest):
    """Without its treat_as_paper rule, an unsure demo paper waits in the quarantine; the demo answers it."""
    from brutal_scholar import rules as rules_mod
    paper = manifest["papers"][0]
    real_add = rules_mod.add_rule
    monkeypatch.setattr(rules_mod, "add_rule", lambda rules, key, value: False if key == "treat_as_paper"
                        and value.replace("\\", "/").endswith(paper["file"]) else real_add(rules, key, value))
    _misread(monkeypatch, paper["file"], "unsure")
    code, out, folder = install()
    assert code == 0 and out["data"]["library"]["quarantine_answered"] == 1
    assert _folders(folder) == sorted(_slug_for(p) for p in manifest["papers"])


def test_a_demo_paper_skipped_by_an_earlier_run_is_looked_at_again(install, replay, monkeypatch, manifest):
    from brutal_scholar.fsutil import append_jsonl
    code, out, folder = install("--no-fetch")
    name = manifest["papers"][0]["file"]
    path = str(folder / "papers-demo" / name).replace("\\", "/")
    append_jsonl(folder / "state" / "skip-list.jsonl",
                 {"path": path, "reason": "page 1 reads like a personal document", "at": "2026-12-01T00:00:00+00:00"})
    _misread(monkeypatch, name, "personal")
    code, out, _ = install()
    assert code == 0
    assert out["data"]["library"]["taken_off_skip_list"] == 1
    assert out["data"]["library"]["entries"] == 21


def test_a_folder_that_is_not_empty_and_not_a_demo_is_refused(install, tmp_path, no_network):
    folder = tmp_path / "mine"
    make_plain(folder / "notes.pdf", "My own notes.")
    before = snapshot(folder)
    code, out, _ = install("--no-fetch", folder=folder)
    assert code == 2 and out["error"]["code"] == "DEMO_FOLDER_NOT_EMPTY" and out["error"]["fix"]
    assert snapshot(folder) == before


def test_a_folder_inside_a_git_repository_is_refused(install, tmp_path, no_network):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    code, out, folder = install("--no-fetch", folder=tmp_path / "repo" / "demo")
    assert code == 2 and out["error"]["code"] == "DATA_DIR_IN_REPO"
    assert not folder.exists()


def test_the_pointer_changes_only_when_asked(install, cli, tmp_path, no_network):
    from brutal_scholar.fsutil import read_json
    from brutal_scholar.paths import pointer_file, write_pointer
    real = tmp_path / "real-data"
    real.mkdir()
    write_pointer(real)
    code, out, folder = install("--no-fetch")
    assert code == 0 and read_json(pointer_file())["data_dir"] == str(real.resolve()).replace("\\", "/")
    assert out["data"]["pointer"]["points_at_demo"] is False
    assert any("config init --data-dir" in s for s in out["data"]["next_steps"])

    code, out, _ = install("--no-fetch", "--data-dir", str(tmp_path / "elsewhere"))
    assert code == 2 and out["error"]["code"] == "USAGE"

    code, out, _ = install("--no-fetch", "--data-dir", str(folder))
    assert code == 0 and out["data"]["pointer"]["points_at_demo"] is True
    assert read_json(pointer_file())["data_dir"] == str(folder.resolve()).replace("\\", "/")
    assert any("switch back" in s.lower() for s in out["data"]["next_steps"])


def test_the_command_names_a_missing_source(cli, tmp_path):
    code, out = cli("demo", "install", str(tmp_path / "d"), "--source", str(tmp_path / "nope"), data=False)
    assert code == 2 and out["error"]["code"] == "DEMO_SOURCE_MISSING" and "--source" in out["error"]["fix"]
