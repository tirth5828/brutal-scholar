"""idea capture | inbox | intake | list | show | set | stage | calls | next | similar | vocab | queue | morning.
WORKSTREAM E owns this file. Ideas never leave the machine (ADR 0003): no action here makes a request.

    idea capture <text|-> [--via chat|shortcut|email|remote]   one file in inbox/
    idea inbox                                 seeds waiting: inbox/ plus the drop folder, in capture order
    idea intake <inbox-file> | --text - [--mode full|quick]    idea-NNNN: seed.md keeps the seed's text exactly
                                               as captured; the inbox file's front matter (capture
                                               time, channel) goes into idea.md
    idea list [--state S]
    idea show <id>                             meta, the next stage and the artifacts present; the run's
                                               subagent calls against its cap (`calls_cap`, also in
                                               `idea calls` and `idea next`)
    idea set <id> [--state S] [--revisit DATE] [--reason TEXT] [--project SLUG] [--mode full|quick]
                  [--note TEXT] [--redo STAGE ...]
                                               --redo sets the stage's files and working files aside in old/
    idea stage <id> <stage> --done             checkpoint (the stage's file must be written)
    idea calls <id> <stage> <count> --model M  add subagent calls a stage made, per model, to idea.md;
                                               `idea show` gives the tally and the run's total
    idea next <id>                             the next stage to run, or none
    idea similar <id|-> [-k N]                 old ideas close to this one, dropped ones included, and
                                               seeds still waiting in the inbox or the drop folder
    idea vocab [-n N]                          technical terms from own papers and references
    idea queue                                 what waits, in capture order, and today's runs against the budget
    idea morning [--date D]                    the facts for the morning brief

The rules live in ideas.py. What these actions print is for the local session only: never
copy it into anything that leaves the machine (the board, a mail, a notification).
"""
from ._stub import actions

STATES = ("seed", "researched", "forged", "promoted", "parked", "dropped")
STAGES = ("intake", "prior-work", "tournament", "forge", "lit-review", "brief")


def register(sub, common):
    p = sub.add_parser("idea", parents=[common], help="the idea bank")
    s = actions(p)
    c = s.add_parser("capture", parents=[common], help="save a seed into the inbox")
    c.add_argument("text", nargs="?", help="the seed, or - for standard input")
    c.add_argument("--via", choices=("chat", "shortcut", "email", "remote"), default="chat")
    s.add_parser("inbox", parents=[common], help="seeds waiting, in capture order")
    it = s.add_parser("intake", parents=[common],
                      help="turn an inbox seed into an idea: seed.md keeps the seed's text exactly as captured, "
                           "and the inbox file's front matter (capture time, channel) goes into idea.md")
    it.add_argument("file", nargs="?", help="the inbox file")
    it.add_argument("--text", help="the seed itself, or - for standard input")
    it.add_argument("--mode", choices=("full", "quick"), default="full", help="how deep the pipeline goes")
    ls = s.add_parser("list", parents=[common])
    ls.add_argument("--state", choices=STATES)
    sh = s.add_parser("show", parents=[common])
    sh.add_argument("id")
    se = s.add_parser("set", parents=[common])
    se.add_argument("id")
    se.add_argument("--state", choices=STATES)
    se.add_argument("--revisit", help="YYYY-MM-DD, when parking")
    se.add_argument("--reason", help="why, when dropping")
    se.add_argument("--project", help="link a project")
    se.add_argument("--mode", choices=("full", "quick"))
    se.add_argument("--note", help="a line for the idea's notes, under today's date (evidence, a decision)")
    se.add_argument("--redo", action="append", choices=STAGES, default=[],
                    help="run this stage again: its checkpoint and every later one are cleared and their "
                         "files set aside in old/ (repeatable)")
    sg = s.add_parser("stage", parents=[common], help="checkpoint a stage")
    sg.add_argument("id")
    sg.add_argument("stage", choices=STAGES)
    sg.add_argument("--done", action="store_true", required=True)
    ca = s.add_parser("calls", parents=[common],
                      help="record subagent calls a stage made, on one model (adds to the stage's tally in idea.md)")
    ca.add_argument("id")
    ca.add_argument("stage", choices=STAGES)
    ca.add_argument("count", help="how many subagent calls, 1 or more")
    ca.add_argument("--model", required=True, help="the model they ran on, as the agent file names it (sonnet, opus)")
    nx = s.add_parser("next", parents=[common], help="the next stage to run")
    nx.add_argument("id")
    si = s.add_parser("similar", parents=[common],
                      help="old ideas close to this one, dropped ones included, and seeds still waiting in the "
                           "inbox or the drop folder (compared by text; no file is moved)")
    si.add_argument("id", help="an idea id, or - for text on standard input")
    si.add_argument("-k", type=int, default=5)
    vo = s.add_parser("vocab", parents=[common], help="technical terms from your own papers and references")
    vo.add_argument("-n", type=int, default=300)
    s.add_parser("queue", parents=[common], help="seeds waiting, and today's runs against the budget")
    mo = s.add_parser("morning", parents=[common], help="the facts for the morning brief")
    mo.add_argument("--date", help="YYYY-MM-DD (default today)")


