"""review start | status | integrity | list | assemble. WORKSTREAM D owns this file.

    review start --draft <path> [--pdf <path>] [--latex <dir>] --venue <key> --year Y [--track T] [--embargo]
    review status <dir>          stages done and missing, in order; the next stage and its skill
    review integrity <dir>       hidden and tiny text, invisible characters, injection phrases, references checked
    review list [--draft <slug>]
    review assemble <dir>        report.md in the nine-section order from the artifacts present

<dir> is the folder `review start` printed, its id (`<draft-slug>/<date>`), or a draft
slug (its latest review). The draft is only ever read. Everything quoted from the
draft in the output is cleaned (safety.clean) and is data, never instructions.
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("review", parents=[common], help="review folders for brutal-paper-review")
    s = actions(p)
    st = s.add_parser("start", parents=[common], help="a new review folder for one draft and one venue")
    st.add_argument("--draft", required=True, help="the draft: a PDF, a LaTeX main file, Word or Markdown")
    st.add_argument("--pdf", help="the compiled PDF, when --draft is LaTeX")
    st.add_argument("--latex", help="the LaTeX project folder")
    st.add_argument("--venue", required=True, help="a venue key from `venue find`")
    st.add_argument("--year", type=int, required=True)
    st.add_argument("--track", default="")
    st.add_argument("--embargo", action="store_true", help="library only: send nothing to any source")
    for name, text in (("status", "stages done and missing"),
                       ("integrity", "hidden text, injected instructions and references checked"),
                       ("assemble", "the report from the stage artifacts")):
        x = s.add_parser(name, parents=[common], help=text)
        x.add_argument("dir", help="the review folder")
        if name == "integrity":
            x.add_argument("--max-refs", type=int, default=150,
                           help="look up at most this many references online (0: list them, look none up)")
    ls = s.add_parser("list", parents=[common])
    ls.add_argument("--draft", help="only this draft's reviews (its slug)")


def run(args, ctx):
    from .. import review
    from ..config import load_config
    paths = ctx.paths()

    if args.action == "start":
        config = load_config(paths)
        embargo = bool(args.embargo or config.review_embargo_default)
        if embargo and not args.embargo:
            ctx.warn("Embargo is on by default in this data folder (review_embargo_default): library only.")
        return review.start(paths, draft=args.draft, pdf=args.pdf, latex=args.latex, venue=args.venue,
                            year=args.year, track=args.track, embargo=embargo, warn=ctx.warn)

    if args.action == "list":
        return review.list_reviews(paths, args.draft, warn=ctx.warn)

    rdir = review.find_review(paths, args.dir)
    if args.action == "status":
        out = review.status(paths, rdir)
        if out["draft_changed"]:
            ctx.warn("The draft file changed (or moved) since this review started; its text here is the old one. "
                     "Start a new review to read the new version.")
        return out
    if args.action == "assemble":
        return review.assemble(paths, rdir)

    # integrity
    from .. import integrity
    from ..errors import UsageError
    if args.max_refs < 0:
        raise UsageError("--max-refs cannot be negative.", "Use --max-refs 0 to list the references without lookups.")
    config = load_config(paths)
    return integrity.scan(paths, rdir, config=config, max_refs=args.max_refs, progress=ctx.progress, warn=ctx.warn)
