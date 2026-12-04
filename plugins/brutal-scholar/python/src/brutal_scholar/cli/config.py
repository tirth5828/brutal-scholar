"""config init | show | set. WORKSTREAM F owns this file."""
from pathlib import Path


def register(sub, common):
    p = sub.add_parser("config", parents=[common], help="the data folder and its settings")
    s = p.add_subparsers(dest="action", required=True)
    i = s.add_parser("init", parents=[common], help="create the data folder and point at it")
    i.add_argument("--paper-folder", action="append", default=[])
    i.add_argument("--bib", action="append", default=[])
    i.add_argument("--no-pointer", action="store_true", help="do not write the pointer file (tests)")
    s.add_parser("show", parents=[common])
    st = s.add_parser("set", parents=[common])
    st.add_argument("key")
    st.add_argument("value")


def run(args, ctx):
    from ..config import Config, load_config, save_config
    from ..errors import UsageError
    from ..paths import DataPaths, default_data_dir, write_pointer
    if args.action == "init":
        root = Path(getattr(args, "data_dir", None) or default_data_dir()).expanduser().resolve()
        paths = DataPaths(root).ensure()
        cfg = load_config(paths)
        cfg.paper_folders = sorted(set(cfg.paper_folders) | {str(Path(f).resolve()).replace("\\", "/") for f in args.paper_folder})
        cfg.bib_files = sorted(set(cfg.bib_files) | {str(Path(f).resolve()).replace("\\", "/") for f in args.bib})
        save_config(paths, cfg)
        if not args.no_pointer:
            write_pointer(root)
        return {"data_dir": str(root).replace("\\", "/"), "config": cfg.to_dict()}
    paths = ctx.paths()
    cfg = load_config(paths)
    if args.action == "show":
        return {"data_dir": str(paths.root).replace("\\", "/"), "config": cfg.to_dict()}
    d = cfg.to_dict()
    if args.key not in d or isinstance(d[args.key], (dict, list)):
        raise UsageError(f"Cannot set {args.key!r} this way.", "Scalar settings only: " +
                         ", ".join(k for k, v in d.items() if not isinstance(v, (dict, list))))
    old = d[args.key]
    d[args.key] = type(old)(args.value) if not isinstance(old, bool) else args.value.lower() in ("1", "true", "yes")
    save_config(paths, Config.from_dict(d))
    return {"set": {args.key: d[args.key]}}
