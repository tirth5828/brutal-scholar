"""doctor [--mark-installed VERSION] [--probe-sources] [--redact]. WORKSTREAM J owns this file.

Prints every check as {"id", "status", "detail", "fix"} with an overall status and
notes on what only Claude can show. The command exits 0 whenever doctor could run:
a failing check is a finding in `data`, not an error. Doctor never contacts the
network. `--redact` writes the home folder as ~ in every path, for an issue report.
"""


def register(sub, common):
    p = sub.add_parser("doctor", parents=[common], help="check that everything brutal-scholar needs is in place")
    p.add_argument("--mark-installed", metavar="VERSION",
                   help="record VERSION as the installed command's version (setup runs this after installing)")
    p.add_argument("--probe-sources", action="store_true",
                   help="also check that arXiv, OpenAlex and Crossref answer (not built yet)")
    p.add_argument("--redact", action="store_true",
                   help="write the home folder as ~ in every path (for an issue report)")


def run(args, ctx):
    from .. import doctor
    if args.mark_installed is not None:
        return doctor.mark_installed(args.mark_installed)
    data = doctor.run_checks(data_dir=getattr(args, "data_dir", None))
    if args.probe_sources:
        note = ("Source reachability is not checked by this version: the source clients come from another "
                "workstream. Nothing was contacted.")
        data["sources"] = {"probed": False, "note": note}
        ctx.warn(note)
    if args.redact:
        data = doctor.redact_home(data)
        data["redacted"] = True
    return data
