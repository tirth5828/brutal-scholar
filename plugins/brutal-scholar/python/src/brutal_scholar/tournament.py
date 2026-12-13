"""A Swiss tournament with Elo ratings over idea candidates. WORKSTREAM C owns this file.

The persona panel does the judging; this keeps the schedule and the arithmetic, in
`<dir>/tournament.json`. The file holds the inputs only (candidates, pairings, judgments,
the area chair's rulings); ratings and tallies are replayed from them, so the same inputs
always give the same result.

- A pair's winner is computed here, never taken from a judge (format 2). Each judge gives a
  verdict on every criterion. Per criterion the majority of the judges wins (a tie counts
  for neither side; an even split is a tie); then the candidate that won more criteria wins
  the pair. When both won as many criteria, the pair is split and waits for the area
  chair's ruling (`rule`): a, b or tie. A judge's own `winner`, when given, must be the side
  that won more of that judge's criteria (tie when even), or the judgment is refused.
- Recusal: a candidate may name its proposers (`proposed_by`); none of them judges a pair
  with that candidate in it.
- Elo: K = 32, start 1000, expected score 1 / (1 + 10^((Rb - Ra) / 400)); a pair scores
  its result: a win 1, a tie 0.5, a loss 0.
- Format 1 (files made before format 2) is replayed by its own rule, so its record does not
  change: a pair's winner was the judges' majority of `winner` votes, and Elo scored their share.
- Swiss: candidates are ordered by score (a win 1, a tie 0.5, a bye 1), then rating, then
  input order, and paired with the nearest one they have not met. A bye goes to the
  lowest-placed candidate that has not had one. Of the pairings in that order, the first
  is taken whose remaining planned rounds can still be played without a repeat, so the
  schedule never runs into a dead end.
- Rounds planned: ceil(log2 n) + 1, never more than a schedule without repeats allows.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from pathlib import Path

from .errors import BSError, NotFound, UsageError

FILE = "tournament.json"
FORMAT = 2                     # 2: the command computes each pair's winner from the criteria
CHAIR = "area-chair"
K = 32
INITIAL = 1000.0
CRITERIA = ("distance", "feasibility", "impact", "fun", "defensibility")
VERDICTS = ("a", "b", "tie")
MIN_CANDIDATES, MAX_CANDIDATES = 2, 32
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
_SEARCH_BUDGET = 200_000


class RoundOpen(BSError):
    code = "ROUND_OPEN"


class NoPairing(BSError):
    code = "NO_PAIRING"


def planned_rounds(n: int) -> int:
    """ceil(log2 n) + 1, capped by the most rounds possible without a repeat (n - 1 even, n odd)."""
    if n < 2:
        return 0
    return min(math.ceil(math.log2(n)) + 1, n - 1 if n % 2 == 0 else n)


def expected(ra: float, rb: float) -> float:
    return 1.0 / (1.0 + 10 ** ((rb - ra) / 400.0))


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def path_of(folder) -> Path:
    return Path(folder).expanduser() / FILE


# -- reading and writing -----------------------------------------------------------------------------

def load(folder) -> dict:
    from .fsutil import read_json
    p = path_of(folder)
    try:
        state = read_json(p, default=None)
    except ValueError as exc:
        raise BSError(f"{p.name} does not parse: {exc}", "Restore it from the data folder's history, or start "
                      "again with `brutal-scholar tournament new <dir> --candidates <file> --replace`.",
                      code="BAD_TOURNAMENT") from None
    if state is None:
        raise NotFound(f"There is no tournament in {show_path(folder)}.",
                       "Start one with `brutal-scholar tournament new <dir> --candidates <file>`.")
    if not isinstance(state, dict) or not isinstance(state.get("candidates"), list) \
            or not isinstance(state.get("rounds"), list):
        raise BSError(f"{p.name} is not a tournament file.", "Start again with `brutal-scholar tournament new "
                      "<dir> --candidates <file> --replace`.", code="BAD_TOURNAMENT")
    return state


def save(folder, state: dict) -> None:
    from .fsutil import write_json_atomic
    write_json_atomic(path_of(folder), state)


def show_path(folder) -> str:
    return str(Path(folder)).replace("\\", "/")


# -- new ---------------------------------------------------------------------------------------------

def check_candidates(raw) -> list[dict]:
    from .safety import clean
    if isinstance(raw, dict) and "candidates" in raw:
        raw = raw["candidates"]
    if not isinstance(raw, list):
        raise UsageError("The candidates must be a JSON list of {id, title}.",
                         'For example: [{"id": "c1", "title": "..."}, {"id": "c2", "title": "..."}]')
    if not MIN_CANDIDATES <= len(raw) <= MAX_CANDIDATES:
        raise UsageError(f"A tournament needs {MIN_CANDIDATES} to {MAX_CANDIDATES} candidates, not {len(raw)}.",
                         "Pass between 2 and 32 candidates (the idea path uses 6 to 10).")
    out, seen = [], set()
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise UsageError(f"Candidate {i} is not an object.", 'Each candidate is {"id": ..., "title": ...}.')
        cid = str(item.get("id") or "").strip()
        if not _ID.match(cid) or cid.lower() in VERDICTS:
            raise UsageError(f"Candidate {i} has the id {cid!r}.",
                             "Ids are 1 to 48 letters, digits, dots, dashes or underscores, and not a, b or tie.")
        if cid.casefold() in seen:
            raise UsageError(f"The id {cid!r} is used twice.", "Give every candidate its own id.")
        seen.add(cid.casefold())
        title = clean(item.get("title"), 300)
        if not title:
            raise UsageError(f"Candidate {cid} has no title.", "Give every candidate a short title.")
        cand = {**item, "id": cid, "title": title}
        if "proposed_by" in item:
            cand["proposed_by"] = _names(item.get("proposed_by"), f"Candidate {cid}'s proposed_by")
        out.append(cand)
    return out


def _names(raw, what: str) -> list[str]:
    """A list of persona names from a list or a comma-separated string, lower case, no repeats."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise UsageError(f"{what} is not a list of persona names.",
                         'For example: "proposed_by": ["mathematician", "cross-pollinator"].')
    return list(dict.fromkeys(x.strip().lower() for x in raw if x.strip()))


