"""A seat's answer is a file the caller names, checked by `persona check` (dry run 2026-12-13).

In that run the mathematician's round-1 answer lacked `severity` in 7 of 15 forge rounds, one
seat's hand-back was cut off before its JSON, and one hand-back differed from the transcript.
The caller now reads the file, never the message; the check names every problem, gives the exact
text for the one retry, keeps what fits and lists what it rejects. Recusal is recorded apart from
a skip, and the chair is never recused.
"""
import json

import pytest

from brutal_scholar import personas as P
from brutal_scholar.errors import UsageError

ITEM = {"location": "Method, step 2", "claim": "The swap isolates the scorer.", "finding": "It also moves the passages.",
        "severity": "MAJOR", "evidence": "candidate.md, Method: 'both retrievers return different sets'.",
        "fix": "Fix the passages and swap only the scores."}


def write(tmp_path, data, name="answer.json"):
    p = tmp_path / name
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


def test_a_good_round_1_answer_is_kept_whole(tmp_path):
    out = P.check_answer("review round 1", [ITEM, {**ITEM, "severity": "UNCERTAIN"}])
    assert out["ok"] and out["retry"] is None and len(out["kept"]) == 2
    assert out["counts"] == {"FATAL": 0, "MAJOR": 1, "MINOR": 0, "UNCERTAIN": 1}


def test_an_empty_list_is_a_valid_answer():
    assert P.check_answer("ideas attack", [])["ok"]


def test_the_dry_runs_missing_severity_is_rejected_with_the_exact_reason():
    no_severity = {k: v for k, v in ITEM.items() if k != "severity"}
    out = P.check_answer("ideas test", [ITEM, no_severity, {**ITEM, "severity": "major"}, {**ITEM, "evidence": " "},
                                        {**ITEM, "severity": " MAJOR"}])
    assert not out["ok"] and len(out["kept"]) == 1
    assert out["rejected"] == [
        {"index": 1, "reasons": ["`severity` is missing"]},
        {"index": 2, "reasons": ["`severity` is 'major', not one of FATAL, MAJOR, MINOR, UNCERTAIN"]},
        {"index": 3, "reasons": ["`evidence` is empty"]},
        {"index": 4, "reasons": ["`severity` is ' MAJOR', not one of FATAL, MAJOR, MINOR, UNCERTAIN"]},
    ]
    assert "element 1: `severity` is missing" in out["retry"] and "same file" in out["retry"]


@pytest.mark.parametrize("key", P.ITEM_KEYS)
def test_each_of_the_six_keys_is_required(key):
    out = P.check_answer("review round 1", [{k: v for k, v in ITEM.items() if k != key}])
    assert out["rejected"][0]["reasons"][0] == f"`{key}` is missing"


@pytest.mark.parametrize("text, problem", [
    (None, "there is no answer file"),
    ("", "is empty"),
    ("Here are my items: [", "not valid JSON"),
    (json.dumps({"items": [ITEM]}), "not a JSON list"),
])
def test_a_whole_answer_problem_rejects_everything_and_asks_for_a_retry(tmp_path, text, problem):
    path = tmp_path / "missing.json" if text is None else write(tmp_path, text)
    data, why = P.load_answer(path)
    out = P.check_answer("review round 1", data, problem=why)
    assert not out["ok"] and out["kept"] == [] and problem in out["problems"][0] and problem in out["retry"]


def test_a_file_wrapped_in_one_json_fence_is_read(tmp_path):
    data, why = P.load_answer(write(tmp_path, "```json\n" + json.dumps([ITEM]) + "\n```\n"))
    assert why is None and data == [ITEM]


