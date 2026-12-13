"""tournament.py: Swiss pairing, Elo, judgments from several personas, and the command."""
import io
import json
import sys

import pytest

from brutal_scholar import tournament as T
from brutal_scholar.errors import NotFound, UsageError

ALL = {c: "a" for c in T.CRITERIA}


def cands(n):
    return [{"id": f"c{i}", "title": f"Candidate {i}"} for i in range(1, n + 1)]


def verdict(strength, a, b):
    sa, sb = strength[a], strength[b]
    return "a" if sa > sb else "b" if sb > sa else "tie"


def judge_round(folder, rnd, strength, judges=("panel",)):
    results, even = [], []
    for p in rnd["pairs"]:
        w = verdict(strength, p["a"], p["b"])
        for j in judges:
            results.append({"a": p["a"], "b": p["b"], "winner": w, "criteria": {c: w for c in T.CRITERIA},
                            "why": f"{j} preferred the stronger one.", "judge": j})
        if w == "tie":          # every criterion tied: an even split, which the area chair rules
            even.append({"a": p["a"], "b": p["b"], "winner": "tie", "why": "Equally strong."})
    out = T.record(folder, results)
    if even:
        T.rule(folder, even)
    return out


def run_all(folder, n, strength=None, judges=("panel",)):
    """Pair and judge every planned round; returns the pairings and byes seen."""
    strength = strength or {f"c{i}": n - i for i in range(1, n + 1)}
    T.new(folder, cands(n))
    seen, byes = [], []
    while True:
        st = T.standings(folder)
        if st["complete"]:
            return seen, byes, st
        rnd, _ = T.pair(folder)
        seen += [frozenset((p["a"], p["b"])) for p in rnd["pairs"]]
        byes.append(rnd["bye"])
        judge_round(folder, rnd, strength, judges)


@pytest.mark.parametrize("n, rounds", [(2, 1), (3, 3), (4, 3), (5, 4), (6, 4), (8, 4), (9, 5), (10, 5),
                                       (16, 5), (17, 6), (32, 6)])
def test_planned_rounds_are_ceil_log2_plus_one_within_what_avoids_repeats(n, rounds):
    assert T.planned_rounds(n) == rounds


@pytest.mark.parametrize("n", range(2, 17))
def test_every_size_completes_its_planned_rounds_without_a_repeat_pairing(tmp_path, n):
    seen, byes, st = run_all(tmp_path, n)
    assert len(seen) == len(set(seen)), "no pair meets twice"
    assert st["rounds_complete"] == T.planned_rounds(n) and st["next"] == "done"
    if n % 2:
        assert len(byes) == len(set(byes)) and None not in byes, "one bye per round, never twice to one"
    else:
        assert byes == [None] * len(byes)
    for row in st["standings"]:
        assert row["played"] + row["byes"] == T.planned_rounds(n)


@pytest.mark.parametrize("n", [6, 10])
def test_six_and_ten_candidates_and_the_dominant_one_ends_first(tmp_path, n):
    strength = {f"c{i}": i for i in range(1, n + 1)}           # the last listed is the strongest
    _seen, _byes, st = run_all(tmp_path, n, strength)
    top = st["standings"][0]
    assert top["id"] == f"c{n}" and top["losses"] == 0 and top["wins"] == T.planned_rounds(n)
    assert top["criteria"]["defensibility"]["won"] == top["wins"]
    assert st["standings"][-1]["elo"] < T.INITIAL < top["elo"]


def test_round_one_pairs_neighbours_in_input_order_and_later_rounds_pair_equal_scores(tmp_path):
    T.new(tmp_path, cands(6))
    rnd, _ = T.pair(tmp_path)
    assert [(p["a"], p["b"]) for p in rnd["pairs"]] == [("c1", "c2"), ("c3", "c4"), ("c5", "c6")]
    T.record(tmp_path, [{"a": "c1", "b": "c2", "winner": "a", "criteria": ALL, "why": "x"},
                        {"a": "c3", "b": "c4", "winner": "a", "criteria": ALL, "why": "x"},
                        {"a": "c5", "b": "c6", "winner": "a", "criteria": ALL, "why": "x"}])
    rnd, _ = T.pair(tmp_path)
    winners, losers = {"c1", "c3", "c5"}, {"c2", "c4", "c6"}
    pairs = [{p["a"], p["b"]} for p in rnd["pairs"]]
    assert sum(1 for p in pairs if p <= winners) == 1 and sum(1 for p in pairs if p <= losers) == 1


