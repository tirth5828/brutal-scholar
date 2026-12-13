"""card queue|budget|save|show. WORKSTREAM K1 owns this file.

    card queue [-n N]             entries that need a card: own papers and drafts first, then the
                                  rest by recency; with today's budget left
    card budget                   cards left today (config card_daily_budget)
    card save <entry> --from -    validate a card (problem, method, results, limits, key quotes
                                  with pages) and write it to the entry's card.md; counts one card
    card show <entry>             the card and whether it is current with the entry's text

Cards are written by the library-card skill; this command only queues, checks and stores them.
The work itself lives in `cards.py`.
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("card", parents=[common], help="summary cards per entry")
    s = actions(p)
    q = s.add_parser("queue", parents=[common], help="entries that need a card, most useful first")
    q.add_argument("-n", type=int, default=10, help="at most this many")
    s.add_parser("budget", parents=[common], help="cards left today")
    v = s.add_parser("save", parents=[common], help="check a card and write card.md")
    v.add_argument("entry", help="entry slug or id")
    v.add_argument("--from", dest="source", required=True, help="'-' for stdin, or a file")
    w = s.add_parser("show", parents=[common], help="the card of one entry")
    w.add_argument("entry", help="entry slug or id")


def _read_source(source: str) -> str:
    import sys
    from pathlib import Path

    from ..errors import UsageError
    from ..fsutil import read_text
    if source in (None, "", "-"):
        buffer = getattr(sys.stdin, "buffer", None)
        if buffer is None:                    # a text stream (tests, or an embedding host)
            return sys.stdin.read()
        try:
            return buffer.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            raise UsageError("Standard input is not UTF-8 text.",
                             "Pipe the card from the Bash tool (a heredoc), or write it to a file and pass "
                             "--from <file>.") from None
    try:
        return read_text(Path(source).expanduser())
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        raise UsageError(f"There is no file {source}.", "Pass --from - and pipe the card, or the path of a file.") from None
    except UnicodeDecodeError:
        raise UsageError(f"{source} is not UTF-8 text.", "Save the card as UTF-8 and try again.") from None


_STATE_WARNINGS = {
    "older-version": "The card was built from an older version of the paper's text. Write it again from the "
                     "text named in data.text; until then, say the card may be out of date.",
    "text-changed": "The paper's text was extracted again since the card was written. Write the card again from "
                    "the text named in data.text; until then, say the card may be out of date.",
    "no-text": "The entry no longer has page-anchored text, so the card's quotes cannot be checked.",
}


def run(args, ctx):
    from .. import cards
    from ..config import load_config
    from ..errors import UsageError

    paths = ctx.paths().ensure()
    config = load_config(paths)
    if args.action == "budget":
        return cards.budget(paths, config)
    if args.action == "queue":
        if args.n < 0:
            raise UsageError("-n cannot be negative.", "Use -n 10 for the next ten entries.")
        data = cards.queue(paths, config, n=args.n)
        if data["waiting"] and not data["budget"]["left"]:
            ctx.warn("Today's card budget is spent; `card save` will refuse until tomorrow.")
        return data
    if args.action == "save":
        return cards.save(paths, config, args.entry, _read_source(args.source))
    data = cards.show(paths, args.entry)
    if data["state"] in _STATE_WARNINGS:
        ctx.warn(_STATE_WARNINGS[data["state"]])
    return data