def test_round_2_stances_are_checked_against_the_pooled_ids_and_marked_own():
    pooled = [{"id": "P01", "sources": [{"persona": "historian", "index": 0}]},
              {"id": "P02", "sources": [{"persona": "empiricist", "index": 2}]}]
    stances = [{"item": "P01", "stance": "support", "evidence": "row 3"},
               {"item": "P02", "stance": "challenge", "evidence": "Table 2"},
               {"item": "P09", "stance": "support", "evidence": "x"},
               {"item": "P02", "stance": "agree", "evidence": ""},
               {"item": "P01", "stance": "support", "evidence": "again"}]
    out = P.check_answer("review round 2", stances, ids=["P01", "P02"], pooled=pooled, seat="historian")
    assert [(s["item"], s["own"]) for s in out["kept"]] == [("P01", True), ("P02", False)]
    reasons = {r["index"]: r["reasons"] for r in out["rejected"]}
    assert reasons[2] == ["`item` 'P09' is not a pooled ID"]
    assert "`stance` is 'agree', not support or challenge" in reasons[3] and "`evidence` is empty" in reasons[3]
    assert reasons[4] == ["a second stance on P01"]


def test_a_proposal_needs_its_five_fields_and_a_short_title():
    good = {"title": "Swap only the scorer", "question": "q", "change": "c", "first_test": "t", "evidence": "row 2"}
    long = {**good, "title": " ".join(["word"] * 13)}
    out = P.check_answer("ideas propose", [good, long, {**good, "first_test": ""}])
    assert len(out["kept"]) == 1
    assert out["rejected"][0]["reasons"] == ["`title` has more than 12 words"]
    assert out["rejected"][1]["reasons"] == ["`first_test` is empty"]


def test_a_judges_answer_covers_its_pairs_with_all_five_criteria():
    crit = {"distance": "a", "feasibility": "a", "impact": "b", "fun": "tie", "defensibility": "a"}
    answer = [{"a": "c1", "b": "c2", "criteria": crit, "why": "c1 names its closest work."},
              {"a": "c4", "b": "c3", "winner": "b", "criteria": crit, "why": "x"},     # given flipped
              {"a": "c5", "b": "c6", "criteria": crit, "why": "x"}]
    out = P.check_answer("ideas judge", answer, pairs=[("c1", "c2"), ("c3", "c4"), ("c7", "c8")])
    assert [j["a"] for j in out["kept"]] == ["c1"]
    reasons = {r["index"]: r["reasons"] for r in out["rejected"]}
    assert reasons[1] == ["`winner` is 'b' but your criteria give 'a'; leave `winner` out (the command computes it)"]
    assert reasons[2] == ["'c5' against 'c6' is not one of your pairs"]
    assert out["missing_pairs"] == [{"a": "c7", "b": "c8"}]
    assert "no judgment on c7 against c8" in out["retry"]
    partial = P.check_answer("ideas judge", [{"a": "c1", "b": "c2", "criteria": {"fun": "a", "impact": "maybe"},
                                              "why": "x"}], pairs=[("c1", "c2")])
    assert partial["rejected"][0]["reasons"] == ["no verdict on distance, feasibility, defensibility",
                                                 "verdicts must be a, b or tie: impact is 'maybe'"]


def test_the_chairs_pool_covers_round_1_once_in_the_fixed_order():
    items = {"historian": [ITEM, ITEM], "empiricist": [ITEM]}
    pooled = [{**ITEM, "id": "P01", "sources": [{"persona": "historian", "index": 0, "severity": "MAJOR"},
                                                {"persona": "empiricist", "index": 0, "severity": "MAJOR"}]},
              {**ITEM, "id": "P02", "severity": "MINOR", "sources": [{"persona": "historian", "index": 1}]}]
    assert P.check_answer("pool", pooled, items=items)["ok"]
    bad = [{**pooled[1], "id": "P01"}, {**pooled[0], "id": "P03", "sources": pooled[0]["sources"] +
                                        [{"persona": "historian", "index": 1}, {"persona": "reviewer-2", "index": 0}]}]
    out = P.check_answer("pool", bad, items=items)
    text = " | ".join(out["problems"])
    assert not out["ok"] and out["kept"] == []
    assert "element 1 has the id 'P03', not P02" in text
    assert "not in the fixed order: FATAL, then MAJOR, MINOR and UNCERTAIN" in text
    assert "historian item 1 sits in 2 pooled items' sources, not one" in text
    assert "reviewer-2 item 0, which round 1 does not have" in text


