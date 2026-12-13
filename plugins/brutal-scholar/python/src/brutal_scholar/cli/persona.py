"""persona list | show | panel | set-model | cap | add. WORKSTREAM C owns this file.

    persona list [--panel review|ideas]          the effective roster
    persona show <name>                          one persona, with the text its subagent is given
    persona panel --panel P [--skip NAME[=WHY] ...]   the seating after skips and the cap; the chair always sits
    persona set-model <name> <model>             an override in config.json (the file's own model clears it)
    persona cap <N|none>                         the most voting seats per panel
    persona add <name> [--from -|FILE] [--replace]   a custom persona into <data>/personas/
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


def run(args, ctx):
    from ..personas import parse_skips, seat_panel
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
    seating = seat_panel(roster, args.panel, cfg.panel_cap, parse_skips(args.skip))
    for note in seating["notes"]:
        ctx.warn(note)
    return seating
