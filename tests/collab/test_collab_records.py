"""Teams and people: plain records linked to projects."""
from brutal_scholar.records import read_record, write_record


def _project(data_dir, slug, title, team=None, stage="writing"):
    meta = {"id": slug, "title": title, "stage": stage, "deadline": "2027-01-15"}
    if team:
        meta["team"] = team
    write_record(data_dir / "projects" / slug / "project.md", meta, "notes")


def test_a_team_is_added_listed_and_shown_with_its_projects(cli, data_dir):
    _project(data_dir, "vision-x", "Vision X")
    _project(data_dir, "linked-y", "Linked Y", team="lab-a")
    code, out = cli("collab", "team", "add", "lab-a", "--name", "Lab A", "--project", "vision-x",
                    "--project", "ghost")
    assert code == 0, out
    assert out["data"]["created"] is True
    assert any("ghost" in w for w in out["warnings"])
    meta, _ = read_record(data_dir / "collab" / "teams" / "lab-a.md")
    assert meta == {"id": "lab-a", "name": "Lab A", "projects": ["vision-x", "ghost"], "people": []}

    teams = cli("collab", "team", "list")[1]["data"]["teams"]
    assert teams == [{"id": "lab-a", "name": "Lab A", "projects": ["vision-x", "ghost", "linked-y"], "people": []}]

    shown = cli("collab", "team", "show", "lab-a")[1]["data"]
    by_slug = {p["slug"]: p for p in shown["projects"]}
    assert by_slug["vision-x"]["title"] == "Vision X" and by_slug["vision-x"]["stage"] == "writing"
    assert by_slug["ghost"] == {"slug": "ghost", "missing": True}
    assert "linked-y" in by_slug


def test_adding_a_team_again_keeps_what_it_had(cli, data_dir):
    cli("collab", "team", "add", "lab-a", "--name", "Lab A", "--project", "p1")
    code, out = cli("collab", "team", "add", "lab-a", "--name", "Lab A (MIT)", "--project", "p2")
    assert code == 0 and out["data"]["created"] is False
    meta, _ = read_record(data_dir / "collab" / "teams" / "lab-a.md")
    assert meta["name"] == "Lab A (MIT)" and meta["projects"] == ["p1", "p2"]


def test_a_team_id_is_stored_as_a_safe_name(cli, data_dir):
    code, out = cli("collab", "team", "add", "Vision Lab!", "--name", "Vision Lab")
    assert code == 0 and out["data"]["id"] == "vision-lab" and out["warnings"]
    assert (data_dir / "collab" / "teams" / "vision-lab.md").exists()


def test_a_person_is_added_to_a_team_and_listed_with_the_teams_projects(cli, data_dir):
    cli("collab", "team", "add", "lab-a", "--name", "Lab A", "--project", "vision-x")
    code, out = cli("collab", "person", "add", "Ada.Lovelace@lab.org", "--name", "Ada Lovelace", "--team", "lab-a")
    assert code == 0, out
    assert out["data"]["slug"] == "ada-lovelace" and out["data"]["created"] is True
    meta, _ = read_record(data_dir / "collab" / "people" / "ada-lovelace.md")
    assert meta == {"email": "Ada.Lovelace@lab.org", "name": "Ada Lovelace", "teams": ["lab-a"]}
    assert read_record(data_dir / "collab" / "teams" / "lab-a.md")[0]["people"] == ["ada-lovelace"]

    people = cli("collab", "person", "list")[1]["data"]["people"]
    assert people == [{"slug": "ada-lovelace", "email": "Ada.Lovelace@lab.org", "name": "Ada Lovelace",
                       "teams": ["lab-a"], "projects": ["vision-x"]}]
    shown = cli("collab", "team", "show", "lab-a")[1]["data"]
    assert shown["people"] == [{"slug": "ada-lovelace", "name": "Ada Lovelace", "email": "Ada.Lovelace@lab.org"}]


def test_the_same_address_updates_the_person_and_another_with_the_same_name_gets_its_own_file(cli, data_dir):
    cli("collab", "team", "add", "lab-a", "--name", "Lab A")
    cli("collab", "team", "add", "lab-b", "--name", "Lab B")
    cli("collab", "person", "add", "ada@lab.org", "--name", "Ada", "--team", "lab-a")
    code, out = cli("collab", "person", "add", "ADA@lab.org", "--name", "Ada L.", "--team", "lab-b")
    assert code == 0 and out["data"]["created"] is False and out["data"]["teams"] == ["lab-a", "lab-b"]
    code, out = cli("collab", "person", "add", "ada@other.edu", "--name", "Another Ada")
    assert code == 0 and out["data"]["slug"] == "ada-other"
    people = cli("collab", "person", "list")[1]["data"]["people"]
    assert [p["slug"] for p in people] == ["ada", "ada-other"]
    assert [p["slug"] for p in cli("collab", "person", "list", "--team", "lab-b")[1]["data"]["people"]] == ["ada"]


def test_a_person_in_an_unknown_team_is_refused_and_nothing_is_written(cli, data_dir):
    code, out = cli("collab", "person", "add", "ada@lab.org", "--name", "Ada", "--team", "nope")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND"
    assert "collab team add" in out["error"]["fix"]
    assert not (data_dir / "collab" / "people").exists()


def test_a_bad_address_is_a_usage_error(cli):
    code, out = cli("collab", "person", "add", "not-an-address", "--name", "X")
    assert code == 2 and out["error"]["code"] == "USAGE"


def test_a_broken_team_file_is_skipped_with_a_warning(cli, data_dir):
    cli("collab", "team", "add", "lab-a", "--name", "Lab A")
    (data_dir / "collab" / "teams" / "broken.md").write_text("---\nid: [unclosed\n---\n", encoding="utf-8")
    code, out = cli("collab", "team", "list")
    assert code == 0 and [t["id"] for t in out["data"]["teams"]] == ["lab-a"]
    assert any("broken.md" in w for w in out["warnings"])


def test_team_and_person_text_is_cleaned_for_the_agent(cli, data_dir):
    write_record(data_dir / "collab" / "teams" / "lab-z.md",
                 {"id": "lab-z", "name": "Lab​ Z", "projects": [], "people": []}, "Meets‮ Tuesdays")
    shown = cli("collab", "team", "show", "lab-z")[1]["data"]
    assert shown["name"] == "Lab Z" and shown["notes"] == "Meets Tuesdays"