def test_the_chairs_ruling_on_split_pairs():
    out = P.check_answer("split", [{"a": "c1", "b": "c2", "winner": "tie", "why": "Neither separates."},
                                   {"a": "c3", "b": "c4", "winner": "c3", "why": "x"}],
                         pairs=[("c1", "c2"), ("c3", "c4")])
    assert len(out["kept"]) == 1 and out["rejected"][0]["reasons"] == ["`winner` is 'c3', not a, b or tie"]


@pytest.mark.parametrize("raw", ["review-round-1", "Review round 1", "review_round_1"])
def test_task_names_are_forgiving_but_unknown_ones_are_refused(raw):
    assert P.task_name(raw) == "review round 1"
    with pytest.raises(UsageError):
        P.task_name("review round 3")


# -- through the command ----------------------------------------------------------------------------

def test_check_through_the_command_needs_no_data_folder(cli, tmp_path):
    path = write(tmp_path, [ITEM, {k: v for k, v in ITEM.items() if k != "severity"}])
    code, out = cli("persona", "check", path, "--task", "review-round-1", data=False)
    assert code == 0 and out["data"]["ok"] is False and len(out["data"]["kept"]) == 1
    assert out["data"]["task"] == "review round 1" and out["data"]["retry"].startswith("Your answer file failed")


def test_check_reads_the_pooled_ids_and_round_1_from_the_panel_file(cli, tmp_path):
    r1 = {"items": {"historian": [ITEM]},
          "pooled": [{**ITEM, "id": "P01", "sources": [{"persona": "historian", "index": 0}]}]}
    panel = write(tmp_path, r1, "panel-round1.json")
    stances = write(tmp_path, [{"item": "P01", "stance": "support", "evidence": "row 1"}], "historian.json")
    code, out = cli("persona", "check", stances, "--task", "review round 2", "--pooled", panel,
                    "--seat", "historian")
    assert code == 0 and out["data"]["ok"] and out["data"]["kept"][0]["own"] is True
    pool = write(tmp_path, r1["pooled"], "pool.json")
    code, out = cli("persona", "check", pool, "--task", "pool", "--items", panel)
    assert code == 0 and out["data"]["ok"]
    code, out = cli("persona", "check", stances, "--task", "review round 2")
    assert code == 2 and "--pooled" in out["error"]["fix"]
    code, out = cli("persona", "check", stances, "--task", "ideas-judge", "--pairs", "c1-c2")
    assert code == 2 and "c1:c2" in out["error"]["fix"]


def test_a_recused_seat_is_recorded_apart_and_the_chair_is_never_recused(cli):
    code, out = cli("persona", "panel", "--panel", "ideas", "--recuse", "empiricist=wrote revision 2",
                    "--skip", "mad-scientist=critique seats attack and test only")
    assert code == 0
    names = [s["name"] for s in out["data"]["seats"]]
    assert "empiricist" not in names and "mad-scientist" not in names
    assert out["data"]["recused"] == [{"name": "empiricist", "reason": "wrote revision 2"}]
    assert out["data"]["skipped"] == [{"name": "mad-scientist", "reason": "critique seats attack and test only"}]
    code, out = cli("persona", "panel", "--panel", "review", "--recuse", "area-chair")
    assert code == 2 and "never writes or revises" in out["error"]["fix"]
    code, out = cli("persona", "panel", "--panel", "review", "--recuse", "historian")
    assert out["data"]["recused"] == [{"name": "historian", "reason": "the persona wrote the revision under review"}]


def test_seats_get_read_grep_glob_and_write_only():
    assert P.TOOLS == "Read, Grep, Glob, Write"


# -- the chair's ruling: one row per pooled item, the fixed vocabulary, the round-2 counts --------------