def recused(state: dict, a: str, b: str) -> list[str]:
    """The personas that may not judge a against b: whoever proposed either."""
    by_id = {c["id"]: c for c in state["candidates"]}
    return list(dict.fromkeys([*by_id.get(a, {}).get("proposed_by", []), *by_id.get(b, {}).get("proposed_by", [])]))


def new(folder, raw_candidates, replace: bool = False) -> dict:
    candidates = check_candidates(raw_candidates)
    p = path_of(folder)
    if p.exists() and not replace:
        raise UsageError(f"{show_path(p)} already exists.",
                         "Keep it and go on with `tournament pair`, or start again with --replace.")
    state = {"format": FORMAT, "created": _now(), "k": K, "initial": INITIAL, "criteria": list(CRITERIA),
             "planned_rounds": planned_rounds(len(candidates)), "candidates": candidates, "rounds": []}
    save(folder, state)
    return state


# -- replay: ratings and tallies from the stored judgments ------------------------------------------

def _score_a(verdict: str) -> float:
    return {"a": 1.0, "tie": 0.5, "b": 0.0}[verdict]


def _majority(verdicts: list[str]) -> str:
    share = sum(_score_a(v) for v in verdicts) / len(verdicts)
    return "a" if share > 0.5 else "b" if share < 0.5 else "tie"


def count_winner(criteria: dict) -> str:
    """The side that won more of these criteria; tie when both won as many."""
    won_a = sum(1 for v in criteria.values() if v == "a")
    won_b = sum(1 for v in criteria.values() if v == "b")
    return "a" if won_a > won_b else "b" if won_b > won_a else "tie"


def _blank(cand: dict, index: int) -> dict:
    return {"id": cand["id"], "title": cand["title"], "index": index, "elo": INITIAL, "score": 0.0,
            "wins": 0, "losses": 0, "ties": 0, "byes": 0, "played": 0,
            "criteria": {c: {"won": 0, "lost": 0, "tied": 0} for c in CRITERIA}, "opponents": []}


