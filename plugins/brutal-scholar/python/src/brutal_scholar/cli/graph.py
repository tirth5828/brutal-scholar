"""graph refs|cited-by|among. WORKSTREAM K1 owns this file.

    graph refs <entry> [--refresh]     the works this entry cites, stored in its refs.json, each
                                       marked when it is already in the library
    graph cited-by <entry> [-k N]      who cites this entry ("who cites my paper"), library marked
    graph among <entry>                which of this entry's references cite each other

Every request goes through the sources layer (http.HttpTransport), within the OpenAlex budget.
"""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("graph", parents=[common], help="the citation neighbourhood of an entry")
    s = actions(p)
    r = s.add_parser("refs", parents=[common], help="the works this entry cites (refs.json)")
    r.add_argument("entry", help="entry slug or id")
    r.add_argument("--refresh", action="store_true", help="look them up again")
    c = s.add_parser("cited-by", parents=[common], help="works that cite this entry")
    c.add_argument("entry", help="entry slug or id")
    c.add_argument("-k", type=int, default=25, help="at most this many")
    a = s.add_parser("among", parents=[common], help="which of this entry's references cite each other")
    a.add_argument("entry", help="entry slug or id")


def run(args, ctx):
    pending("graph", args.action)
