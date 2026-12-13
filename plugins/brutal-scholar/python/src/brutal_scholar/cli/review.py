"""review start | status | integrity | list | assemble. WORKSTREAM D owns this file."""
from ._stub import actions, pending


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
    ls = s.add_parser("list", parents=[common])
    ls.add_argument("--draft", help="only this draft's reviews (its slug)")


def run(args, ctx):
    pending("review", args.action)
