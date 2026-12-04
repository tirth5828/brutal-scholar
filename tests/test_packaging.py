"""Packaging facts that only a real install showed (2026-12-04). Owned by the lead."""
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[1] / "plugins" / "brutal-scholar" / "python" / "pyproject.toml"


def test_a_changed_source_file_rebuilds_the_package():
    # uv reuses its cached build while pyproject.toml is unchanged, so an install kept old code.
    keys = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]["uv"]["cache-keys"]
    files = {k.get("file") for k in keys}
    assert "pyproject.toml" in files and "src/**/*.py" in files


def test_the_constraints_file_matches_the_lock():
    root = PYPROJECT.parent
    lock = (root / "uv.lock").read_text(encoding="utf-8")
    for line in (root / "constraints.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue
        name, version = line.split(";")[0].strip().split("==")
        assert f'name = "{name}"\nversion = "{version}"' in lock, f"{name}=={version} is not in uv.lock"
