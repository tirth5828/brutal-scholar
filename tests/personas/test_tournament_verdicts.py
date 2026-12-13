"""The command computes every pair's winner from the judges' per-criterion verdicts (dry run 2026-12-13).

In that run 21 of 112 judgments named a winner their own criteria contradicted, and in round 1
c6 beat c7 on a 4-3 vote although c7 won 3 of the 5 criteria. The rule now lives in the command:
majority per criterion, then the candidate with more criteria; an even split goes to the area
chair. A proposer never judges a pair with its own candidate.
"""
import io
import json
import sys

import pytest

from brutal_scholar import tournament as T
from brutal_scholar.errors import UsageError

CRIT = T.CRITERIA


def crit(*verdicts):
    return dict(zip(CRIT, verdicts))


def cands(n, by=None):
    by = by or {}
    return [{"id": f"c{i}", "title": f"Candidate {i}", **({"proposed_by": by[f"c{i}"]} if f"c{i}" in by else {})}
            for i in range(1, n + 1)]


def start(folder, n=2, by=None):
    T.new(folder, cands(n, by))
    rnd, _ = T.pair(folder)
    return rnd


# The seven verdicts on c6 against c7 in round 1 of the dry run: (judge, winner given, criteria).
DRY_RUN_C6_C7 = [
    ("practitioner", "a", ("b", "a", "a", "b", "b")),
    ("historian", "b", ("b", "tie", "a", "b", "b")),
    ("empiricist", "a", ("a", "a", "a", "b", "a")),
    ("mad-scientist", "b", ("tie", "b", "a", "b", "b")),
    ("reviewer-2", "b", ("b", "b", "a", "b", "b")),
    ("cross-pollinator", "a", ("tie", "a", "a", "b", "tie")),
    ("mathematician", "a", ("b", "a", "a", "b", "a")),
]


def test_a_new_tournament_is_format_2():
    assert T.FORMAT == 2


def test_the_dry_runs_c6_c7_pair_goes_to_the_candidate_with_more_criteria(tmp_path):
    start(tmp_path)
    # The judges' free winners went 4-3 for c1 (c6 in the run); recorded without them, the
    # criteria decide: per criterion c2 leads 3 to 2.
    T.record(tmp_path, [{"a": "c1", "b": "c2", "criteria": crit(*c), "why": "see the candidates", "judge": j}
                        for j, _given, c in DRY_RUN_C6_C7])
    st = T.standings(tmp_path)
    res = st["results"][0]
    assert res["criteria"] == crit("b", "a", "a", "b", "b") and res["won"] == {"a": 2, "b": 3}
    assert res["result"] == "b" and res["winner"] == "c2" and res["decided_by"] == "criteria"
    assert sorted(res["dissent"]) == ["cross-pollinator", "empiricist", "mathematician"]
    assert st["standings"][0]["id"] == "c2" and st["standings"][0]["wins"] == 1


def test_a_winner_that_contradicts_the_judges_own_criteria_is_refused(tmp_path):
    start(tmp_path)
    j, given, c = DRY_RUN_C6_C7[0]       # practitioner: "a", while b won 3 of its criteria
    with pytest.raises(UsageError) as exc:
        T.record(tmp_path, [{"a": "c1", "b": "c2", "winner": given, "criteria": crit(*c), "why": "x", "judge": j}])
    msg = exc.value.message
    assert "practitioner" in msg and "c1 2 and c2 3" in msg and "so c2" in msg
    assert "computes it" in exc.value.fix
    assert T.load(tmp_path)["rounds"][0]["judgments"] == []


def test_a_winner_that_agrees_with_the_criteria_is_kept_and_one_left_out_is_computed(tmp_path):
    start(tmp_path)
    T.record(tmp_path, [
        {"a": "c1", "b": "c2", "winner": "c1", "criteria": crit("a", "a", "a", "b", "tie"), "why": "x", "judge": "j1"},
        {"a": "c1", "b": "c2", "criteria": crit("b", "b", "tie", "tie", "tie"), "why": "y", "judge": "j2"},
        {"a": "c1", "b": "c2", "winner": "tie", "criteria": crit("a", "b", "tie", "tie", "tie"), "why": "z",
         "judge": "j3"},
    ])
    winners = {j["judge"]: j["winner"] for j in T.load(tmp_path)["rounds"][0]["judgments"]}
    assert winners == {"j1": "a", "j2": "b", "j3": "tie"}


def test_an_even_split_given_as_a_win_is_refused(tmp_path):
    start(tmp_path)
    with pytest.raises(UsageError, match="so a tie"):
        T.record(tmp_path, [{"a": "c1", "b": "c2", "winner": "a", "criteria": crit("a", "a", "b", "b", "tie"),
                             "why": "x", "judge": "j"}])


