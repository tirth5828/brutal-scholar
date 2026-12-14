"""persona list | show | panel | set-model | cap | add. WORKSTREAM C owns this file.

    persona list [--panel review|ideas]          the effective roster
    persona show <name>                          one persona, with the text its subagent is given
    persona panel --panel P [--skip NAME[=WHY] ...] [--recuse NAME[=WHY] ...]
                                                 the seating after skips, recusals and the cap; the chair always sits
    persona set-model <name> <model>             an override in config.json (the file's own model clears it)
    persona cap <N|none>                         the most voting seats per panel
    persona add <name> [--from -|FILE] [--replace]   a custom persona into <data>/personas/
    persona check <file> --task T [--ids|--pooled|--pairs|--items|--seat|--stances|--candidate]
                                                 a seat's answer file against its task: what to keep, what
                                                 to reject and why, and the exact retry message; for the
                                                 chair's ruling, also the items left open, those accepted as
                                                 stated limitations (a forge ruling, with --candidate) and
                                                 the personas a re-check seats again
"""
from ._stub import actions

MODELS = ("opus", "sonnet", "haiku", "fable", "inherit")   # fable: optional for the mathematician and area chair (ticket #8)


def register(sub, common):
    p = sub.add_parser("persona", parents=[common], help="the reviewer and idea personas")
    s = actions(p)
    ls = s.add_parser("list", parents=[common], help="the effective roster")
    ls.add_argument("--panel", choices=("review", "ideas"))
    sh = s.add_parser("show", parents=[common])
    sh.add_argument("name")
    pa = s.add_parser("panel", parents=[common], help="who sits on a panel, after the cap")
    pa.add_argument("--panel", choices=("review", "ideas"), required=True)
    pa.add_argument("--skip", action="append", default=[], help="a persona whose lens has nothing to check "
                    "(NAME, or NAME=why; repeatable)")
    pa.add_argument("--recuse", action="append", default=[], help="a persona that wrote the revision under "
                    "review (NAME, or NAME=why; repeatable); never the area chair")
    ck = s.add_parser("check", parents=[common], help="check a seat's answer file")
    ck.add_argument("file", help="the answer file the seat wrote")
    ck.add_argument("--task", required=True, help="the seat's task, e.g. review-round-1, ideas-judge, pool")
    ck.add_argument("--ids", help="round 2: the pooled IDs, comma-separated")
    ck.add_argument("--pooled", help="round 2: a JSON file with the pooled list (or panel-round1.json)")
    ck.add_argument("--seat", help="round 2: the seat's name, to mark its stances on its own items")
    ck.add_argument("--pairs", help="ideas judge and split: the seat's pairs, as c1:c2,c3:c4")
    ck.add_argument("--items", help="pool: a JSON file of the round-1 items by persona (or panel-round1.json)")
    ck.add_argument("--stances", help="rule: panel-round2.json (with --pooled panel-round1.json)")
    ck.add_argument("--candidate", help="rule, in a forge round only: the round's candidate.md, whose "
                    "## Limitations section the ruling may accept MAJOR items from")
    sm = s.add_parser("set-model", parents=[common])
    sm.add_argument("name")
    sm.add_argument("model", choices=MODELS)
    cp = s.add_parser("cap", parents=[common], help="the most voting personas per panel")
    cp.add_argument("value", help="a number, or none")
    ad = s.add_parser("add", parents=[common], help="a custom persona, from Markdown on standard input")
    ad.add_argument("name")
    ad.add_argument("--from", dest="source", default="-", help="- for standard input (default), or a file")
    ad.add_argument("--replace", action="store_true", help="overwrite a custom persona of the same name")


def _read_source(source: str) -> str:
    import sys
    from pathlib import Path

    from ..errors import UsageError
    from ..fsutil import read_text
    if source == "-":
        try:
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
        return sys.stdin.read().replace("\r\n", "\n").lstrip("﻿")
    path = Path(source).expanduser()
    if not path.is_file():
        raise UsageError(f"Not a file: {source}", "Pass - to read standard input, or the path of a file.")
    return read_text(path).lstrip("﻿")


