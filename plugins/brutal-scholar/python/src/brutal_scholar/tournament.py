"""A Swiss tournament with Elo ratings over idea candidates. WORKSTREAM C owns this file.

The persona panel does the judging; this keeps the schedule and the arithmetic, in
`<dir>/tournament.json`. The file holds the inputs only (candidates, pairings, judgments);
ratings and tallies are replayed from them, so the same inputs always give the same result.

- Elo: K = 32, start 1000, expected score 1 / (1 + 10^((Rb - Ra) / 400)). A pair judged by
  several personas scores a by its share of the votes (a win 1, a tie 0.5, a loss 0); the
  pair's winner is the side with more than half.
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
FORMAT = 1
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
        out.append({**item, "id": cid, "title": title})
    return out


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


def _blank(cand: dict, index: int) -> dict:
    return {"id": cand["id"], "title": cand["title"], "index": index, "elo": INITIAL, "score": 0.0,
            "wins": 0, "losses": 0, "ties": 0, "byes": 0, "played": 0,
            "criteria": {c: {"won": 0, "lost": 0, "tied": 0} for c in CRITERIA}, "opponents": []}


def replay(state: dict) -> dict:
    """{id: stats} after every judged pair, in round order. Open pairs count for nothing yet."""
    stats = {c["id"]: _blank(c, i) for i, c in enumerate(state["candidates"])}
    for rnd in state["rounds"]:
        if rnd.get("bye"):
            stats[rnd["bye"]]["byes"] += 1
            stats[rnd["bye"]]["score"] += 1.0
        for pair in rnd["pairs"]:
            js = [j for j in rnd.get("judgments", []) if j["a"] == pair["a"] and j["b"] == pair["b"]]
            if not js:
                continue
            a, b = stats[pair["a"]], stats[pair["b"]]
            s_a = sum(_score_a(j["winner"]) for j in js) / len(js)
            delta = K * (s_a - expected(a["elo"], b["elo"]))
            a["elo"] += delta
            b["elo"] -= delta
            winner = _majority([j["winner"] for j in js])
            for me, other, mine in ((a, b, "a"), (b, a, "b")):
                me["played"] += 1
                result = "tied" if winner == "tie" else "won" if winner == mine else "lost"
                me[{"won": "wins", "lost": "losses", "tied": "ties"}[result]] += 1
                me["score"] += {"won": 1.0, "tied": 0.5, "lost": 0.0}[result]
                me["opponents"].append({"id": other["id"], "round": rnd["round"], "result": result,
                                        "judges": len(js)})
            for c in CRITERIA:
                votes = [j["criteria"][c] for j in js if c in j.get("criteria", {})]
                if not votes:
                    continue
                w = _majority(votes)
                for me, mine in ((a, "a"), (b, "b")):
                    me["criteria"][c]["tied" if w == "tie" else "won" if w == mine else "lost"] += 1
    return stats


def _judged(rnd: dict, pair: dict) -> int:
    return sum(1 for j in rnd.get("judgments", []) if j["a"] == pair["a"] and j["b"] == pair["b"])


def _open_pairs(rnd: dict) -> list[dict]:
    return [p for p in rnd["pairs"] if not _judged(rnd, p)]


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
    planned = state.get("planned_rounds") or planned_rounds(len(state["candidates"]))
    if len(state["rounds"]) >= planned:
        warnings.append(f"The planned {planned} rounds are complete; this is an extra round.")
    pairs, bye = next_pairing(state)
    rnd = {"round": len(state["rounds"]) + 1, "paired": _now(), "pairs": [{"a": a, "b": b} for a, b in pairs],
           "bye": bye, "judgments": []}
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


def check_results(state: dict, raw) -> tuple[list[dict], list[str]]:
    """The judgments as stored (oriented like the round's pairs), and warnings. Raises on any bad one."""
    from .safety import clean
    if isinstance(raw, dict):
        raw = raw.get("results", raw.get("judgments", [raw]))
    if not isinstance(raw, list) or not raw:
        raise UsageError("The results must be a non-empty JSON list.",
                         'Each result is {"a", "b", "winner": "a|b|tie", "criteria": {...}, "why", "judge"}.')
    if not state["rounds"]:
        raise RoundOpen("No round has been paired yet.", "Pair one with `brutal-scholar tournament pair <dir>`.",
                        code="NO_ROUND")
    rnd = state["rounds"][-1]
    pairs = {(p["a"], p["b"]) for p in rnd["pairs"]}
    taken = {(j["a"], j["b"], j["judge"]) for j in rnd.get("judgments", [])}
    out, warnings = [], []
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise UsageError(f"Result {i} is not an object.", "Each result is a JSON object.")
        a, b = str(item.get("a") or "").strip(), str(item.get("b") or "").strip()
        if (a, b) in pairs:
            flip = False
        elif (b, a) in pairs:
            a, b, flip = b, a, True
        else:
            raise UsageError(f"Result {i} is for {a} against {b}, which is not a pair of round {rnd['round']}.",
                             "Record only the pairs `tournament pair` gave for this round.")
        orient = (lambda v: _flip(v)) if flip else (lambda v: v)
        winner = orient(_verdict(item.get("winner"), item.get("a"), item.get("b"), f"Result {i}'s winner"))
        crit_raw = item.get("criteria") or {}
        if not isinstance(crit_raw, dict):
            raise UsageError(f"Result {i}'s criteria is not an object.",
                             "Give criteria as {" + ", ".join(f'"{c}": "a|b|tie"' for c in CRITERIA) + "}.")
        unknown = [c for c in crit_raw if c not in CRITERIA]
        if unknown:
            raise UsageError(f"Result {i} names unknown criteria: {', '.join(map(str, unknown))}.",
                             f"The criteria are {', '.join(CRITERIA)}.")
        criteria = {c: orient(_verdict(crit_raw[c], item.get("a"), item.get("b"), f"Result {i}'s {c}"))
                    for c in CRITERIA if c in crit_raw}
        missing = [c for c in CRITERIA if c not in criteria]
        why = clean(item.get("why"), 2000)
        if not why:
            raise UsageError(f"Result {i} gives no reason.", "Every judgment says why, citing the candidates.")
        judge = clean(item.get("judge"), 64) or "panel"
        if (a, b, judge) in taken:
            raise UsageError(f"{judge} has already judged {a} against {b} in round {rnd['round']}.",
                             "Send each judge's verdict on a pair once.")
        taken.add((a, b, judge))
        if missing:
            warnings.append(f"{judge} gave no verdict on {', '.join(missing)} for {a} against {b}.")
        out.append({"a": a, "b": b, "winner": winner, "criteria": criteria, "why": why, "judge": judge})
    return out, warnings


def record(folder, raw) -> tuple[dict, list[str]]:
    """Add judgments to the current round, all or none. Returns (summary, warnings)."""
    state = load(folder)
    judgments, warnings = check_results(state, raw)
    rnd = state["rounds"][-1]
    rnd.setdefault("judgments", []).extend(judgments)
    save(folder, state)
    missing = _open_pairs(rnd)
    return {"round": rnd["round"], "recorded": len(judgments),
            "pairs_judged": len(rnd["pairs"]) - len(missing), "pairs": len(rnd["pairs"]),
            "missing": [{"a": p["a"], "b": p["b"]} for p in missing]}, warnings


# -- standings ---------------------------------------------------------------------------------------

def standings(folder) -> dict:
    """The ranking by Elo, with wins and per-criterion tallies; an empty result when there is no tournament."""
    if not path_of(folder).exists():
        return {"dir": show_path(folder), "exists": False, "candidates": 0, "planned_rounds": 0, "rounds_paired": 0,
                "rounds_complete": 0, "complete": False, "next": "new", "open_round": None, "standings": []}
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
    done = [r for r in rounds if not _open_pairs(r)]
    open_round = None
    if rounds and _open_pairs(rounds[-1]):
        last_round = rounds[-1]
        open_round = {"round": last_round["round"], "bye": last_round.get("bye"),
                      "pairs": [{"a": p["a"], "b": p["b"], "judgments": _judged(last_round, p)}
                                for p in last_round["pairs"]],
                      "missing": [{"a": p["a"], "b": p["b"]} for p in _open_pairs(last_round)]}
    complete = open_round is None and len(done) >= planned
    shared = sorted({r["rank"] for r in out if sum(1 for x in out if x["rank"] == r["rank"]) > 1})
    return {"dir": show_path(folder), "exists": True, "candidates": len(state["candidates"]),
            "planned_rounds": planned, "rounds_paired": len(rounds), "rounds_complete": len(done),
            "complete": complete, "next": "record" if open_round else "done" if complete else "pair",
            "open_round": open_round, "shared_ranks": shared, "standings": out}