def test_one_game_moves_elo_by_sixteen_from_equal_ratings(tmp_path):
    T.new(tmp_path, cands(2))
    T.pair(tmp_path)
    T.record(tmp_path, [{"a": "c1", "b": "c2", "winner": "a", "criteria": ALL, "why": "x"}])
    st = T.standings(tmp_path)
    assert [(r["id"], r["elo"]) for r in st["standings"]] == [("c1", 1016.0), ("c2", 984.0)]
    assert st["complete"] and st["next"] == "done"


def test_expected_score_formula():
    assert T.expected(1000, 1000) == 0.5
    assert round(T.expected(1200, 1000), 4) == round(1 / (1 + 10 ** (-200 / 400)), 4)


def test_ties_count_half_and_share_a_rank(tmp_path):
    T.new(tmp_path, cands(4))
    while not T.standings(tmp_path)["complete"]:
        rnd, _ = T.pair(tmp_path)
        T.record(tmp_path, [{"a": p["a"], "b": p["b"], "winner": "tie", "criteria": {c: "tie" for c in T.CRITERIA},
                             "why": "even"} for p in rnd["pairs"]])
        # Every criterion tied is an even split: the area chair rules, here a tie.
        T.rule(tmp_path, [{"a": p["a"], "b": p["b"], "winner": "tie", "why": "even"} for p in rnd["pairs"]])
    st = T.standings(tmp_path)
    assert {r["elo"] for r in st["standings"]} == {T.INITIAL}
    assert [r["rank"] for r in st["standings"]] == [1, 1, 1, 1] and st["shared_ranks"] == [1]
    assert all(r["ties"] == 3 and r["score"] == 1.5 for r in st["standings"])


def test_several_judges_win_by_the_majority_on_each_criterion_then_by_more_criteria(tmp_path):
    T.new(tmp_path, cands(2))
    T.pair(tmp_path)
    crit = {"distance": "a", "feasibility": "b", "impact": "a", "fun": "tie", "defensibility": "a"}
    T.record(tmp_path, [
        {"a": "c1", "b": "c2", "winner": "a", "criteria": crit, "why": "x", "judge": "mathematician"},
        {"a": "c1", "b": "c2", "criteria": {**crit, "impact": "b"}, "why": "y", "judge": "historian"},
        {"a": "c1", "b": "c2", "winner": "b", "criteria": {**crit, "fun": "b", "distance": "b", "defensibility": "b"},
         "why": "z", "judge": "reviewer-2"},
    ])
    st = T.standings(tmp_path)
    c1 = st["standings"][0]
    assert c1["id"] == "c1" and c1["wins"] == 1
    assert c1["elo"] == T.INITIAL + T.K / 2, "Elo scores the pair's result"
    assert c1["criteria"]["distance"]["won"] == 1 and c1["criteria"]["feasibility"]["lost"] == 1
    assert c1["criteria"]["fun"]["lost"] == 1, "fun: tie, tie, b gives b the majority share"
    assert c1["opponents"] == [{"id": "c2", "round": 1, "result": "won", "judges": 3}]
    assert st["results"][0]["won"] == {"a": 3, "b": 2} and st["results"][0]["dissent"] == ["historian", "reviewer-2"]


def test_odd_count_gives_the_bye_to_the_lowest_placed_who_has_not_had_one(tmp_path):
    T.new(tmp_path, cands(5))
    rnd, _ = T.pair(tmp_path)
    assert rnd["bye"] == "c5"
    judge_round(tmp_path, rnd, {f"c{i}": 5 - i for i in range(1, 6)})
    rnd, _ = T.pair(tmp_path)
    assert rnd["bye"] != "c5"
    st = T.standings(tmp_path)
    assert next(r for r in st["standings"] if r["id"] == "c5")["byes"] == 1


def test_pair_is_refused_while_a_result_is_missing_and_standings_list_the_open_pairs(tmp_path):
    T.new(tmp_path, cands(4))
    rnd, _ = T.pair(tmp_path)
    T.record(tmp_path, [{"a": "c1", "b": "c2", "winner": "a", "criteria": ALL, "why": "x"}])
    with pytest.raises(T.RoundOpen) as exc:
        T.pair(tmp_path)
    assert "1 of 2" in exc.value.message and exc.value.fix
    st = T.standings(tmp_path)
    assert st["next"] == "record" and st["open_round"]["missing"] == [{"a": "c3", "b": "c4"}]
    assert not st["complete"]


