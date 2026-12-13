"""board build: the order and its reasons, the page, and no idea content (Review Focus 1 and 4)."""
import json
import re

import pytest

from brutal_scholar import board

PLANT = "Zebra Moonlight Lattice"          # stands in for an idea's title: it must never reach the board


def page(paths):
    return ((paths.board / "board.html").read_text(encoding="utf-8"),
            (paths.board / "board.json").read_text(encoding="utf-8"))


def embedded(html):
    m = re.search(r'<script type="application/json" id="board-data">(.*?)</script>', html, re.S)
    return json.loads(m.group(1))


def edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_board_on_an_empty_data_folder(bs, paths):
    out = bs("board", "build")
    assert out["empty"] is True and out["order"] == [] and out["counts"]["projects"] == 0
    assert out["html"].endswith("board/board.html") and out["artifact"] is None
    html, data = page(paths)
    assert "Nothing on the board yet" in html and "brutal-scholar project new" in html
    assert "No experiments planned yet" in html and "No venues on the watch list" in html
    assert json.loads(data)["empty"] is True and embedded(html) == json.loads(data)


@pytest.fixture
def six(bs, write_watch):
    """Six projects whose scores cover every term of the formula (today is 2026-12-13)."""
    write_watch({"key": "iclr", "year": 2027, "title": "ICLR",
                 "dates": {"abstract": "2027-01-02", "paper": "2027-01-09", "notification": "2026-12-15"}})
    bs("project", "new", "alpha", "--title", "Alpha", "--stage", "writing", "--deadline", "2026-12-18")
    bs("project", "set", "alpha", "--block", "Quota", "--block", "Data access", "--wait", "Reply to Ana")
    exp = bs("experiment", "add", "alpha", "--title", "Run")["experiment"]["id"]
    bs("experiment", "set", exp, "--status", "ready")
    bs("project", "new", "beta", "--title", "Beta", "--stage", "experiments", "--venue", "iclr:2027",
       "--deadline", "2027-03-01")
    bs("project", "new", "gamma", "--title", "Gamma", "--stage", "planning", "--deadline", "2027-02-11")
    bs("project", "new", "delta", "--title", "Delta", "--stage", "idea", "--deadline", "2027-07-01")
    bs("project", "new", "eps", "--title", "Eps", "--stage", "paused")
    bs("project", "new", "zeta", "--title", "Zeta", "--stage", "camera-ready", "--deadline", "2026-12-01")


def test_the_board_orders_projects_by_score_and_says_why(bs, six):
    out = bs("board", "build")
    assert [(o["slug"], o["score"]) for o in out["order"]] == [
        ("alpha", 91), ("beta", 37), ("gamma", 16), ("zeta", 12), ("delta", 3), ("eps", 0)]
    reasons = {o["slug"]: o["reasons"] for o in out["order"]}
    assert reasons["alpha"] == ["deadline in 5 days (project deadline, 2026-12-18): +40", "2 blockers: +20",
                                "2 waiting on you (1 item, 1 experiment ready to start): +16", "stage writing: +15"]
    assert reasons["beta"] == ["deadline in 20 days (ICLR 2027 abstract, 2027-01-02): +25", "stage experiments: +12"]
    assert reasons["gamma"] == ["deadline in 60 days (project deadline, 2027-02-11): +10", "stage planning: +6"]
    assert reasons["zeta"] == ["stage camera-ready: +12"]          # its own deadline has passed: no proximity
    assert reasons["delta"] == ["stage idea: +3"] and reasons["eps"] == []
    assert out["counts"]["waiting"] == 2 and out["counts"]["blockers"] == 2


def test_pinned_projects_come_first_in_pin_order(bs, six):
    bs("project", "set", "eps", "--pin", "2")
    bs("project", "set", "delta", "--pin", "1")
    out = bs("board", "build")
    assert [o["slug"] for o in out["order"]] == ["delta", "eps", "alpha", "beta", "gamma", "zeta"]
    assert out["order"][0]["reasons"][0] == "pinned 1" and out["counts"]["pinned"] == 2


def test_ties_go_to_the_nearer_deadline_then_the_title(bs):
    bs("project", "new", "b-two", "--title", "Banana")
    bs("project", "new", "a-one", "--title", "apple")
    bs("project", "new", "c-three", "--title", "Cherry", "--deadline", "2027-12-01")   # far: 0 points
    assert [o["slug"] for o in bs("board", "build")["order"]] == ["c-three", "a-one", "b-two"]


def test_the_next_deadline_is_the_earliest_future_one(bs, write_watch):
    write_watch({"key": "icml", "year": 2027, "title": "ICML",
                 "dates": {"abstract": "2026-12-01", "paper": "2027-01-30", "notification": "2026-12-20"}})
    bs("project", "new", "p", "--title", "P", "--venue", "icml:2027", "--deadline", "2027-02-20")
    nd = bs("board", "build")["order"][0]["next_deadline"]
    assert nd == {"date": "2027-01-30", "days": 48, "kind": "paper", "venue": "ICML 2027", "source": "watch"}


