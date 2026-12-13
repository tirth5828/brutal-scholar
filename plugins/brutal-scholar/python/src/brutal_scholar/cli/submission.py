"""submission start | check | build. WORKSTREAM H owns this file. Never logs into a portal."""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("submission", parents=[common], help="the submission package")
    s = actions(p)
    st = s.add_parser("start", parents=[common])
    st.add_argument("draft")
    st.add_argument("--venue", required=True)
    st.add_argument("--year", type=int, required=True)
    st.add_argument("--track", default="")
    ch = s.add_parser("check", parents=[common])
    ch.add_argument("dir")
    bu = s.add_parser("build", parents=[common])
    bu.add_argument("dir")
    bu.add_argument("--override", action="store_true", help="build despite a failed hard rule")


def run(args, ctx):
    pending("submission", args.action)