def test_a_result_given_the_other_way_round_is_turned_to_the_pairs_order(tmp_path):
    T.new(tmp_path, cands(2))
    T.pair(tmp_path)
    T.record(tmp_path, [{"a": "c2", "b": "c1", "winner": "a",
                         "criteria": {"distance": "a", "feasibility": "b", "impact": "a", "fun": "tie",
                                      "defensibility": "tie"}, "why": "x"}])
    state = T.load(tmp_path)
    j = state["rounds"][0]["judgments"][0]
    assert (j["a"], j["b"], j["winner"]) == ("c1", "c2", "b")
    assert j["criteria"] == {"distance": "b", "feasibility": "a", "impact": "b", "fun": "tie", "defensibility": "tie"}
    assert T.standings(tmp_path)["standings"][0]["id"] == "c2"


def test_a_winner_may_be_named_by_id(tmp_path):
    T.new(tmp_path, cands(2))
    T.pair(tmp_path)
    T.record(tmp_path, [{"a": "c1", "b": "c2", "winner": "c2", "why": "x",
                         "criteria": {"distance": "c2", "feasibility": "c2", "impact": "c1", "fun": "tie",
                                      "defensibility": "tie"}}])
    j = T.load(tmp_path)["rounds"][0]["judgments"][0]
    assert j["winner"] == "b" and j["criteria"]["impact"] == "a" and j["criteria"]["distance"] == "b"


@pytest.mark.parametrize("result, problem", [
    ({"a": "c1", "b": "c3", "winner": "a", "criteria": ALL, "why": "x"}, "not a pair of round 1"),
    ({"a": "c1", "b": "c2", "winner": "maybe", "criteria": ALL, "why": "x"}, "winner"),
    ({"a": "c1", "b": "c2", "winner": "a", "criteria": {"beauty": "a"}, "why": "x"}, "unknown criteria"),
    ({"a": "c1", "b": "c2", "winner": "a", "criteria": {**ALL, "fun": "x"}, "why": "x"}, "fun"),
    ({"a": "c1", "b": "c2", "winner": "b", "criteria": ALL, "why": "x"}, "own criteria"),
    ({"a": "c1", "b": "c2", "winner": "a", "criteria": {"fun": "a"}, "why": "x"}, "no verdict on distance"),
    ({"a": "c1", "b": "c2", "winner": "a", "criteria": ALL, "why": "  "}, "no reason"),
    ({"a": "c1", "b": "c2", "winner": "a", "criteria": "all a", "why": "x"}, "not an object"),
])
def test_a_bad_result_is_refused_and_nothing_is_recorded(tmp_path, result, problem):
    T.new(tmp_path, cands(4))
    T.pair(tmp_path)
    good = {"a": "c3", "b": "c4", "winner": "a", "criteria": ALL, "why": "fine"}
    with pytest.raises(UsageError) as exc:
        T.record(tmp_path, [good, result])
    assert problem in exc.value.message
    assert T.load(tmp_path)["rounds"][0]["judgments"] == []


def test_a_judge_may_not_judge_the_same_pair_twice(tmp_path):
    T.new(tmp_path, cands(2))
    T.pair(tmp_path)
    one = {"a": "c1", "b": "c2", "winner": "a", "criteria": ALL, "why": "x", "judge": "historian"}
    T.record(tmp_path, [one])
    with pytest.raises(UsageError, match="already judged"):
        T.record(tmp_path, [one])
    T.record(tmp_path, [{**one, "judge": "practitioner"}])
    assert len(T.load(tmp_path)["rounds"][0]["judgments"]) == 2


def test_record_before_any_round_is_refused(tmp_path):
    T.new(tmp_path, cands(2))
    with pytest.raises(T.RoundOpen) as exc:
        T.record(tmp_path, [{"a": "c1", "b": "c2", "winner": "a", "criteria": ALL, "why": "x"}])
    assert exc.value.code == "NO_ROUND"


def test_no_pairing_is_left_after_two_candidates_have_met(tmp_path):
    T.new(tmp_path, cands(2))
    T.pair(tmp_path)
    T.record(tmp_path, [{"a": "c1", "b": "c2", "winner": "a", "criteria": ALL, "why": "x"}])
    with pytest.raises(T.NoPairing) as exc:
        T.pair(tmp_path)
    assert "standings" in exc.value.fix


def test_an_extra_round_after_the_plan_is_allowed_with_a_warning(tmp_path):
    run_all(tmp_path, 4)
    with pytest.raises(T.NoPairing):        # 4 candidates, 3 rounds: everyone has met everyone
        T.pair(tmp_path)
    run_all(tmp_path / "six", 6)
    rnd, warnings = T.pair(tmp_path / "six")
    assert rnd["round"] == 5 and "extra round" in warnings[0]


def test_the_same_inputs_give_the_same_tournament(tmp_path):
    strength = {"c1": 3, "c2": 9, "c3": 1, "c4": 9, "c5": 5, "c6": 2, "c7": 7}
    one = run_all(tmp_path / "one", 7, strength)
    two = run_all(tmp_path / "two", 7, strength)
    assert one[0] == two[0] and one[1] == two[1]
    strip = lambda st: [{k: v for k, v in r.items()} for r in st["standings"]]  # noqa: E731
    assert strip(one[2]) == strip(two[2])


