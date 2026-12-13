"""Review Focus 1: every `sources` action on a fresh, empty data folder gives an answer, never a traceback."""
from disckit import TOPIC
from disckit import no_transport, paths, use  # noqa: F401  (fixtures)

from brutal_scholar.http import HttpResponse, ReplayTransport


class Down(ReplayTransport):
    def get(self, url, *, accept="application/json", purpose=""):
        self.requests.append({"url": url, "accept": accept, "purpose": purpose})
        return HttpResponse(url=url, accept=accept, error="network: URLError: down")


def test_sources_on_an_empty_data_folder(cli, use, data_dir):
    assert list(data_dir.iterdir()) == []                      # not even set up with folders yet
    use(Down())
    for argv in (("search", TOPIC), ("search", TOPIC, "--embargo"), ("search", TOPIC, "--source", "dblp"),
                 ("refs", "1706.03762"), ("cites", "10.1038/nature14539"), ("get", "W2626778328"),
                 ("fetch", "1706.03762"), ("budget",)):
        code, out = cli("sources", *argv)
        assert code == 0 and out["ok"], (argv, out)
    code, out = cli("sources", "search", TOPIC)
    assert out["data"]["results"] == [] and len(out["data"]["deferred"]) == 4
    code, out = cli("sources", "fetch", "1706.03762")
    assert out["data"]["fetched"] is False and out["data"]["deferred"]
    code, out = cli("sources", "get", "1706.03762")
    assert out["data"]["found"] is False


def test_sources_with_no_data_folder_at_all_says_to_set_up(cli):
    code, out = cli("sources", "search", TOPIC, data=False)
    assert code == 3 and out["error"]["code"] == "NOT_SET_UP"
    code, out = cli("sources", "budget", data=False)
    assert code == 3
