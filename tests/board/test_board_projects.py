"""project new | list | show | set | link."""
import pytest

from brutal_scholar import projects
from brutal_scholar.records import read_record


def test_projects_on_an_empty_data_folder(bs, data_dir):
    assert bs("project", "list") == {"today": "2026-12-13", "total": 0, "projects": []}
    code, err = bs.fail("project", "show", "nothing-here")
    assert code == 1 and err["code"] == "NOT_FOUND" and "project new" in err["fix"]
    assert not (data_dir / "projects").exists()


def test_a_new_project_round_trips_through_show(bs, paths, tmp_path):
    folder = tmp_path / "paper src"
    folder.mkdir()
    made = bs("project", "new", "sparse-routing", "--title", "Sparse  routing", "--venue", "ICLR:2027:main",
              "--venue", "icml:2027", "--deadline", "2027-01-20", "--team", "lab-a", "--folder", folder,
              "--stage", "writing")["project"]
    assert made["id"] == "sparse-routing" and made["title"] == "Sparse routing" and made["stage"] == "writing"
    assert made["venues"] == [{"key": "iclr", "year": 2027, "track": "main"}, {"key": "icml", "year": 2027, "track": None}]
    assert made["deadline"] == "2027-01-20" and made["team"] == "lab-a" and made["pin"] is None
    assert made["folders"] == [str(folder.resolve()).replace("\\", "/")]
    assert made["created"] == made["updated"] == "2026-12-13"
    meta, body = read_record(paths.projects / "sparse-routing" / "project.md")
    assert meta["deadline"] == "2027-01-20" and body == ""
    shown = bs("project", "show", "sparse-routing")
    assert shown["project"]["notes"] == "" and shown["next_deadline"]["date"] == "2027-01-20"
    assert shown["entries"] == {"total": 0, "items": []} and shown["experiments"] == [] and shown["drafts"] == []
    listed = bs("project", "list")
    assert listed["total"] == 1 and listed["projects"][0]["next_deadline"]["days"] == 38


@pytest.mark.parametrize("slug", ["../x", "a/b", "a\\b", "My Paper", "-lead", "UPPER", "x" * 41, "", "con.d\n"])
def test_a_slug_that_is_not_a_folder_name_is_refused(bs, data_dir, slug):
    code, err = bs.fail("project", "new", slug, "--title", "T")
    assert code == 2 and err["code"] == "USAGE"
    assert not (data_dir / "projects").exists() and not (data_dir / "x").exists()


@pytest.mark.parametrize("action", [("show",), ("set", "--stage", "writing"), ("link", "--idea", "idea-0001")])
@pytest.mark.parametrize("slug", ["../x", "a/b", "..\\projects\\p"])
def test_every_action_checks_the_slug_before_any_path(bs, data_dir, slug, action):
    bs("project", "new", "p", "--title", "T")
    code, err = bs.fail("project", action[0], slug, *action[1:])
    assert code == 2 and err["code"] == "USAGE"


def test_a_duplicate_project_and_a_bad_date_are_usage_errors(bs):
    bs("project", "new", "p", "--title", "T")
    assert bs.fail("project", "new", "p", "--title", "Again")[0] == 2
    assert bs.fail("project", "new", "q", "--title", "T", "--deadline", "13/12/2026")[0] == 2
    assert bs.fail("project", "new", "q", "--title", "T", "--venue", "iclr:27")[0] == 2
    assert bs.fail("project", "new", "q", "--title", " ")[0] == 2


def test_set_changes_stage_deadline_pin_waiting_and_blockers(bs):
    bs("project", "new", "p", "--title", "T", "--deadline", "2027-01-20")
    out = bs("project", "set", "p", "--stage", "experiments", "--pin", "2", "--wait", "Reply to Ana",
             "--wait", "Approve figures", "--block", "Quota")
    p = out["project"]
    assert p["stage"] == "experiments" and p["pin"] == 2
    assert p["waiting_on_me"] == ["Reply to Ana", "Approve figures"] and p["blockers"] == ["Quota"]
    p = bs("project", "set", "p", "--unwait", "reply to  ana", "--unblock", "1", "--deadline", "none",
           "--pin", "none")["project"]
    assert p["waiting_on_me"] == ["Approve figures"] and p["blockers"] == [] and p["deadline"] is None
    assert p["pin"] is None
    p = bs("project", "set", "p", "--wait", "Approve figures")["project"]       # no duplicate
    assert p["waiting_on_me"] == ["Approve figures"]
    code, err = bs.fail("project", "set", "p", "--unwait", "nothing like it")
    assert code == 2 and "Approve figures" in err["fix"]
    assert bs.fail("project", "set", "p")[0] == 2
    assert bs.fail("project", "set", "p", "--pin", "first")[0] == 2


