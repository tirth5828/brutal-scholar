"""Helpers shared by the demo tests (workstream G)."""
import base64
import hashlib
import json
from pathlib import Path

CODE = Path(__file__).resolve().parents[2]
SOURCE = CODE / "plugins" / "brutal-scholar" / "demo"
FIXTURES = Path(__file__).parent / "fixtures"


def load_manifest() -> dict:
    return json.loads((SOURCE / "manifest.json").read_text(encoding="utf-8"))


def replay_for(pdfs: dict, *, override: dict | None = None):
    """A ReplayTransport that answers every manifest URL (override: url -> (status, content type, bytes))."""
    from brutal_scholar.http import ReplayTransport
    rt = ReplayTransport()
    for url, body in pdfs.items():
        status, ctype, data = (override or {}).get(url, (200, "application/pdf", body))
        rt.responses[url] = {"url": url, "status": status, "headers": {"Content-Type": ctype},
                             "body_b64": base64.b64encode(data).decode("ascii")}
    return rt


def snapshot(root: Path) -> dict:
    """Every file under `root` and a hash of its bytes."""
    return {p.relative_to(root).as_posix(): hashlib.sha1(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}