def _fmt(state: dict) -> int:
    try:
        return int(state.get("format") or 1)
    except (TypeError, ValueError):
        return 1


def _judgments(rnd: dict, pair: dict) -> list[dict]:
    return [j for j in rnd.get("judgments", []) if j["a"] == pair["a"] and j["b"] == pair["b"]]


def _ruling(rnd: dict, pair: dict) -> dict | None:
    return next((r for r in rnd.get("rulings", []) if r["a"] == pair["a"] and r["b"] == pair["b"]), None)


def outcome(state: dict, rnd: dict, pair: dict) -> dict | None:
    """How a judged pair came out, or None while no judge has judged it.

    {"criteria": {c: a|b|tie}, "won": {"a": n, "b": n}, "result": a|b|tie|split,
     "decided_by": criteria|area-chair|votes|None, "judges": n, "dissent": [judges whose own count differs]}
    """
    js = _judgments(rnd, pair)
    if not js:
        return None
    criteria = {}
    for c in CRITERIA:
        votes = [j["criteria"][c] for j in js if c in j.get("criteria", {})]
        if votes:
            criteria[c] = _majority(votes)
    won = {"a": sum(1 for v in criteria.values() if v == "a"), "b": sum(1 for v in criteria.values() if v == "b")}
    if _fmt(state) < 2:                         # format 1: the judges' own winners, by majority
        result, decided_by = _majority([j["winner"] for j in js]), "votes"
    elif won["a"] != won["b"]:
        result, decided_by = ("a" if won["a"] > won["b"] else "b"), "criteria"
    else:
        ruling = _ruling(rnd, pair)
        result, decided_by = (ruling["winner"], CHAIR) if ruling else ("split", None)
    dissent = [] if result == "split" else [j["judge"] for j in js if j["winner"] != result]
    return {"criteria": criteria, "won": won, "result": result, "decided_by": decided_by, "judges": len(js),
            "dissent": dissent}


def replay(state: dict) -> dict:
    """{id: stats} after every decided pair, in round order. Open and split pairs count for nothing yet."""
    stats = {c["id"]: _blank(c, i) for i, c in enumerate(state["candidates"])}
    legacy = _fmt(state) < 2
    for rnd in state["rounds"]:
        if rnd.get("bye"):
            stats[rnd["bye"]]["byes"] += 1
            stats[rnd["bye"]]["score"] += 1.0
        for pair in rnd["pairs"]:
            out = outcome(state, rnd, pair)
            if out is None or out["result"] == "split":
                continue
            js = _judgments(rnd, pair)
            a, b = stats[pair["a"]], stats[pair["b"]]
            winner = out["result"]
            s_a = sum(_score_a(j["winner"]) for j in js) / len(js) if legacy else _score_a(winner)
            delta = K * (s_a - expected(a["elo"], b["elo"]))
            a["elo"] += delta
            b["elo"] -= delta
            for me, other, mine in ((a, b, "a"), (b, a, "b")):
                me["played"] += 1
                result = "tied" if winner == "tie" else "won" if winner == mine else "lost"
                me[{"won": "wins", "lost": "losses", "tied": "ties"}[result]] += 1
                me["score"] += {"won": 1.0, "tied": 0.5, "lost": 0.0}[result]
                me["opponents"].append({"id": other["id"], "round": rnd["round"], "result": result,
                                        "judges": len(js)})
            for c, w in out["criteria"].items():
                for me, mine in ((a, "a"), (b, "b")):
                    me["criteria"][c]["tied" if w == "tie" else "won" if w == mine else "lost"] += 1
    return stats


def _judged(rnd: dict, pair: dict) -> int:
    return len(_judgments(rnd, pair))


def _open_pairs(rnd: dict) -> list[dict]:
    return [p for p in rnd["pairs"] if not _judged(rnd, p)]