def test_set_keeps_the_notes_and_unknown_fields(bs, paths):
    bs("project", "new", "p", "--title", "T")
    f = paths.projects / "p" / "project.md"
    f.write_text(f.read_text(encoding="utf-8").replace("---\n", "---\nfuture_field: 7\n", 1) + "\nMy notes.\n",
                 encoding="utf-8")
    bs("project", "set", "p", "--stage", "writing")
    meta, body = read_record(f)
    assert meta["future_field"] == 7 and meta["stage"] == "writing" and body == "My notes.\n"


def test_link_an_entry_adds_the_project_to_the_entry(bs, paths):
    from brutal_scholar.model import Entry
    from brutal_scholar.store import Store
    paths.ensure()
    entry = Store(paths).create(Entry(title="Zebra collars"))
    bs("project", "new", "p", "--title", "T")
    out = bs("project", "link", "p", "--entry", entry.id)
    assert out["linked"]["kind"] == "entry" and "p" in out["linked"]["entry"]["projects"]
    assert "p" in Store(paths).get(entry.id).projects
    shown = bs("project", "show", "p")
    assert shown["entries"]["total"] == 1 and shown["entries"]["items"][0]["id"] == entry.id
    assert bs.fail("project", "link", "p", "--entry", "e-missing")[0] == 1


def test_link_an_idea_a_draft_and_a_folder(bs, paths, tmp_path):
    bs("project", "new", "p", "--title", "T")
    out = bs("project", "link", "p", "--idea", "IDEA-42")
    assert out["linked"] == {"kind": "idea", "idea": "idea-0042"}
    assert any("ideas/idea-0042" in w for w in bs.warnings)
    draft = tmp_path / "Main Draft v3.pdf"
    draft.write_bytes(b"%PDF")
    out = bs("project", "link", "p", "--draft", draft)
    assert out["linked"]["review_key"] == "main-draft-v3-pdf"
    out = bs("project", "link", "p", "--folder", tmp_path)
    p = bs("project", "show", "p")["project"]
    assert p["ideas"] == ["idea-0042"] and len(p["drafts"]) == 1 and len(p["folders"]) == 1
    assert bs.fail("project", "link", "p", "--idea", "my-idea")[0] == 2


@pytest.mark.parametrize("unc", ["\\\\host\\share\\x", "//host/share/x", "\\/host/x"])
def test_a_network_path_is_refused_before_it_is_touched(bs, unc, monkeypatch):
    bs("project", "new", "p", "--title", "T")
    seen = []
    real = projects.Path.exists
    monkeypatch.setattr(projects.Path, "exists", lambda self: seen.append(str(self)) or real(self))
    for flag in ("--folder", "--draft"):
        code, err = bs.fail("project", "link", "p", flag, unc)
        assert code == 2 and "UNC" in err["message"]
    assert bs.fail("project", "new", "q", "--title", "T", "--folder", unc)[0] == 2
    assert not seen


def test_a_project_folder_with_a_bad_name_is_skipped_with_a_warning(bs, paths):
    bs("project", "new", "good", "--title", "T")
    bad = paths.projects / "Bad Name"
    bad.mkdir()
    (bad / "project.md").write_text("---\ntitle: x\n---\n", encoding="utf-8")
    out = bs("board", "build")
    assert [o["slug"] for o in out["order"]] == ["good"]
    assert any("Bad Name" in w for w in bs.warnings)


def test_an_unreadable_record_is_skipped_not_fatal(bs, paths):
    bs("project", "new", "good", "--title", "T")
    (paths.projects / "broken").mkdir()
    (paths.projects / "broken" / "project.md").write_text("---\ntitle: [unclosed\n---\n", encoding="utf-8")
    assert [p["slug"] for p in bs("project", "list")["projects"]] == ["good"]
    assert any("broken" in w for w in bs.warnings)


def test_the_stage_list_matches_the_frozen_cli():
    from brutal_scholar.cli import project as cli_project
    assert cli_project.STAGES == projects.STAGES
