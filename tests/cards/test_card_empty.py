"""Review Focus 1: `card` on a fresh, empty data folder answers, never a traceback."""
from cardkit import card, feed


def test_card_on_an_empty_data_folder(cli, data_dir, monkeypatch):
    assert list(data_dir.iterdir()) == []                      # not even set up with folders yet
    code, out = cli("card", "queue")
    assert code == 0 and out["ok"], out
    assert out["data"]["entries"] == [] and out["data"]["waiting"] == 0
    assert out["data"]["budget"]["left"] == 10 and out["data"]["budget"]["daily"] == 10
    code, out = cli("card", "budget")
    assert code == 0 and out["data"]["left"] == 10 and out["data"]["used"] == 0
    code, out = cli("card", "show", "e-nothere")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND" and out["error"]["fix"]
    feed(monkeypatch, card())
    code, out = cli("card", "save", "e-nothere", "--from", "-")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND" and out["error"]["fix"]


def test_card_with_no_data_folder_says_to_set_up(cli):
    code, out = cli("card", "queue", data=False)
    assert code == 3 and out["error"]["code"] == "NOT_SET_UP"
    code, out = cli("card", "budget", data=False)
    assert code == 3