def _split_pairs(state: dict, rnd: dict) -> list[dict]:
    """Judged pairs whose criteria came out even, with no ruling from the area chair yet."""
    out = []
    for p in rnd["pairs"]:
        o = outcome(state, rnd, p)
        if o is not None and o["result"] == "split":
            out.append({"a": p["a"], "b": p["b"], "criteria": o["criteria"], "won": o["won"], "judges": o["judges"]})
    return out


def _unfinished(state: dict, rnd: dict) -> bool:
    return bool(_open_pairs(rnd) or _split_pairs(state, rnd))


def results(state: dict) -> list[dict]:
    """Every decided pair, round by round, with the criteria, the deciding rule and the dissenting judges."""
    out = []
    for rnd in state["rounds"]:
        for p in rnd["pairs"]:
            o = outcome(state, rnd, p)
            if o is None or o["result"] == "split":
                continue
            ruling = _ruling(rnd, p) if o["decided_by"] == CHAIR else None
            out.append({"round": rnd["round"], "a": p["a"], "b": p["b"],
                        "winner": {"a": p["a"], "b": p["b"]}.get(o["result"], "tie"), **o,
                        "why": ruling["why"] if ruling else None})
    return out


# -- pair --------------------------------------------------------------------------------------------

def _order(stats: dict) -> list[str]:
    return [s["id"] for s in sorted(stats.values(), key=lambda s: (-s["score"], -round(s["elo"], 6), s["index"]))]


def _matchings(pool: list[str], met: set, budget: list[int]):
    """Every pairing of the pool with no repeat, best first: each with the nearest one it has not met."""
    if not pool:
        yield []
        return
    first = pool[0]
    for j in range(1, len(pool)):
        budget[0] -= 1
        if budget[0] < 0:
            return
        opp = pool[j]
        if frozenset((first, opp)) in met:
            continue
        for rest in _matchings(pool[1:j] + pool[j + 1:], met, budget):
            yield [(first, opp)] + rest


def _rounds(order: list[str], met: set, had_bye: set, budget: list[int]):
    """Every possible next round as (pairs, bye), best first. The bye goes to the lowest placed first."""
    if len(order) % 2 == 0:
        for pairs in _matchings(order, met, budget):
            yield pairs, None
        return
    for bye in reversed(order):
        if bye not in had_bye:
            for pairs in _matchings([c for c in order if c != bye], met, budget):
                yield pairs, bye


def _completes(order: list[str], met: set, had_bye: set, left: int, budget: list[int]) -> bool:
    """Whether `left` more rounds can follow without a repeat pairing or a second bye.

    Any completion will do: at the next round this one is still on offer, so pairing never runs
    into a dead end before the planned rounds are done. A search that runs out of budget says yes.
    """
    if left <= 0:
        return True
    for pairs, bye in _rounds(order, met, had_bye, budget):
        if _completes(order, met | {frozenset(p) for p in pairs}, had_bye | ({bye} if bye else set()),
                      left - 1, budget):
            return True
        if budget[0] < 0:
            return True
    return budget[0] < 0


def next_pairing(state: dict) -> tuple[list[tuple[str, str]], str | None]:
    """The next round's pairs and bye, or NoPairing when every option repeats a pairing or a bye.

    The Swiss choice is the first pairing in score order whose remaining planned rounds can
    still be played without repeats.
    """
    stats = replay(state)
    order = _order(stats)
    met = {frozenset((p["a"], p["b"])) for r in state["rounds"] for p in r["pairs"]}
    had_bye = {s["id"] for s in stats.values() if s["byes"]}
    planned = state.get("planned_rounds") or planned_rounds(len(order))
    left = planned - len(state["rounds"]) - 1
    budget = [_SEARCH_BUDGET]
    first = None
    for pairs, bye in _rounds(order, met, had_bye, budget):
        first = first or (pairs, bye)
        ahead = [_SEARCH_BUDGET]
        if _completes(sorted(order), met | {frozenset(p) for p in pairs}, had_bye | ({bye} if bye else set()),
                      left, ahead):
            return pairs, bye
        if budget[0] < 0:
            break
    if first:
        return first
    raise NoPairing("No next round is possible without a repeat pairing or a second bye.",
                    "The tournament has run as far as it can: read `brutal-scholar tournament standings`.")


