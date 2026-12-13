"""card queue|budget|save|show. WORKSTREAM K1 owns this file.

    card queue [-n N]             entries that need a card: own papers and drafts first, then the
                                  rest by recency; with today's budget left
    card budget                   cards left today (config card_daily_budget)
    card save <entry> --from -    validate a card (problem, method, results, limits, key quotes
                                  with pages) and write it to the entry's card.md; counts one card
    card show <entry>             the card and whether it is current with the entry's text

Cards are written by the library-card skill; this command only queues, checks and stores them.
"""
from ._stub import actions, pending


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


def run(args, ctx):
    pending("card", args.action)