def _roster(ctx):
    from ..config import load_config
    from ..personas import load_roster
    paths = ctx.paths()
    cfg = load_config(paths)
    roster = load_roster(paths, cfg)
    for problem in roster.problems:
        ctx.warn(problem)
    return paths, cfg, roster


def _add(args, ctx) -> dict:
    from ..errors import UsageError
    from ..personas import TOOLS, is_name, parse_persona
    from ..records import split_front_matter, write_record
    name = args.name.strip()
    if not is_name(name):
        raise UsageError(f"{name!r} is not a persona name.",
                         "Use a lowercase slug: letters, digits and dashes, for example my-advisor.",
                         code="BAD_PERSONA")
    text = _read_source(args.source)
    persona = parse_persona(text, name, source="custom")
    paths, _cfg, roster = _roster(ctx)
    target = paths.personas / f"{name}.md"
    existed = target.exists()
    if existed and not args.replace:
        raise UsageError(f"A custom persona called {name} already exists.",
                         "Pass --replace to overwrite it, or choose another name.")
    meta, body = split_front_matter(text)
    meta = {"name": name, "description": persona.description, "model": persona.default_model,
            "tools": meta.get("tools") if isinstance(meta.get("tools"), str) else TOOLS}
    write_record(target, meta, body)
    replaces = any(p.name == name and p.source == "built-in" for p in roster.personas) or \
        (existed and any(p.name == name and p.replaces_builtin for p in roster.personas))
    if replaces:
        ctx.warn(f"{name} has a built-in's name: the custom persona now sits in its place on every panel.")
    return {"name": name, "path": str(target).replace("\\", "/"), "replaced": existed,
            "replaces_builtin": replaces, "panels": persona.panels, "voting": persona.voting,
            "model": persona.default_model}


def _set_model(args, ctx) -> dict:
    from ..config import save_config
    paths, cfg, roster = _roster(ctx)
    persona = roster.get(args.name)
    models = dict(cfg.persona_models or {})
    if args.model == persona.default_model:
        models.pop(persona.name, None)
    else:
        models[persona.name] = args.model
    cfg.persona_models = models
    save_config(paths, cfg)
    return {"name": persona.name, "model": args.model, "default_model": persona.default_model,
            "overridden": persona.name in models, "persona_models": models}


def _cap(args, ctx) -> dict:
    from ..config import save_config
    from ..personas import PANELS, parse_cap
    cap = parse_cap(args.value)
    paths, cfg, roster = _roster(ctx)
    cfg.panel_cap = cap
    save_config(paths, cfg)
    voters = {panel: sum(1 for p in roster.on_panel(panel) if p.voting) for panel in PANELS}
    return {"cap": cap, "voters": voters,
            "seated": {panel: n if cap is None else min(n, cap) for panel, n in voters.items()}}


def _json_file(path: str, what: str):
    from pathlib import Path

    from ..errors import UsageError
    from ..fsutil import read_json
    p = Path(path).expanduser()
    try:
        data = read_json(p, default=None)
    except ValueError as exc:
        raise UsageError(f"{what} {path} is not JSON: {exc}", "Pass the JSON file the panel wrote.") from None
    if data is None:
        raise UsageError(f"{what} {path} does not exist.", "Pass the JSON file the panel wrote.")
    return data


def _candidate(path: str) -> str:
    """The text of a forge round's candidate.md, for the ruling's Accepted limitations."""
    from pathlib import Path

    from ..errors import UsageError
    from ..fsutil import read_text
    p = Path(path).expanduser()
    if not p.is_file():
        raise UsageError(f"--candidate {path} does not exist.", "Pass the forge round's candidate.md.")
    try:
        return read_text(p).lstrip("﻿")
    except (OSError, UnicodeDecodeError) as exc:
        raise UsageError(f"--candidate {path} could not be read ({type(exc).__name__}).",
                         "Pass the forge round's candidate.md, as UTF-8 text.") from None