def pair(folder) -> tuple[dict, list[str]]:
    """Pair the next round and save it. Returns (round, warnings)."""
    state = load(folder)
    warnings = []
    if state["rounds"]:
        last = state["rounds"][-1]
        missing = _open_pairs(last)
        if missing:
            raise RoundOpen(f"Round {last['round']} still has {len(missing)} of {len(last['pairs'])} pairs "
                            "with no result.",
                            "Record them with `brutal-scholar tournament record <dir> --from <file>`; "
                            "`tournament standings` lists them under open_round.")
        split = _split_pairs(state, last)
        if split:
            raise RoundOpen(f"Round {last['round']} has {len(split)} split pairs (both candidates won as many "
                            "criteria) with no ruling from the area chair.",
                            "Have the area chair rule on them with `brutal-scholar tournament rule <dir> --from "
                            "<file>`; `tournament standings` lists them under open_round.split.")
    planned = state.get("planned_rounds") or planned_rounds(len(state["candidates"]))
    if len(state["rounds"]) >= planned:
        warnings.append(f"The planned {planned} rounds are complete; this is an extra round.")
    pairs, bye = next_pairing(state)
    rnd = {"round": len(state["rounds"]) + 1, "paired": _now(), "pairs": [{"a": a, "b": b} for a, b in pairs],
           "bye": bye, "judgments": [], "rulings": []}
    state["rounds"].append(rnd)
    save(folder, state)
    return rnd, warnings


# -- record ------------------------------------------------------------------------------------------

def _verdict(value, a: str, b: str, what: str) -> str:
    v = str(value or "").strip()
    if v.lower() in VERDICTS:
        return v.lower()
    if v == a:
        return "a"
    if v == b:
        return "b"
    raise UsageError(f"{what} is {value!r}.", f"Use a, b or tie (or the id {a} or {b}).")


def _flip(v: str) -> str:
    return {"a": "b", "b": "a", "tie": "tie"}[v]


_CRITERIA_FIX = "Give criteria as {" + ", ".join(f'"{c}": "a|b|tie"' for c in CRITERIA) + "}: all five."


def _current_round(state: dict, raw, what: str) -> tuple[list, dict]:
    if isinstance(raw, dict):
        raw = raw.get("results", raw.get("judgments", raw.get("rulings", [raw])))
    if not isinstance(raw, list) or not raw:
        raise UsageError(f"The {what} must be a non-empty JSON list.",
                         'Each judgment is {"a", "b", "criteria": {...}, "why", "judge"}; '
                         'each ruling is {"a", "b", "winner": "a|b|tie", "why"}.')
    if not state["rounds"]:
        raise RoundOpen("No round has been paired yet.", "Pair one with `brutal-scholar tournament pair <dir>`.",
                        code="NO_ROUND")
    return raw, state["rounds"][-1]


def _oriented(item: dict, rnd: dict, label: str) -> tuple[str, str, bool]:
    """(a, b, flipped): the item's pair as the round holds it."""
    pairs = {(p["a"], p["b"]) for p in rnd["pairs"]}
    a, b = str(item.get("a") or "").strip(), str(item.get("b") or "").strip()
    if (a, b) in pairs:
        return a, b, False
    if (b, a) in pairs:
        return b, a, True
    raise UsageError(f"{label} is for {a} against {b}, which is not a pair of round {rnd['round']}.",
                     "Record only the pairs `tournament pair` gave for this round.")


