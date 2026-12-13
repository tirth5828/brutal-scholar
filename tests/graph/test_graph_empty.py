"""Review Focus 1: `graph` on a fresh, empty data folder answers, never a traceback."""


def test_graph_on_an_empty_data_folder(cli, data_dir, no_transport):
    assert list(data_dir.iterdir()) == []                      # not even set up with folders yet
    for argv in (("refs", "e-nothere"), ("refs", "e-nothere", "--refresh"), ("cited-by", "e-nothere"),
                 ("cited-by", "e-nothere", "-k", "5"), ("among", "e-nothere")):
        code, out = cli("graph", *argv)
        assert code == 1 and out["ok"] is False, (argv, out)
        assert out["error"]["code"] == "NOT_FOUND" and out["error"]["fix"], (argv, out)


def test_graph_with_no_data_folder_says_to_set_up(cli):
    code, out = cli("graph", "refs", "e-1", data=False)
    assert code == 3 and out["error"]["code"] == "NOT_SET_UP"
