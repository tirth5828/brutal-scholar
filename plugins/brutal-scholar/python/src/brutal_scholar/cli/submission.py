"""submission start | check | build. WORKSTREAM H owns this file. Never logs into a portal.

    submission start <draft> --venue KEY --year Y [--track T]
        a new folder reviews/<draft-slug>/submission-<YYYY-MM-DD>[-N]/ with submission.json;
        the draft is never opened for writing
    submission check <dir>
        validates requirements.json, check.json and fields.json; `ready` is false, with the
        reasons, when an input is missing or broken or a hard rule failed (still exit 0)
    submission build <dir> [--override]
        writes package.md; refuses after a failed hard rule unless --override, which is recorded
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("submission", parents=[common], help="the submission package")
    s = actions(p)
    st = s.add_parser("start", parents=[common], help="a new submission folder for one draft and one venue")
    st.add_argument("draft", help="the draft's path (quote it when it has spaces)")
    st.add_argument("--venue", required=True, help="a venue key from `venue find`")
    st.add_argument("--year", type=int, required=True)
    st.add_argument("--track", default="")
    ch = s.add_parser("check", parents=[common], help="validate the inputs and say whether the package can be built")
    ch.add_argument("dir", help="the submission folder")
    bu = s.add_parser("build", parents=[common], help="write package.md")
    bu.add_argument("dir", help="the submission folder")
    bu.add_argument("--override", action="store_true", help="build despite a failed hard rule")


def run(args, ctx):
    from .. import submission
    if args.action == "start":
        return submission.start(ctx.paths(), args.draft, args.venue, args.year, args.track)
    folder = submission.find_folder(args.dir, ctx.paths)
    if args.action == "check":
        result = submission.check(folder)
    else:
        result = submission.build(folder, override=args.override)
    for warning in result.pop("warnings", []):
        ctx.warn(warning)
    return result