def check_results(state: dict, raw) -> tuple[list[dict], list[str]]:
    """The judgments as stored (oriented like the round's pairs), and warnings. Raises on any bad one.

    Every criterion needs a verdict. The judge's `winner` is computed from its criteria (the side
    that won more, tie when even); a `winner` given that says otherwise is refused.
    """
    from .safety import clean
    raw, rnd = _current_round(state, raw, "results")
    legacy = _fmt(state) < 2
    taken = {(j["a"], j["b"], j["judge"]) for j in rnd.get("judgments", [])}
    out, warnings = [], []
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise UsageError(f"Result {i} is not an object.", "Each result is a JSON object.")
        a, b, flip = _oriented(item, rnd, f"Result {i}")
        orient = (lambda v: _flip(v)) if flip else (lambda v: v)
        judge = clean(item.get("judge"), 64) or "panel"
        who = f"Result {i} ({judge}, {a} against {b})"
        crit_raw = item.get("criteria") or {}
        if not isinstance(crit_raw, dict):
            raise UsageError(f"{who}: criteria is not an object.", _CRITERIA_FIX)
        unknown = [c for c in crit_raw if c not in CRITERIA]
        if unknown:
            raise UsageError(f"{who} names unknown criteria: {', '.join(map(str, unknown))}.",
                             f"The criteria are {', '.join(CRITERIA)}.")
        criteria = {c: orient(_verdict(crit_raw[c], item.get("a"), item.get("b"), f"{who}: {c}"))
                    for c in CRITERIA if c in crit_raw}
        missing = [c for c in CRITERIA if c not in criteria]
        if missing:
            raise UsageError(f"{who} gives no verdict on {', '.join(missing)}.", _CRITERIA_FIX)
        counted = count_winner(criteria)
        given = item.get("winner")
        winner = counted
        if given not in (None, ""):
            stated = orient(_verdict(given, item.get("a"), item.get("b"), f"{who}: winner"))
            if stated != counted:
                won_a = sum(1 for v in criteria.values() if v == "a")
                won_b = sum(1 for v in criteria.values() if v == "b")
                raise UsageError(f"{who}: the winner given is {_side(stated, a, b)}, but its own criteria give "
                                 f"{a} {won_a} and {b} {won_b}, so {_side(counted, a, b)}.",
                                 "A judge's winner is the side that won more of its criteria (tie when even). "
                                 "Leave winner out and the command computes it, or send the judge back its "
                                 "criteria and this message.")
            winner = stated
        why = clean(item.get("why"), 2000)
        if not why:
            raise UsageError(f"{who} gives no reason.", "Every judgment says why, citing the candidates.")
        if not legacy and judge in recused(state, a, b):
            raise UsageError(f"{who}: {judge} proposed one of these candidates, so it does not judge this pair.",
                             "Remove this judgment: a proposer is recused from pairs with its own candidate.")
        if not legacy and _ruling(rnd, {"a": a, "b": b}):
            raise UsageError(f"{who}: the area chair has already ruled on {a} against {b}.",
                             "A pair's judging closes with the chair's ruling.")
        if (a, b, judge) in taken:
            raise UsageError(f"{judge} has already judged {a} against {b} in round {rnd['round']}.",
                             "Send each judge's verdict on a pair once.")
        taken.add((a, b, judge))
        out.append({"a": a, "b": b, "winner": winner, "criteria": criteria, "why": why, "judge": judge})
    return out, warnings


def _side(verdict: str, a: str, b: str) -> str:
    return {"a": a, "b": b}.get(verdict, "a tie")


def _round_summary(state: dict, rnd: dict) -> dict:
    missing = _open_pairs(rnd)
    split = _split_pairs(state, rnd)
    pairs = []
    for p in rnd["pairs"]:
        o = outcome(state, rnd, p)
        if o is not None:
            pairs.append({"a": p["a"], "b": p["b"], "result": o["result"],
                          "winner": {"a": p["a"], "b": p["b"]}.get(o["result"], o["result"]),
                          "criteria": o["criteria"], "won": o["won"], "decided_by": o["decided_by"],
                          "judges": o["judges"], "dissent": o["dissent"]})
    return {"round": rnd["round"], "pairs_judged": len(rnd["pairs"]) - len(missing), "pairs": len(rnd["pairs"]),
            "missing": [{"a": p["a"], "b": p["b"]} for p in missing], "split": split, "results": pairs}


def record(folder, raw) -> tuple[dict, list[str]]:
    """Add judgments to the current round, all or none. Returns (summary, warnings)."""
    state = load(folder)
    judgments, warnings = check_results(state, raw)
    rnd = state["rounds"][-1]
    rnd.setdefault("judgments", []).extend(judgments)
    save(folder, state)
    return {"recorded": len(judgments), **_round_summary(state, rnd)}, warnings