def _stdin_text() -> str:
    """Standard input as the bytes say, without newline translation; a byte order mark is dropped."""
    import locale
    import sys
    buf = getattr(sys.stdin, "buffer", None)
    if buf is None:
        text = sys.stdin.read()
    else:
        raw = buf.read()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode(locale.getpreferredencoding(False) or "utf-8", "replace")
    return text.lstrip("﻿")


def _text(value):
    return _stdin_text() if value == "-" else value


def run(args, ctx):
    from .. import ideas
    from ..config import load_config

    paths = ctx.paths()
    cfg = load_config(paths)
    now = ideas.utc_now()
    action = args.action

    if action == "capture":
        from datetime import datetime, timezone
        return ideas.capture(paths, _text(args.text), args.via, datetime.now(timezone.utc))

    if action == "inbox":
        items = ideas.pending(paths, cfg, ctx.warn)
        drop = ideas.drop_folder(paths, cfg)
        return {"pending": [p.view() for p in items], "total": len(items),
                "inbox": ideas.shown(paths.inbox), "drop_folder": ideas.shown(drop) if drop else None}

    if action == "intake":
        text = _text(args.text) if args.text is not None else None
        return ideas.intake(paths, cfg, ref=args.file, text=text, mode=args.mode, now=now)

    if action == "list":
        every = ideas.iter_ideas(paths, ctx.warn)
        counts = {s: sum(1 for i in every if i.state == s) for s in ideas.STATES}
        shown = [ideas.summary(i) for i in every if not args.state or i.state == args.state]
        return {"ideas": shown, "total": len(shown), "counts": counts}

    if action == "show":
        return ideas.show(ideas.load(paths, args.id), cfg)

    if action == "set":
        idea = ideas.load(paths, args.id)
        return ideas.set_fields(paths, idea, state=args.state, revisit=args.revisit, reason=args.reason,
                                project=args.project, mode=args.mode, note=args.note, redo_stages=args.redo,
                                now=now, warn=ctx.warn)

    if action == "stage":
        return ideas.checkpoint(paths, ideas.load(paths, args.id), args.stage, now, ctx.warn, cfg)

    if action == "calls":
        return ideas.record_calls(ideas.load(paths, args.id), args.stage, args.count, args.model, now, cfg)

    if action == "next":
        return ideas.next_info(ideas.load(paths, args.id), cfg)

    if action == "similar":
        if args.id == "-":
            return ideas.similar(paths, cfg, text=_stdin_text(), k=args.k, warn=ctx.warn)
        return ideas.similar(paths, cfg, ref=args.id, k=args.k, warn=ctx.warn)

    if action == "vocab":
        return ideas.vocab(paths, args.n)

    if action == "queue":
        return ideas.queue(paths, cfg, now, ctx.warn)

    # morning
    day = ideas.strict_day(args.date, "--date") if args.date else ideas.local_day(now)
    return ideas.morning(paths, cfg, day, now, ctx.warn)
