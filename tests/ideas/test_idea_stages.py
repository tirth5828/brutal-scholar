"""`idea stage | next`: the order, the checkpoints, stale reruns and `--redo`."""
import json

from ideakit import at

from brutal_scholar import ideas

FILES = {"intake": ["intake.md"], "prior-work": ["prior-work.md"], "tournament": ["tournament.md"],
         "forge": ["forge.md"], "lit-review": ["lit-review.md", "refs.bib"], "brief": ["brief.md"]}


def _run(cli, artifact, idea_id, stage):
    for name in FILES[stage]:
        artifact(idea_id, name)
    code, out = cli("idea", "stage", idea_id, stage, "--done")
    assert code == 0, out
    return out["data"]


def test_next_walks_the_full_order(cli, new_idea, artifact):
    one = new_idea()
    seen = []
    while True:
        code, out = cli("idea", "next", one)
        assert code == 0
        if out["data"]["next"] is None:
            break
        stage = out["data"]["next"]
        assert out["data"]["skill"].startswith("brutal-scholar:") and out["data"]["writes"] == FILES[stage]
        seen.append(stage)
        _run(cli, artifact, one, stage)
    assert seen == list(ideas.STAGES)
    assert out["data"]["complete"] is True


def test_quick_mode_is_intake_prior_work_and_brief(cli, new_idea, artifact):
    one = new_idea(mode="quick")
    seen = []
    while (stage := cli("idea", "next", one)[1]["data"]["next"]) is not None:
        seen.append(stage)
        _run(cli, artifact, one, stage)
    assert seen == ["intake", "prior-work", "brief"]


def test_a_checkpoint_needs_its_file_written_and_not_empty(cli, new_idea, artifact):
    one = new_idea()
    code, out = cli("idea", "stage", one, "intake", "--done")
    assert code == 1 and out["error"]["code"] == "ARTIFACT_MISSING" and "intake.md" in out["error"]["fix"]
    artifact(one, "intake.md", "")
    assert cli("idea", "stage", one, "intake", "--done")[0] == 1
    artifact(one, "lit-review.md")
    code, out = cli("idea", "stage", one, "lit-review", "--done")
    assert code == 1 and "refs.bib" in out["error"]["message"]


def test_the_brief_makes_a_seed_researched_and_leaves_a_forged_idea_forged(cli, new_idea, artifact):
    one, two = new_idea(mode="quick"), new_idea()
    out = _run(cli, artifact, one, "brief")
    assert out["state"] == "researched" and out["state_changed_to"] == "researched"
    cli("idea", "set", two, "--state", "forged")
    out = _run(cli, artifact, two, "brief")
    assert out["state"] == "forged" and out["state_changed_to"] is None


def test_the_notification_line_carries_no_topic_words(cli, new_idea, artifact):
    one = new_idea("Secret plan: quantum zebra collars beat GPS", mode="quick")
    for stage in ("intake", "prior-work", "brief"):
        _run(cli, artifact, one, stage)
    out = cli("idea", "next", one)[1]["data"]
    assert out["notify"] == f"brief ready: {one}"
    assert "notify" not in cli("idea", "next", new_idea())[1]["data"]


def test_switching_quick_to_full_reruns_the_stale_brief(paths, new_idea, artifact):
    one = new_idea(mode="quick")
    for name in ("intake.md", "prior-work.md", "tournament.md", "forge.md", "lit-review.md", "refs.bib",
                 "brief.md"):
        artifact(one, name)
    for stage, t in (("intake", "2026-12-01T09:00"), ("prior-work", "2026-12-01T10:00"),
                     ("brief", "2026-12-01T11:00")):
        ideas.checkpoint(paths, ideas.load(paths, one), stage, at(t))
    assert ideas.next_info(ideas.load(paths, one))["next"] is None
    ideas.set_fields(paths, ideas.load(paths, one), mode="full", now=at("2026-12-02T08:00"))
    assert ideas.next_info(ideas.load(paths, one))["next"] == "tournament"
    for stage, t in (("tournament", "2026-12-02T09:00"), ("forge", "2026-12-02T10:00"),
                     ("lit-review", "2026-12-02T11:00")):
        ideas.checkpoint(paths, ideas.load(paths, one), stage, at(t))
    info = ideas.next_info(ideas.load(paths, one))
    assert info["next"] == "brief" and info["stale"] is True
    ideas.checkpoint(paths, ideas.load(paths, one), "brief", at("2026-12-02T12:00"))
    assert ideas.next_info(ideas.load(paths, one))["next"] is None


def test_redo_sets_the_files_aside_and_clears_the_later_checkpoints(cli, new_idea, artifact, paths):
    one = new_idea()
    for stage in ("intake", "prior-work", "tournament"):
        _run(cli, artifact, one, stage)
    artifact(one, "tournament.json", "{}")
    code, out = cli("idea", "set", one, "--redo", "prior-work")
    assert code == 0, out
    redo = out["data"]["redo"][0]
    assert redo["stages"] == ["prior-work", "tournament", "forge", "lit-review", "brief"]
    assert set(redo["set_aside"]) == {"prior-work.md", "tournament.md", "tournament.json"}
    folder = paths.ideas / one
    old = [p for p in (folder / "old").iterdir()]
    assert len(old) == 1 and {p.name for p in old[0].iterdir()} == set(redo["set_aside"])
    assert not (folder / "prior-work.md").exists() and (folder / "intake.md").exists()
    assert out["data"]["stages"].keys() == {"intake"} and out["data"]["next"] == "prior-work"


def test_a_parked_or_dropped_idea_runs_no_stage(cli, new_idea, artifact):
    one = new_idea()
    artifact(one, "intake.md")
    cli("idea", "set", one, "--state", "parked", "--revisit", "2099-01-01")
    out = cli("idea", "next", one)[1]["data"]
    assert out["next"] is None and out["held"] == "parked" and "--state seed" in out["why"]
    code, out = cli("idea", "stage", one, "intake", "--done")
    assert code == 2 and "Reopen" in out["error"]["fix"]


def test_every_checkpoint_is_logged_for_the_daily_budget(cli, new_idea, artifact, paths):
    one = new_idea()
    _run(cli, artifact, one, "intake")
    _run(cli, artifact, one, "prior-work")
    rows = [json.loads(line) for line in paths.idea_runs.read_text(encoding="utf-8").splitlines()]
    assert [(r["id"], r["stage"], r["mode"]) for r in rows] == [(one, "intake", "full"), (one, "prior-work", "full")]
    assert all(set(r) == {"at", "id", "stage", "mode"} for r in rows)


def test_a_stage_outside_the_mode_is_recorded_with_a_warning(cli, new_idea, artifact):
    one = new_idea(mode="quick")
    artifact(one, "tournament.md")
    code, out = cli("idea", "stage", one, "tournament", "--done")
    assert code == 0 and any("not part of quick mode" in w for w in out["warnings"])
