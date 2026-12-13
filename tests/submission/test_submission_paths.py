"""Upload paths in fields.json are untrusted: network, device, URL and outside paths are refused unseen.

On Windows a stat of \\\\host\\share makes the machine authenticate to that host (an NTLM
hash leak), so a refused path must never reach the filesystem at all.
"""
import os
import pathlib

import pytest

from submission_kit import fields, ready_folder

HOSTILE = [r"\\evil\share\x.pdf", "//evil/share/x.pdf", "\\/evil/share/x.pdf", r"\\?\C:\x", r"\\.\C:\x",
           r"\??\C:\x", "file://evil/x", "https://evil.example/x.pdf", "../../outside.pdf", "../outside.pdf"]


@pytest.fixture
def guard(monkeypatch):
    """Fail any filesystem call on a watched path. Returns (touched, watch)."""
    watched = ["evil", "outside.pdf", "\\\\", "//", "\\/", "\\??\\"]
    touched = []

    def bad(p):
        try:
            text = os.fspath(p)
        except TypeError:
            return False
        text = text.decode("utf-8", "ignore") if isinstance(text, bytes) else text
        return any(mark in text for mark in watched)

    def wrap(fn):
        def guarded(p, *a, **k):
            if bad(p):
                touched.append(os.fspath(p))
                raise AssertionError(f"the filesystem was touched for {p!r}")
            return fn(p, *a, **k)
        return guarded

    real_stat = pathlib.Path.stat

    def path_stat(self, *a, **k):
        if bad(self):
            touched.append(str(self))
            raise AssertionError(f"the filesystem was touched for {self!r}")
        return real_stat(self, *a, **k)

    monkeypatch.setattr(os, "stat", wrap(os.stat))
    monkeypatch.setattr(os, "lstat", wrap(os.lstat))
    monkeypatch.setattr(os.path, "realpath", wrap(os.path.realpath))
    monkeypatch.setattr(pathlib.Path, "stat", path_stat)
    return touched, watched.append


def build_with_uploads(cli, draft, uploads):
    flds = fields(draft)
    flds[3] = {"id": "pdf", "value": "paper.pdf", "status": "filled"}        # relative, inside: fine
    flds[4] = {"id": "supp", "value": uploads, "status": "filled"}
    folder = ready_folder(cli, draft, flds=flds)
    code, out = cli("submission", "build", str(folder))
    assert code == 0, out
    return folder, out["data"]


def test_hostile_upload_paths_are_refused_and_never_touched(cli, draft, guard):
    touched, _ = guard
    (draft.parent.parent / "outside.pdf").write_bytes(b"%PDF")     # exists, and still refused
    folder, data = build_with_uploads(cli, draft, HOSTILE)
    assert touched == []
    left = {x["id"]: x["reasons"] for x in data["left"]}
    assert "pdf" not in left                                       # the normal relative file is found
    reasons = left["supp"]
    assert len(reasons) == len(HOSTILE) and data["counts"]["files_refused"] == len(HOSTILE)
    by_path = {path: next(r for r in reasons if r.startswith(f"refused {path}:")) for path in HOSTILE}
    for path in HOSTILE[:6]:
        assert "network (UNC) or device path" in by_path[path], path
    for path in HOSTILE[6:8]:
        assert "a URL, not a file on this machine" in by_path[path], path
    for path in HOSTILE[8:]:
        assert "outside the draft's folder" in by_path[path], path
    text = (folder / "package.md").read_text(encoding="utf-8")
    rest = text.split("## Not filled: what is left for you", 1)[1]
    for path in HOSTILE:
        assert f"refused {path}:" in rest, path
    assert "**refused**, a network (UNC) or device path" in text
    assert f"- `{draft.resolve()}`: found" in text


def test_other_drives_and_drive_relative_paths_are_refused(cli, draft, guard):
    touched, watch = guard
    drive = os.path.splitdrive(str(draft.resolve()))[0]
    if len(drive) != 2:
        pytest.skip("drive letters exist only on Windows")
    other = "Q:" if drive[0].upper() != "Q" else "R:"
    uploads = [other + "\\papers\\x.pdf", drive[0] + ":x.pdf"]
    watch(other)
    watch(drive[0] + ":x.pdf")
    _, data = build_with_uploads(cli, draft, uploads)
    assert touched == []
    reasons = {x["id"]: x["reasons"] for x in data["left"]}["supp"]
    assert "on another drive than the draft" in reasons[0] and "drive-relative" in reasons[1]


def test_files_inside_the_draft_folder_and_the_submission_folder_are_found(cli, draft, guard):
    touched, _ = guard
    (draft.parent / "supp").mkdir()
    (draft.parent / "supp" / "code.zip").write_bytes(b"zip")
    flds = fields(draft)
    flds[4] = {"id": "supp", "value": ["supp/code.zip", str(draft.parent / "supp" / "code.zip")], "status": "filled"}
    folder = ready_folder(cli, draft, flds=flds)
    (folder / "extra.pdf").write_bytes(b"%PDF")
    flds[3] = {"id": "pdf", "value": str(folder / "extra.pdf"), "status": "filled"}
    import json
    (folder / "fields.json").write_text(json.dumps(flds), encoding="utf-8")
    code, out = cli("submission", "build", str(folder))
    assert code == 0 and touched == []
    left = {x["id"] for x in out["data"]["left"]}
    assert "supp" not in left and "pdf" not in left


def test_a_link_out_of_the_draft_folder_is_refused(cli, draft, tmp_path):
    secret = tmp_path / "elsewhere" / "secret.pdf"
    secret.parent.mkdir()
    secret.write_bytes(b"%PDF")
    try:
        os.symlink(secret, draft.parent / "link.pdf")
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot make symbolic links")
    _, data = build_with_uploads(cli, draft, ["link.pdf"])
    reasons = {x["id"]: x["reasons"] for x in data["left"]}["supp"]
    assert reasons == ["refused link.pdf: outside the draft's folder; copy the file into the draft's folder"]


def test_a_network_submission_folder_is_refused_unseen(cli, guard):
    touched, _ = guard
    code, out = cli("submission", "check", r"\\evil\share\submission-2026-12-13")
    assert code == 2 and out["error"]["code"] == "USAGE" and touched == []
    code, out = cli("submission", "build", "//evil/share/x")
    assert code == 2 and touched == []


def test_a_network_draft_path_is_refused_before_it_is_touched(tmp_path, monkeypatch):
    """Integration (lead): the draft argument gets the same refusal as upload paths."""
    import os
    import pytest
    from brutal_scholar import submission
    from brutal_scholar.errors import UsageError
    from brutal_scholar.paths import DataPaths

    real_stat = os.stat

    def guarded(path, *a, **k):
        assert not str(path).startswith(("\\\\", "//")), f"touched {path}"
        return real_stat(path, *a, **k)

    monkeypatch.setattr(os, "stat", guarded)
    paths = DataPaths(tmp_path / "data").ensure()
    for bad in ("\\\\evil\\share\\paper.pdf", "//evil/share/paper.pdf"):
        with pytest.raises(UsageError):
            submission.start(paths, bad, "iclr", 2027)


def test_the_brief_path_is_the_venues_one(tmp_path):
    import pytest
    from brutal_scholar import submission, venues
    from brutal_scholar.errors import UsageError
    from brutal_scholar.paths import DataPaths

    paths = DataPaths(tmp_path / "data")
    assert submission.brief_path(paths, "iclr", 2027) == venues.brief_path(paths, "iclr", 2027)
    with pytest.raises(UsageError):
        submission.brief_path(paths, "../x", 2027)
