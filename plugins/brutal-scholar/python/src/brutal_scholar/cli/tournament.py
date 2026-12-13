"""tournament new | pair | record | standings. WORKSTREAM C owns this file.

A Swiss tournament with Elo ratings over idea candidates; the judging is done by
the persona panel, this only keeps the schedule and the arithmetic.

    tournament new <dir> --candidates <file|-> [--replace]   [{id, title}], Elo 1000 each, into <dir>/tournament.json
    tournament pair <dir>                     the next Swiss round; refused while a pair has no result
    tournament record <dir> [--from -|FILE]   [{a, b, winner, criteria, why, judge}]; several judges per pair allowed
    tournament standings <dir>                the ranking by Elo, tallies, whether the planned rounds are done
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("tournament", parents=[common], help="Swiss pairing and Elo for idea candidates")
    s = actions(p)
    n = s.add_parser("new", parents=[common])
    n.add_argument("dir", help="the folder that holds tournament.json (an idea's folder)")
    n.add_argument("--candidates", required=True, help="a JSON file of [{id, title}], or -")
    n.add_argument("--replace", action="store_true", help="start again over an existing tournament.json")
    for name in ("pair", "standings"):
        x = s.add_parser(name, parents=[common])
        x.add_argument("dir")
    r = s.add_parser("record", parents=[common], help="results of one round, as JSON")
    r.add_argument("dir")
    r.add_argument("--from", dest="source", default="-", help="- for standard input (default), or a JSON file")


def _read_json(source: str):
    import json
    import sys
    from pathlib import Path

    from ..errors import UsageError
    from ..fsutil import read_text
    if source == "-":
        try:
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
        text = sys.stdin.read()
    else:
        path = Path(source).expanduser()
        if not path.is_file():
            raise UsageError(f"Not a file: {source}", "Pass - to read standard input, or the path of a JSON file.")
        text = read_text(path)
    try:
        return json.loads(text.lstrip("﻿"))
    except ValueError as exc:
        raise UsageError(f"The input is not JSON: {exc}", "Pass a JSON list.") from None


def run(args, ctx):
    from .. import tournament as t
    if args.action == "new":
        state = t.new(args.dir, _read_json(args.candidates), replace=args.replace)
        return {"dir": t.show_path(args.dir), "file": t.show_path(t.path_of(args.dir)),
                "candidates": [{"id": c["id"], "title": c["title"]} for c in state["candidates"]],
                "elo": t.INITIAL, "planned_rounds": state["planned_rounds"], "criteria": state["criteria"]}
    if args.action == "pair":
        rnd, warnings = t.pair(args.dir)
        for w in warnings:
            ctx.warn(w)
        state = t.load(args.dir)
        titles = {c["id"]: c["title"] for c in state["candidates"]}
        return {"round": rnd["round"], "planned_rounds": state["planned_rounds"],
                "pairs": [{"a": p["a"], "b": p["b"], "a_title": titles[p["a"]], "b_title": titles[p["b"]]}
                          for p in rnd["pairs"]],
                "bye": rnd["bye"], "last_planned": rnd["round"] >= state["planned_rounds"]}
    if args.action == "record":
        summary, warnings = t.record(args.dir, _read_json(args.source))
        for w in warnings:
            ctx.warn(w)
        return summary
    return t.standings(args.dir)
