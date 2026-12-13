"""Helpers for the watcher tests. Imported by name: `from watchkit import snapshot`."""


def snapshot(*folders):
    """Every file under the folders: path -> (bytes, mtime_ns)."""
    out = {}
    for folder in folders:
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                out[str(p)] = (p.read_bytes(), p.stat().st_mtime_ns)
    return out