def test_no_idea_content_reaches_the_board(bs, paths, tmp_path, write_watch):
    # the idea folder: a title in the front matter, a body, a seed
    idea = paths.ideas / "idea-0001"
    idea.mkdir(parents=True)
    (idea / "idea.md").write_text(f"---\nid: idea-0001\nstate: forged\ntitle: {PLANT} title\nmode: full\n---\n"
                                  f"{PLANT} body\n", encoding="utf-8")
    (idea / "seed.md").write_text(f"{PLANT} seed\n", encoding="utf-8")
    (idea / "forge.md").write_text(f"{PLANT} forge\n", encoding="utf-8")
    odd = paths.ideas / "idea-0002"
    odd.mkdir()
    (odd / "idea.md").write_text(f"---\nid: {PLANT} id\nstate: {PLANT} state\n---\n", encoding="utf-8")
    # a project that names the idea in its title, waiting items and blockers, with notes
    write_watch({"key": "iclr", "year": 2027, "title": f"ICLR, see idea-0001 {PLANT}",
                 "dates": {"paper": "2027-01-09"}, "link": f"https://x.org/idea-0001/{PLANT}",
                 "sources": ["javascript:alert(1)", "https://ccfddl.com/"]})
    bs("project", "new", "p", "--title", f"Promoted from idea-0001: {PLANT}", "--venue", "iclr:2027")
    bs("project", "set", "p", "--wait", f"Reread idea-0001 ({PLANT} wait)", "--block", f"idea-0001 {PLANT} block",
       "--wait", "Reply to Ana")
    bs("project", "link", "p", "--idea", "idea-0001")
    bs("project", "link", "p", "--idea", "idea-0002")
    draft = tmp_path / "main.pdf"
    draft.write_bytes(b"%PDF")
    bs("project", "link", "p", "--draft", draft)
    f = paths.projects / "p" / "project.md"
    f.write_text(f.read_text(encoding="utf-8") + f"\n{PLANT} note\n", encoding="utf-8")
    edit(f, "updated: '2026-12-13'", f"updated: {PLANT} updated")
    edit(f, "  year: 2027\n", f"  year: 2027\n- key: {PLANT} venue\n  year: 2027\n")
    # a review of the draft, with findings in its files
    run = paths.reviews / "main-pdf" / "2026-12-12"
    run.mkdir(parents=True)
    for name in ("integrity.md", "claims-ledger.md", "issues.md", "scorecard.md"):
        (run / name).write_text(f"{PLANT} finding\n", encoding="utf-8")
    (paths.reviews / "main-pdf" / "submission-2026-12-13").mkdir()
    # experiments: an idea id in a title, the idea in supports, notes, a GPU type and a results path
    a = bs("experiment", "add", "p", "--title", f"Minimal experiment of idea-0001: {PLANT}",
           "--supports", f"{PLANT} claim", "--gpu", "A100:2", "--hours", "10")["experiment"]["id"]
    b = bs("experiment", "add", "p", "--title", "Baseline", "--gpu", "A100:1", "--hours", "10")["experiment"]["id"]
    g = paths.experiments / f"{b}.md"
    edit(g, "gpu_type: A100", f"gpu_type: {PLANT} gpu")
    edit(g, "depends_on: []", f"depends_on:\n- {PLANT} dep")
    edit(g, "updated: '2026-12-13'", f"updated: {PLANT} updated")
    g.write_text(g.read_text(encoding="utf-8") + f"\n{PLANT} notes\n", encoding="utf-8")
    bs("experiment", "set", a, "--results", tmp_path / f"{PLANT}")

    out = bs("board", "build")
    html, data = page(paths)
    for text in (html, data, json.dumps(out["order"])):
        assert PLANT not in text and "Zebra" not in text
    for text in (html, data):                        # the hosted files: no local path, no script link
        assert "javascript:" not in text and str(tmp_path.name) not in text
    model = json.loads(data)
    p = model["projects"][0]
    assert p["title"] == "idea-0001 idea item"
    assert p["waiting"] == ["idea-0001 idea item", "Reply to Ana"] and p["blockers"] == ["idea-0001 idea item"]
    assert p["ideas"]["items"] == [{"id": "idea-0001", "state": "forged"}, {"id": "idea-0002", "state": "unknown"}]
    assert p["venues"] == [{"key": "iclr", "year": 2027, "track": None}] and p["updated"] is None
    assert p["reviews"]["drafts"] == [{"key": "main-pdf", "reviews": 1, "latest_date": "2026-12-12",
                                       "latest_stage": "scorecard", "stages_done": 4, "submissions": 1}]
    rows = {e["id"]: e for e in model["experiments"]}
    assert rows[a]["title"] == "idea-0001 idea item" and rows[b]["gpu_type"] == "other"
    assert rows[b]["depends_on"] == []
    assert "idea-0001" in html and "forged" in html
    assert any("not a venue key" in w for w in bs.warnings)