@pytest.mark.parametrize("criteria", [crit("a", "a", "a", "a"), {"fun": "a"}, {}])
def test_every_criterion_needs_a_verdict(tmp_path, criteria):
    start(tmp_path)
    with pytest.raises(UsageError) as exc:
        T.record(tmp_path, [{"a": "c1", "b": "c2", "criteria": criteria, "why": "x", "judge": "j"}])
    assert "gives no verdict on" in exc.value.message and "all five" in exc.value.fix


def test_an_even_split_waits_for_the_area_chair(tmp_path):
    start(tmp_path, n=4)
    T.record(tmp_path, [
        {"a": "c1", "b": "c2", "criteria": crit("a", "a", "b", "b", "tie"), "why": "x", "judge": "j1"},
        {"a": "c3", "b": "c4", "criteria": crit("a", "a", "a", "b", "b"), "why": "x", "judge": "j1"},
    ])
    st = T.standings(tmp_path)
    assert st["next"] == "rule" and st["open_round"]["missing"] == []
    assert st["open_round"]["split"] == [{"a": "c1", "b": "c2", "criteria": crit("a", "a", "b", "b", "tie"),
                                          "won": {"a": 2, "b": 2}, "judges": 1}]
    assert {r["id"]: r["played"] for r in st["standings"]} == {"c1": 0, "c2": 0, "c3": 1, "c4": 1}
    with pytest.raises(T.RoundOpen) as exc:
        T.pair(tmp_path)
    assert "split" in exc.value.message and "tournament rule" in exc.value.fix
    summary, _ = T.rule(tmp_path, [{"a": "c2", "b": "c1", "winner": "a", "why": "c2's test is cheaper."}])
    assert summary["ruled"] == 1 and summary["split"] == []
    res = next(r for r in T.standings(tmp_path)["results"] if r["a"] == "c1")
    assert res["winner"] == "c2" and res["decided_by"] == "area-chair" and res["why"] == "c2's test is cheaper."
    assert T.standings(tmp_path)["next"] == "pair"
    T.pair(tmp_path)


def test_all_ties_is_an_even_split_and_the_chair_may_rule_a_tie(tmp_path):
    start(tmp_path)
    T.record(tmp_path, [{"a": "c1", "b": "c2", "criteria": crit(*["tie"] * 5), "why": "even", "judge": "j"}])
    assert T.standings(tmp_path)["next"] == "rule"
    T.rule(tmp_path, [{"a": "c1", "b": "c2", "winner": "tie", "why": "Neither separates."}])
    st = T.standings(tmp_path)
    assert st["next"] == "done" and {r["elo"] for r in st["standings"]} == {T.INITIAL}
    assert all(r["ties"] == 1 for r in st["standings"])


@pytest.mark.parametrize("ruling, problem", [
    ({"a": "c3", "b": "c4", "winner": "a", "why": "x"}, "not a split pair"),
    ({"a": "c1", "b": "c3", "winner": "a", "why": "x"}, "not a pair of round 1"),
    ({"a": "c1", "b": "c2", "winner": "maybe", "why": "x"}, "winner"),
    ({"a": "c1", "b": "c2", "winner": "a", "why": " "}, "no reason"),
])
def test_the_chair_rules_only_on_split_pairs(tmp_path, ruling, problem):
    start(tmp_path, n=4)
    T.record(tmp_path, [
        {"a": "c1", "b": "c2", "criteria": crit("a", "b", "tie", "tie", "tie"), "why": "x", "judge": "j"},
        {"a": "c3", "b": "c4", "criteria": crit(*["a"] * 5), "why": "x", "judge": "j"},
    ])
    with pytest.raises(UsageError) as exc:
        T.rule(tmp_path, [ruling])
    assert problem in exc.value.message
    assert T.load(tmp_path)["rounds"][0]["rulings"] == []


def test_judging_closes_with_the_chairs_ruling(tmp_path):
    start(tmp_path)
    T.record(tmp_path, [{"a": "c1", "b": "c2", "criteria": crit(*["tie"] * 5), "why": "x", "judge": "j1"}])
    T.rule(tmp_path, [{"a": "c1", "b": "c2", "winner": "b", "why": "y"}])
    with pytest.raises(UsageError, match="already ruled"):
        T.record(tmp_path, [{"a": "c1", "b": "c2", "criteria": crit(*["a"] * 5), "why": "x", "judge": "j2"}])


