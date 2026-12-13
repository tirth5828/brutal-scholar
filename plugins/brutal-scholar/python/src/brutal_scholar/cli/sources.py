"""sources search | refs | cites | get | fetch | budget. WORKSTREAM A owns this file.

Online paper sources, key-free: OpenAlex, arXiv, Crossref, CORE and dblp (SPARQL).
Only short queries leave the machine; --embargo sends nothing at all.
"""
from ._stub import actions, pending

SOURCES = ("openalex", "arxiv", "crossref", "core", "dblp")


def register(sub, common):
    p = sub.add_parser("sources", parents=[common], help="search the online paper sources (no key)")
    s = actions(p)
    se = s.add_parser("search", parents=[common], help="search the sources; merged, with what was deferred")
    se.add_argument("query", nargs="?", help="a short query, or - to read it from standard input")
    se.add_argument("--source", action="append", choices=SOURCES, help="only this source (repeatable)")
    se.add_argument("-k", type=int, default=10, help="results per source")
    se.add_argument("--year", help="a year or a range such as 2019-2023")
    se.add_argument("--purpose", default="", help="a tag for the outbound log, such as a review or idea id")
    se.add_argument("--embargo", action="store_true", help="send nothing; report what would have been searched")
    for name, text in (("refs", "works this one cites"), ("cites", "works that cite this one")):
        r = s.add_parser(name, parents=[common], help=text)
        r.add_argument("id", help="a DOI, arXiv ID or OpenAlex ID")
        r.add_argument("-k", type=int, default=25)
        r.add_argument("--purpose", default="")
    g = s.add_parser("get", parents=[common], help="one work with its abstract and open-access link")
    g.add_argument("id", help="a DOI, arXiv ID or OpenAlex ID")
    g.add_argument("--purpose", default="")
    f = s.add_parser("fetch", parents=[common], help="download an open-access PDF and its page-anchored text")
    f.add_argument("id", help="a DOI, arXiv ID or OpenAlex ID")
    f.add_argument("--purpose", default="")
    s.add_parser("budget", parents=[common], help="requests left today per source")


def run(args, ctx):
    pending("sources", args.action)
