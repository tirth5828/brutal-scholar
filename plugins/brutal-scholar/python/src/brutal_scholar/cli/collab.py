"""collab team | person | sent | log-send | hash | card | save | docs | triage. WORKSTREAM I owns this file.

Mail and calendars are read through the researcher's Claude connectors, never here.
This keeps teams, people, the docs the skills write, and the log of what was sent
after a yes.

    collab team add <id> --name N [--project SLUG ...]     add a team, or add projects to it
    collab team list | team show <id>
    collab person add <email> --name N [--team ID ...]     add a collaborator, or add teams to one
    collab person list [--team ID]
    collab sent [--limit N] [--since D] [--kind K] [--project SLUG] [--team ID]   newest first
    collab log-send --from -        one send record (JSON); refused without a matching confirmation
    collab hash --from -            SHA-256 of the text, LF line endings (what log-send compares)
    collab card --from -            a message (JSON) as the exact card shown before a yes, with its hash
    collab save meeting|digest|draft [--title T] [--date D] [--project SLUG ...] [--team ID]
                [--period daily|weekly] [--thread ID] --from -
    collab docs [--kind K] [--team ID] [--project SLUG] [--since D] [--limit N]
    collab triage [--date D] --from -    thread ids and record links only, grouped per project and team
"""
from ._stub import actions

DOC_KINDS = ("meeting", "digest", "draft")
SEND_KINDS = ("mail", "reply", "invite")


def register(sub, common):
    p = sub.add_parser("collab", parents=[common], help="teams, collaborators and the send log")
    s = actions(p)
    t = s.add_parser("team", parents=[common], help="teams (labs, author groups) linked to projects")
    ts = t.add_subparsers(dest="team_action", required=True, parser_class=type(t))
    ta = ts.add_parser("add", parents=[common], help="add a team, or add projects to one")
    ta.add_argument("id")
    ta.add_argument("--name", required=True)
    ta.add_argument("--project", action="append", default=[])
    ts.add_parser("list", parents=[common])
    tsh = ts.add_parser("show", parents=[common], help="the team, its people and its projects")
    tsh.add_argument("id")
    pe = s.add_parser("person", parents=[common], help="collaborators")
    ps = pe.add_subparsers(dest="person_action", required=True, parser_class=type(pe))
    pa = ps.add_parser("add", parents=[common], help="add a collaborator, or add teams to one")
    pa.add_argument("email")
    pa.add_argument("--name", required=True)
    pa.add_argument("--team", action="append", default=[])
    pl = ps.add_parser("list", parents=[common])
    pl.add_argument("--team", help="only this team's people")
    se = s.add_parser("sent", parents=[common], help="what was sent, newest first")
    se.add_argument("--limit", type=int, default=50)
    se.add_argument("--since", help="YYYY-MM-DD: only sends logged on or after this day")
    se.add_argument("--kind", choices=SEND_KINDS)
    se.add_argument("--project")
    se.add_argument("--team")
    lg = s.add_parser("log-send", parents=[common], help="record one send (used only by confirm-and-send)")
    lg.add_argument("--from", dest="source", default="-")
    hs = s.add_parser("hash", parents=[common], help="SHA-256 of a text, as log-send compares it")
    hs.add_argument("--from", dest="source", default="-")
    cd = s.add_parser("card", parents=[common], help="a message as the exact card shown before a yes")
    cd.add_argument("--from", dest="source", default="-")
    sv = s.add_parser("save", parents=[common], help="write a meeting doc, digest or reply draft")
    sv.add_argument("kind", choices=DOC_KINDS)
    sv.add_argument("--title")
    sv.add_argument("--date", help="YYYY-MM-DD (default today)")
    sv.add_argument("--project", action="append", default=[])
    sv.add_argument("--team")
    sv.add_argument("--period", choices=("daily", "weekly"), help="for a digest")
    sv.add_argument("--thread", help="for a reply draft: the thread it answers")
    sv.add_argument("--from", dest="source", default="-")
    dc = s.add_parser("docs", parents=[common], help="saved meeting docs, digests, drafts and triage lists")
    dc.add_argument("--kind", choices=(*DOC_KINDS, "triage"))
    dc.add_argument("--team")
    dc.add_argument("--project")
    dc.add_argument("--since", help="YYYY-MM-DD")
    dc.add_argument("--limit", type=int, default=50)
    tr = s.add_parser("triage", parents=[common], help="save the triage list: thread ids and links only")
    tr.add_argument("--date", help="YYYY-MM-DD (default today)")
    tr.add_argument("--from", dest="source", default="-")


def _read_source(source: str) -> str:
    import sys
    from pathlib import Path

    from ..errors import UsageError
    from ..fsutil import read_text
    if source in (None, "", "-"):
        buffer = getattr(sys.stdin, "buffer", None)
        if buffer is None:                    # a text stream (tests, or an embedding host)
            return sys.stdin.read()
        raw = buffer.read()
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise UsageError("Standard input is not UTF-8 text.",
                             "Pipe the text from the Bash tool (a heredoc), or write it to a file and pass --from <file>.")
    try:
        return read_text(Path(source))
    except FileNotFoundError:
        raise UsageError(f"There is no file {source}.", "Pass --from - and pipe the text, or the path of a file.")


def _read_json(source: str):
    import json

    from ..errors import UsageError
    text = _read_source(source)
    if not text.strip():
        raise UsageError("The input is empty.", "Pass one JSON object on standard input, as the skill shows.")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise UsageError(f"The input is not JSON: {exc.msg} (line {exc.lineno}).",
                         "Pass one JSON object on standard input, as the skill shows.")


def run(args, ctx):
    from .. import collab

    action = args.action
    # Pure helpers: no data folder needed.
    if action == "hash":
        return collab.hash_report(_read_source(args.source))
    if action == "card":
        return collab.card(_read_json(args.source))

    paths = ctx.paths()
    warn = ctx.warn
    if action == "team":
        if args.team_action == "add":
            return collab.add_team(paths, args.id, args.name, args.project, warn=warn)
        if args.team_action == "list":
            return collab.list_teams(paths, warn=warn)
        return collab.show_team(paths, args.id, warn=warn)
    if action == "person":
        if args.person_action == "add":
            return collab.add_person(paths, args.email, args.name, args.team, warn=warn)
        return collab.list_people(paths, team=args.team, warn=warn)
    if action == "sent":
        return collab.sent(paths, limit=args.limit, since=args.since, kind=args.kind, project=args.project,
                           team=args.team, warn=warn)
    if action == "log-send":
        record = _read_json(args.source)
        return {"logged": collab.log_send(paths, record, warn=warn), "log": paths.sent_log.as_posix()}
    if action == "save":
        return collab.save_doc(paths, args.kind, _read_source(args.source), title=args.title, day=args.date,
                               projects=args.project, team=args.team, period=args.period, thread=args.thread,
                               warn=warn)
    if action == "docs":
        return collab.list_docs(paths, kind=args.kind, team=args.team, project=args.project, since=args.since,
                                limit=args.limit, warn=warn)
    # triage
    return collab.save_triage(paths, _read_json(args.source), day=args.date, warn=warn)