def test_elo_scores_the_pairs_result_not_the_vote_share(tmp_path):
    start(tmp_path)
    T.record(tmp_path, [
        {"a": "c1", "b": "c2", "criteria": crit("a", "a", "a", "b", "b"), "why": "x", "judge": "j1"},
        {"a": "c1", "b": "c2", "criteria": crit("a", "a", "a", "b", "b"), "why": "x", "judge": "j2"},
        {"a": "c1", "b": "c2", "criteria": crit("b", "b", "b", "a", "a"), "why": "x", "judge": "j3"},
    ])
    top = T.standings(tmp_path)["standings"][0]
    assert top["id"] == "c1" and top["elo"] == T.INITIAL + T.K / 2


def test_a_proposer_does_not_judge_a_pair_with_its_own_candidate(tmp_path):
    rnd = start(tmp_path, n=4, by={"c1": ["mathematician", "Cross-Pollinator"], "c4": "historian"})
    assert T.recused(T.load(tmp_path), "c1", "c2") == ["mathematician", "cross-pollinator"]
    with pytest.raises(UsageError) as exc:
        T.record(tmp_path, [{"a": "c1", "b": "c2", "criteria": crit(*["a"] * 5), "why": "x",
                             "judge": "mathematician"}])
    assert "recused" in exc.value.fix and "mathematician proposed" in exc.value.message
    T.record(tmp_path, [{"a": "c3", "b": "c4", "criteria": crit(*["a"] * 5), "why": "x", "judge": "mathematician"},
                        {"a": "c1", "b": "c2", "criteria": crit(*["a"] * 5), "why": "x", "judge": "historian"}])
    assert [p["a"] for p in rnd["pairs"]] == ["c1", "c3"]


def test_proposed_by_must_be_names(tmp_path):
    with pytest.raises(UsageError, match="proposed_by"):
        T.new(tmp_path, [{"id": "c1", "title": "x", "proposed_by": {"who": 1}}, {"id": "c2", "title": "y"}])


def test_a_format_1_tournament_keeps_its_recorded_result(tmp_path):
    """A file from before format 2 replays by its own rule, so its standings do not move."""
    state = {"format": 1, "created": "2026-12-13T00:00:00Z", "k": 32, "initial": 1000.0, "criteria": list(CRIT),
             "planned_rounds": 1, "candidates": cands(2),
             "rounds": [{"round": 1, "paired": "x", "bye": None, "pairs": [{"a": "c1", "b": "c2"}],
                         "judgments": [{"a": "c1", "b": "c2", "winner": w, "criteria": crit(*c), "why": "x",
                                        "judge": j} for j, w, c in DRY_RUN_C6_C7]}]}
    (tmp_path / T.FILE).write_text(json.dumps(state), encoding="utf-8")
    st = T.standings(tmp_path)
    assert st["format"] == 1 and st["results"][0]["winner"] == "c1" and st["results"][0]["decided_by"] == "votes"
    assert st["standings"][0]["elo"] == round(T.INITIAL + T.K * (4 / 7 - 0.5), 1)
    with pytest.raises(UsageError, match="format 1"):
        T.rule(tmp_path, [{"a": "c1", "b": "c2", "winner": "a", "why": "x"}])


def test_the_command_pairs_with_recusals_records_and_rules(cli, tmp_path, monkeypatch):
    folder = tmp_path / "idea"
    src = tmp_path / "c.json"
    src.write_text(json.dumps(cands(2, {"c2": ["mad-scientist"]})), encoding="utf-8")
    assert cli("tournament", "new", folder, "--candidates", src)[0] == 0
    code, out = cli("tournament", "pair", folder)
    assert code == 0 and out["data"]["pairs"][0]["recused"] == ["mad-scientist"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        [{"a": "c1", "b": "c2", "winner": "b", "criteria": crit("a", "a", "b", "b", "tie"), "why": "x",
          "judge": "historian"}])))
    code, out = cli("tournament", "record", folder)
    assert code == 2 and "so a tie" in out["error"]["message"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        [{"a": "c1", "b": "c2", "criteria": crit("a", "a", "b", "b", "tie"), "why": "x", "judge": "historian"}])))
    code, out = cli("tournament", "record", folder)
    assert code == 0 and out["data"]["split"][0]["won"] == {"a": 2, "b": 2}
    code, st = cli("tournament", "standings", folder)
    assert st["data"]["next"] == "rule" and st["data"]["open_round"]["pairs"][0]["recused"] == ["mad-scientist"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps([{"a": "c1", "b": "c2", "winner": "c1",
                                                              "why": "c1 is testable now."}])))
    code, out = cli("tournament", "rule", folder)
    assert code == 0 and out["data"]["results"][0]["winner"] == "c1"
    assert cli("tournament", "standings", folder)[1]["data"]["next"] == "done"