def test_the_page_is_self_contained_and_embeds_the_data(bs, paths, write_watch):
    write_watch({"key": "neurips", "year": 2027, "title": "NeurIPS", "dates": {"paper": "2027-05-15"},
                 "link": "https://neurips.cc", "sources": ["https://ccfddl.com/"]})
    bs("project", "new", "p", "--title", "A </script><script>alert(1)</script> & <b>bold</b>",
       "--venue", "neurips:2027")
    bs("experiment", "add", "p", "--title", "Run", "--gpu", "A100:1", "--hours", "5")
    bs("board", "build")
    html, data = page(paths)
    assert html.startswith("<!DOCTYPE html>") and html.count("<script") == 2 and html.count("</script>") == 2
    assert "<script>alert(1)" not in html and "&lt;b&gt;bold&lt;/b&gt;" in html
    for banned in ("<script src", "<link", "@import", "url(http", "fetch(", "XMLHttpRequest", "src=\"http",
                   "<iframe", "<img", "import("):
        assert banned not in html, banned
    assert re.findall(r'href="(https?://[^"]+)"', html) == ["https://neurips.cc", "https://ccfddl.com/"]
    assert "prefers-color-scheme:dark" in html and 'name="viewport"' in html
    for view in ("overview", "projects", "experiments", "deadlines"):
        assert f'id="view-{view}" role="tabpanel"' in html
    assert embedded(html) == json.loads(data)
    assert b"\r" not in (paths.board / "board.html").read_bytes()


def test_out_writes_a_copy_and_refuses_a_network_folder(bs, paths, tmp_path):
    bs("project", "new", "p", "--title", "P")
    out = bs("board", "build", "--out", tmp_path / "share")
    assert len(out["copies"]) == 1
    assert (tmp_path / "share" / "board.html").read_text(encoding="utf-8") == page(paths)[0]
    code, err = bs.fail("board", "build", "--out", "\\\\host\\share")
    assert code == 2 and "UNC" in err["message"]


def test_the_result_carries_the_artifact_record_when_there_is_one(bs, paths):
    bs("board", "build")
    (paths.board / "artifact.json").write_text(json.dumps({"slug": "abc", "url": "https://claude.ai/x"}),
                                               encoding="utf-8")
    assert bs("board", "build")["artifact"] == {"slug": "abc", "url": "https://claude.ai/x"}


def test_the_experiment_page_shows_problems_and_the_override(bs, paths, tmp_path):
    bs("project", "new", "p", "--title", "P", "--deadline", "2027-01-20")
    a = bs("experiment", "add", "p", "--title", "A")["experiment"]["id"]
    b = bs("experiment", "add", "p", "--title", "B", "--depends", a)["experiment"]["id"]
    bs("experiment", "set", a, "--depends", b)
    c = bs("experiment", "add", "p", "--title", "C")["experiment"]["id"]
    results = tmp_path / "res"
    results.mkdir()
    (results / "status.json").write_text('{"status": "done"}', encoding="utf-8")
    bs("experiment", "set", c, "--results", results)
    bs("board", "build")
    html, data = page(paths)
    model = json.loads(data)
    assert model["projects"][0]["schedule"]["problems"] == [
        {"kind": "cycle", "experiments": [a, b], "message": f"{a} -> {b} -> {a} form a cycle; their dates cannot be computed."}]
    assert {e["id"]: e["status"] for e in model["experiments"]}[c] == "done"
    assert "form a cycle" in html and "Dependencies" in html and 'class="dag"' in html


def test_problem_text_is_rebuilt_from_checked_parts():
    p = board.problem({"kind": "gpu_overlap", "experiments": ["exp-0001", "../x", "exp-0002"],
                       "gpu_type": "two words", "start": "2027-01-01", "end": "not a date", "message": PLANT})
    assert p == {"kind": "gpu_overlap", "experiments": ["exp-0001", "exp-0002"],
                 "message": "exp-0001 and exp-0002 both need other GPUs from 2027-01-01 to None."}
    assert board.problem({"kind": PLANT, "message": PLANT})["message"] == "A problem in the schedule."


def test_the_priority_terms():
    assert [board.proximity_points(d) for d in (0, 7, 8, 30, 31, 90, 91, None)] == [40, 40, 25, 25, 10, 10, 0, 0]
    assert board.STAGE_WEIGHT == {"writing": 15, "experiments": 12, "revision": 12, "camera-ready": 12,
                                  "submitted": 5, "planning": 6, "idea": 3, "done": 0, "paused": 0}