def _check(args, ctx) -> dict:
    """A seat's answer file against its task. Needs no data folder: it reads only the files named."""
    from ..errors import UsageError
    from ..personas import check_answer, check_ruling, load_answer, task_name
    task = task_name(args.task)
    if args.candidate and task != "rule":
        raise UsageError("--candidate is for the area chair's ruling only.",
                         "Drop --candidate, or check a forge round's ruling with --task rule.")
    if task == "rule":
        if not (args.pooled and args.stances):
            raise UsageError("The ruling is checked against both panel files.",
                             "Add --pooled <panel-round1.json> --stances <panel-round2.json>.")
        r1, r2 = _json_file(args.pooled, "--pooled"), _json_file(args.stances, "--stances")
        candidate = _candidate(args.candidate) if args.candidate else None
        text, problem = load_answer(args.file, markdown=True)
        if problem:
            out = check_ruling("", r1, r2, candidate)
            out["problems"].insert(0, problem)
            out["ok"] = False
            out["retry"] = "Your ruling failed the check: " + problem + ". Write the whole panel-ruling.md there."
        else:
            out = check_ruling(text, r1, r2, candidate)
        return {"file": str(args.file).replace("\\", "/"), **out}
    data, problem = load_answer(args.file)
    ids = [x.strip() for x in args.ids.split(",") if x.strip()] if args.ids else None
    pooled = None
    if args.pooled:
        raw = _json_file(args.pooled, "--pooled")
        pooled = raw.get("pooled") if isinstance(raw, dict) else raw
        if not isinstance(pooled, list):
            raise UsageError("--pooled holds no pooled list.", "Pass panel-round1.json or a JSON list of pooled items.")
        ids = [str(x.get("id")) for x in pooled if isinstance(x, dict)]
    pairs = None
    if args.pairs:
        pairs = []
        for raw in args.pairs.split(","):
            a, sep, b = raw.strip().partition(":")
            if not sep or not a.strip() or not b.strip():
                raise UsageError(f"--pairs has {raw!r}, not a:b.", "Give the pairs as c1:c2,c3:c4.")
            pairs.append((a.strip(), b.strip()))
    items = None
    if args.items:
        raw = _json_file(args.items, "--items")
        items = raw.get("items") if isinstance(raw, dict) and isinstance(raw.get("items"), dict) else raw
        if not isinstance(items, dict):
            raise UsageError("--items holds no round-1 items by persona.",
                             'Pass panel-round1.json or {"<persona>": [items]}.')
    if task == "review round 2" and ids is None:
        raise UsageError("Round 2 is checked against the pooled IDs.", "Add --pooled <file> or --ids P01,P02.")
    if task in ("ideas judge", "split") and pairs is None:
        raise UsageError(f"{task} is checked against the seat's pairs.", "Add --pairs c1:c2,c3:c4.")
    if task == "pool" and items is None:
        raise UsageError("The pool is checked against the round-1 items.", "Add --items <file>.")
    out = check_answer(task, data, ids=ids, pairs=pairs, items=items, pooled=pooled, seat=args.seat,
                       problem=problem)
    return {"file": str(args.file).replace("\\", "/"), **out}


def run(args, ctx):
    from ..personas import parse_skips, seat_panel
    if args.action == "check":
        return _check(args, ctx)
    if args.action == "add":
        return _add(args, ctx)
    if args.action == "set-model":
        return _set_model(args, ctx)
    if args.action == "cap":
        return _cap(args, ctx)
    _paths, cfg, roster = _roster(ctx)
    if args.action == "list":
        return {"panel": args.panel, "cap": cfg.panel_cap, "origin": roster.origin,
                "personas": [p.summary() for p in roster.on_panel(args.panel)], "problems": roster.problems}
    if args.action == "show":
        return roster.get(args.name.strip()).view()
    seating = seat_panel(roster, args.panel, cfg.panel_cap, parse_skips(args.skip),
                         parse_skips(args.recuse, "the persona wrote the revision under review"))
    for note in seating["notes"]:
        ctx.warn(note)
    return seating
