"""models status | pull. WORKSTREAM E owns this file.

`pull` is the one place a model is downloaded. Everything else loads from disk
and says MODEL_MISSING when the files are not there.
"""


def register(sub, common):
    # No import of ..embed here: building the parser must not need numpy (doctor runs with broken deps).
    p = sub.add_parser("models", parents=[common], help="the embedding model: status | pull")
    s = p.add_subparsers(dest="action", required=True)
    s.add_parser("status", parents=[common], help="whether the model is on this machine, where, and how big")
    pl = s.add_parser("pull", parents=[common],
                      help="download the model once (about 67 MB, anonymously, from Hugging Face)")
    pl.add_argument("--force", action="store_true", help="download again even when the model is already here")


def run(args, ctx):
    from ..embed import MODEL_SIZE_MB, download_model, model_status
    if args.action == "pull":
        return download_model(force=args.force, progress=ctx.progress)
    status = model_status()
    if not status["present"]:
        status["fix"] = f"Run `brutal-scholar models pull` (about {MODEL_SIZE_MB} MB, once)."
    return status