def rule(folder, raw) -> tuple[dict, list[str]]:
    """The area chair's ruling on split pairs of the current round, all or none."""
    from .safety import clean
    state = load(folder)
    if _fmt(state) < 2:
        raise UsageError("This tournament was started before the area chair ruled on split pairs (format 1); "
                         "its pairs are decided by the judges' votes.", "Go on with `tournament pair`.")
    raw, rnd = _current_round(state, raw, "rulings")
    split = {(p["a"], p["b"]) for p in _split_pairs(state, rnd)}
    out, seen = [], set()
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise UsageError(f"Ruling {i} is not an object.", "Each ruling is a JSON object.")
        a, b, flip = _oriented(item, rnd, f"Ruling {i}")
        if (a, b) not in split or (a, b) in seen:
            raise UsageError(f"Ruling {i}: {a} against {b} is not a split pair awaiting a ruling.",
                             "The chair rules only on the pairs `tournament standings` lists under "
                             "open_round.split; the criteria decide every other pair.")
        winner = _verdict(item.get("winner"), item.get("a"), item.get("b"), f"Ruling {i}'s winner")
        why = clean(item.get("why"), 2000)
        if not why:
            raise UsageError(f"Ruling {i} gives no reason.", "The chair says why, citing the judgments.")
        seen.add((a, b))
        out.append({"a": a, "b": b, "winner": _flip(winner) if flip else winner, "why": why, "judge": CHAIR})
    rnd.setdefault("rulings", []).extend(out)
    save(folder, state)
    return {"ruled": len(out), **_round_summary(state, rnd)}, []


# -- standings ---------------------------------------------------------------------------------------

def standings(folder) -> dict:
    """The ranking by Elo, with wins and per-criterion tallies; an empty result when there is no tournament."""
    if not path_of(folder).exists():
        return {"dir": show_path(folder), "exists": False, "candidates": 0, "planned_rounds": 0, "rounds_paired": 0,
                "rounds_complete": 0, "complete": False, "next": "new", "open_round": None, "standings": [],
                "results": []}
    state = load(folder)
    stats = replay(state)
    rows = sorted(stats.values(), key=lambda s: (-round(s["elo"], 6), -s["score"], s["index"]))
    out, rank, last = [], 0, None
    for i, s in enumerate(rows, 1):
        elo = round(s["elo"], 1)
        if elo != last:
            rank, last = i, elo
        out.append({"rank": rank, "id": s["id"], "title": s["title"], "elo": elo, "score": s["score"],
                    "wins": s["wins"], "losses": s["losses"], "ties": s["ties"], "byes": s["byes"],
                    "played": s["played"], "criteria": s["criteria"], "opponents": s["opponents"]})
    planned = state.get("planned_rounds") or planned_rounds(len(state["candidates"]))
    rounds = state["rounds"]
    done = [r for r in rounds if not _unfinished(state, r)]
    open_round = None
    if rounds and _unfinished(state, rounds[-1]):
        last_round = rounds[-1]
        open_round = {"round": last_round["round"], "bye": last_round.get("bye"),
                      "pairs": [{"a": p["a"], "b": p["b"], "judgments": _judged(last_round, p),
                                 "recused": recused(state, p["a"], p["b"])} for p in last_round["pairs"]],
                      "missing": [{"a": p["a"], "b": p["b"]} for p in _open_pairs(last_round)],
                      "split": _split_pairs(state, last_round)}
    complete = open_round is None and len(done) >= planned
    shared = sorted({r["rank"] for r in out if sum(1 for x in out if x["rank"] == r["rank"]) > 1})
    if open_round is None:
        nxt = "done" if complete else "pair"
    else:
        nxt = "record" if open_round["missing"] else "rule"
    return {"dir": show_path(folder), "exists": True, "format": _fmt(state), "candidates": len(state["candidates"]),
            "planned_rounds": planned, "rounds_paired": len(rounds), "rounds_complete": len(done),
            "complete": complete, "next": nxt, "open_round": open_round, "shared_ranks": shared,
            "standings": out, "results": results(state)}