def _panel(tmp_path):
    r1 = {"seats": [{"name": n, "model": "sonnet"} for n in ("historian", "empiricist", "reviewer-2")],
          "pooled": [{**ITEM, "id": "P01", "sources": [{"persona": "historian", "index": 0},
                                                       {"persona": "empiricist", "index": 0}]},
                     {**ITEM, "id": "P02", "severity": "MINOR", "sources": [{"persona": "reviewer-2", "index": 0}]}]}
    r2 = {"stances": {"historian": [{"item": "P01", "stance": "support", "evidence": "x", "own": True}],
                      "reviewer-2": [{"item": "P01", "stance": "support", "evidence": "y", "own": False},
                                     {"item": "P02", "stance": "support", "evidence": "z", "own": True}],
                      "empiricist": [{"item": "P02", "stance": "challenge", "evidence": "Table 2", "own": False}]}}
    return write(tmp_path, r1, "panel-round1.json"), write(tmp_path, r2, "panel-round2.json")


RULING = """# Panel ruling

## Items

| ID | Location | Finding | Severity | Raised by | Round 2 | Ruling |
|---|---|---|---|---|---|---|
| P01 | Method, step 2 | Moves the passages | MAJOR | 2 of 3 | 1 independent support, 1 own support, 0 challenge | stands |
| P02 | Method, step 2 | Moves the passages | UNCERTAIN (from MINOR) | 1 of 3 | 0 independent support, 1 own support, 1 challenge | downgraded (narrowed) |
"""


def test_a_ruling_in_the_fixed_form_passes(tmp_path):
    r1, r2 = _panel(tmp_path)
    out = P.check_ruling(RULING, P.load_json(r1), P.load_json(r2))
    assert out["ok"] and out["problems"] == [] and out["rows"] == 2


@pytest.mark.parametrize("change, problem", [
    (("| stands |", "| stands (one sub-claim struck, see Disputes) |"),
     "P01: the ruling 'stands (one sub-claim struck, see Disputes)' is not one of stands, upheld, downgraded"),
    (("1 independent support, 1 own support, 0 challenge", "2 support, 0 challenge"),
     "P01: Round 2 reads '2 support, 0 challenge', not '1 independent support, 1 own support, 0 challenge'"),
    (("| 2 of 3 |", "| 3 of 3 |"), "P01: Raised by reads '3 of 3', not '2 of 3'"),
    (("| UNCERTAIN (from MINOR) |", "| UNCERTAIN |"), "P02: downgraded, so Severity reads '<new> (from MINOR)'"),
    (("| downgraded (narrowed) |", "| upgraded |"), "P02: upgraded, but UNCERTAIN is not above MINOR"),
    (("| P02 |", "| P03 |"), "P03 is not a pooled ID"),
])
def test_a_ruling_off_the_fixed_form_is_named(tmp_path, change, problem):
    r1, r2 = _panel(tmp_path)
    out = P.check_ruling(RULING.replace(*change), P.load_json(r1), P.load_json(r2))
    assert not out["ok"]
    assert any(p.startswith(problem) for p in out["problems"]), out["problems"]


def test_a_dismissed_item_reads_none_and_takes_no_note(tmp_path):
    r1, r2 = _panel(tmp_path)
    text = RULING.replace("| UNCERTAIN (from MINOR) |", "| none |").replace("downgraded (narrowed)", "dismissed")
    assert P.check_ruling(text, P.load_json(r1), P.load_json(r2))["ok"]
    bad = text.replace("| dismissed |", "| dismissed (narrowed) |")
    assert not P.check_ruling(bad, P.load_json(r1), P.load_json(r2))["ok"]


def test_the_ruling_check_through_the_command(cli, tmp_path):
    r1, r2 = _panel(tmp_path)
    md = write(tmp_path, "```markdown\n" + RULING.replace("| P02 |", "| P09 |") + "```", "ruling.md")
    code, out = cli("persona", "check", md, "--task", "rule", "--pooled", r1, "--stances", r2, data=False)
    assert code == 0 and not out["data"]["ok"]
    assert "P02 has no row in the Items table" in out["data"]["retry"]
    code, out = cli("persona", "check", md, "--task", "rule", "--pooled", r1, data=False)
    assert code == 2 and "--stances" in out["error"]["fix"]
