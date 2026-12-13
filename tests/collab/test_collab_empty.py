"""Review Focus 1: a fresh, empty data folder gives empty results, never a traceback."""
import io
import sys


def test_collab_on_an_empty_data_folder(cli, data_dir):
    for argv, key in ((("team", "list"), "teams"), (("person", "list"), "people"), (("sent",), "sent"),
                      (("docs",), "docs")):
        code, out = cli("collab", *argv)
        assert code == 0, out
        assert out["data"][key] == []
    code, out = cli("collab", "team", "show", "lab-a")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND" and out["error"]["fix"]
    code, out = cli("collab", "person", "list", "--team", "lab-a")
    assert out["error"]["code"] == "NOT_FOUND"
    assert list(data_dir.iterdir()) == []              # reading wrote nothing


def test_collab_without_a_data_folder_says_to_run_setup(cli, monkeypatch):
    code, out = cli("collab", "sent", data=False)
    assert code == 3 and out["error"]["code"] == "NOT_SET_UP"
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    code, out = cli("collab", "log-send", data=False)
    assert code == 3


def test_no_collab_action_is_a_stub_any_more(cli, monkeypatch):
    calls = [("team", "list"), ("team", "show", "x"), ("team", "add", "x", "--name", "X"), ("person", "list"),
             ("person", "add", "a@b.c", "--name", "A"), ("sent",), ("log-send",), ("hash",), ("card",),
             ("save", "meeting", "--title", "t"), ("docs",), ("triage",)]
    for argv in calls:
        monkeypatch.setattr(sys, "stdin", io.StringIO("[]"))
        code, out = cli("collab", *argv)
        assert out.get("error", {}).get("code") not in ("NOT_IMPLEMENTED", "INTERNAL"), (argv, out)