@pytest.mark.parametrize("raw, problem", [
    ([{"id": "c1", "title": "x"}], "2 to 32"),
    ([{"id": "c1", "title": "x"}, {"id": "c1", "title": "y"}], "used twice"),
    ([{"id": "c1", "title": "x"}, {"id": "C1", "title": "y"}], "used twice"),
    ([{"id": "c1", "title": "x"}, {"id": "a", "title": "y"}], "not a, b or tie"),
    ([{"id": "c1", "title": "x"}, {"id": "bad id", "title": "y"}], "Ids are"),
    ([{"id": "c1", "title": "x"}, {"id": "c2", "title": ""}], "no title"),
    ({"not": "a list"}, "JSON list"),
])
def test_new_refuses_bad_candidates(tmp_path, raw, problem):
    with pytest.raises(UsageError) as exc:
        T.new(tmp_path, raw)
    assert problem in (exc.value.message + exc.value.fix)
    assert not (tmp_path / "tournament.json").exists()


def test_new_keeps_extra_fields_and_accepts_a_wrapped_list(tmp_path):
    state = T.new(tmp_path, {"candidates": [{"id": "seed", "title": "The seed", "by": "seed"},
                                            {"id": "c1", "title": "Bolder", "proposed_by": "mad-scientist"}]})
    assert state["candidates"][0]["by"] == "seed" and state["planned_rounds"] == 1
    assert state["candidates"][1]["proposed_by"] == ["mad-scientist"] and state["format"] == 2


def test_new_refuses_to_overwrite_without_replace(tmp_path):
    T.new(tmp_path, cands(3))
    with pytest.raises(UsageError, match="already exists"):
        T.new(tmp_path, cands(4))
    assert len(T.new(tmp_path, cands(4), replace=True)["candidates"]) == 4


def test_pair_and_record_without_a_tournament_say_how_to_start(tmp_path):
    with pytest.raises(NotFound) as exc:
        T.pair(tmp_path)
    assert "tournament new" in exc.value.fix


def test_a_damaged_file_is_reported(tmp_path):
    (tmp_path / "tournament.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(Exception) as exc:
        T.pair(tmp_path)
    assert getattr(exc.value, "code", "") == "BAD_TOURNAMENT"


# -- through the command ------------------------------------------------------------------------------

def test_the_tournament_command_end_to_end(cli, tmp_path, monkeypatch):
    folder = tmp_path / "ideas" / "idea-0001"
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(cands(6))))
    code, out = cli("tournament", "new", folder, "--candidates", "-")
    assert code == 0 and out["data"]["planned_rounds"] == 4 and len(out["data"]["candidates"]) == 6
    assert (folder / "tournament.json").is_file()
    code, out = cli("tournament", "new", folder, "--candidates", "-")
    assert code == 2
    while True:
        _, st = cli("tournament", "standings", folder)
        if st["data"]["next"] == "done":
            break
        code, out = cli("tournament", "pair", folder)
        assert code == 0 and out["data"]["pairs"][0]["a_title"].startswith("Candidate")
        judgments = [{"a": p["a"], "b": p["b"], "winner": "a", "criteria": ALL, "why": "a is sharper",
                      "judge": name} for p in out["data"]["pairs"] for name in ("historian", "reviewer-2")]
        src = folder / f"round-{out['data']['round']}-judgments.json"
        src.write_text(json.dumps(judgments), encoding="utf-8")
        code, rec = cli("tournament", "record", folder, "--from", src)
        assert code == 0 and rec["data"]["missing"] == [] and rec["data"]["recorded"] == 6
    assert st["data"]["complete"] is True and st["data"]["rounds_complete"] == 4
    assert st["data"]["standings"][0]["rank"] == 1


def test_the_command_reports_an_open_round_and_bad_json(cli, tmp_path, monkeypatch):
    src = tmp_path / "c.json"
    src.write_text(json.dumps(cands(4)), encoding="utf-8")
    assert cli("tournament", "new", tmp_path, "--candidates", src)[0] == 0
    assert cli("tournament", "pair", tmp_path)[0] == 0
    code, out = cli("tournament", "pair", tmp_path)
    assert code == 1 and out["error"]["code"] == "ROUND_OPEN" and out["error"]["fix"]
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    code, out = cli("tournament", "record", tmp_path)
    assert code == 2 and "not JSON" in out["error"]["message"]
    code, out = cli("tournament", "pair", tmp_path / "elsewhere")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND"
