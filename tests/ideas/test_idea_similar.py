"""`idea similar`: local embeddings of seed plus cleaned text, a rebuildable cache, dropped ideas included."""
from brutal_scholar import ideas

ZEBRA = "Track zebra migration with cheap GPS collars and solar power"
BIRDS = "Classify bird song with graph neural networks on spectrograms"
ROBOT = "Plan robot arm paths with diffusion models in cluttered kitchens"


def test_the_closest_old_idea_comes_first_and_a_dropped_one_brings_its_reason(cli, new_idea):
    old = new_idea(ZEBRA + " for herds")
    new_idea(BIRDS)
    parked = new_idea(ROBOT)
    cli("idea", "set", old, "--state", "dropped", "--reason", "Ortiz 2022 did this in Kenya")
    cli("idea", "set", parked, "--state", "parked", "--revisit", "2099-01-01")
    new = new_idea(ZEBRA)
    code, out = cli("idea", "similar", new, "-k", "3")
    assert code == 0, out
    results = out["data"]["results"]
    assert results[0]["id"] == old and results[0]["state"] == "dropped"
    assert results[0]["drop_reason"] == "Ortiz 2022 did this in Kenya"
    assert new not in {r["id"] for r in results} and len(results) == 3
    assert results[0]["score"] > results[1]["score"]
    assert next(r for r in results if r["id"] == parked)["revisit"] == "2099-01-01"
    assert all(set(r) >= {"id", "state", "score", "gist"} for r in results)


def test_text_on_standard_input_is_compared_with_every_idea(cli, new_idea, stdin):
    bird = new_idea(BIRDS)
    new_idea(ZEBRA)
    stdin("graph neural networks that classify bird song")
    code, out = cli("idea", "similar", "-")
    assert code == 0 and out["data"]["query"] == "-" and out["data"]["results"][0]["id"] == bird


def test_the_cleaned_text_from_intake_counts(cli, new_idea, artifact):
    garbled = new_idea("craft neural nets for bird son")        # dictation garbled it
    new_idea(ZEBRA)
    new_idea(ROBOT)
    artifact(garbled, "intake.md", "# Intake\n\n## Cleaned seed\n\n" + BIRDS + "\n\n## Collisions\n\n"
             "Zebra collars, robot arm paths, diffusion models, kitchens, solar power.\n")
    query = new_idea(BIRDS)
    out = cli("idea", "similar", query, "-k", "1")[1]["data"]
    assert out["results"][0]["id"] == garbled


def test_only_the_cleaned_section_of_intake_is_embedded(paths, new_idea, artifact):
    one = new_idea("seed text")
    artifact(one, "intake.md", "## Reading\n\nnot this\n\n## Cleaned seed\n\nThis text.\nAnd this.\n\n"
             "## Collisions\n\nnot this either\n")
    idea = ideas.load(paths, one)
    assert ideas.cleaned_section(idea.folder) == "This text.\nAnd this."
    assert ideas.embed_text(idea) == "seed text\n\nThis text.\nAnd this."


def test_the_cache_is_reused_and_rebuilt_when_a_text_changes(cli, new_idea, artifact, paths):
    a, b, c = new_idea(ZEBRA), new_idea(BIRDS), new_idea(ROBOT)
    first = cli("idea", "similar", a)[1]["data"]
    assert first["embedded"] == 3 and first["from_cache"] == 0
    cache = paths.cache / "ideas.npz"
    assert cache.is_file()
    second = cli("idea", "similar", a)[1]["data"]
    assert second["embedded"] == 0 and second["from_cache"] == 3 and second["results"] == first["results"]
    artifact(b, "intake.md", "## Cleaned seed\n\nSomething else now.\n")
    third = cli("idea", "similar", a)[1]["data"]
    assert third["embedded"] == 1 and third["from_cache"] == 2
    assert not (paths.root / "index").exists()                   # never the shared library index


def test_a_broken_cache_is_rebuilt_from_the_files(cli, new_idea, paths):
    a = new_idea(ZEBRA)
    new_idea(BIRDS)
    paths.cache.mkdir(parents=True, exist_ok=True)
    (paths.cache / "ideas.npz").write_bytes(b"not a zip file")
    code, out = cli("idea", "similar", a)
    assert code == 0 and out["data"]["embedded"] == 2 and len(out["data"]["results"]) == 1


def test_one_idea_alone_has_no_neighbours_and_loads_no_model(cli, new_idea, paths):
    code, out = cli("idea", "similar", new_idea())
    assert code == 0 and out["data"]["results"] == [] and out["data"]["embedder"] is None
    assert not (paths.cache / "ideas.npz").exists()


def test_bad_k_and_unknown_ids(cli, new_idea):
    one = new_idea()
    assert cli("idea", "similar", one, "-k", "0")[0] == 2
    assert cli("idea", "similar", "idea-0099")[0] == 1


# -- seeds still waiting in the inbox and the drop folder are compared too -------------------------------

def _files(folder):
    return sorted(p.name for p in folder.iterdir() if p.is_file()) if folder.is_dir() else []


def test_a_seed_waiting_in_the_inbox_is_compared_and_left_where_it_is(cli, new_idea, paths):
    query = new_idea(ZEBRA)
    new_idea(ROBOT)
    waiting = cli("idea", "capture", ZEBRA + " across the Serengeti")[1]["data"]["file"]
    cli("idea", "capture", "   \n")                                       # refused: nothing is written
    before = (paths.inbox / waiting).read_bytes()
    code, out = cli("idea", "similar", query, "-k", "5")
    assert code == 0, out
    data = out["data"]
    first = data["results"][0]
    assert first["kind"] == "inbox" and first["file"] == waiting and first["source"] == "inbox"
    assert first["gist"].startswith("Track zebra migration") and "id" not in first and first["captured"]
    assert [r["kind"] for r in data["results"]] == ["inbox", "idea"]
    assert data["compared"] == 2 and data["compared_inbox"] == 1
    assert _files(paths.inbox) == [waiting] and (paths.inbox / waiting).read_bytes() == before
    assert not paths.inbox_done.exists()


def test_a_seed_in_the_drop_folder_is_compared_and_an_empty_one_is_skipped(cli, new_idea, paths, config, tmp_path):
    drop = tmp_path / "phone-ideas"
    drop.mkdir()
    config(drop_folder=str(drop))
    (drop / "walk.txt").write_bytes(b"Classify bird song with graph networks")
    (drop / "blank.txt").write_bytes(b"  \n")
    query = new_idea(BIRDS)
    code, out = cli("idea", "similar", query)
    assert code == 0, out
    results = out["data"]["results"]
    assert [(r["kind"], r.get("file"), r.get("source")) for r in results] == [("inbox", "walk.txt", "drop")]
    assert out["data"]["compared_inbox"] == 1
    assert _files(drop) == ["blank.txt", "walk.txt"]                    # nothing moved, nothing deleted


def test_text_on_standard_input_meets_the_waiting_seeds_too(cli, stdin, paths):
    waiting = cli("idea", "capture", BIRDS)[1]["data"]["file"]
    stdin("graph neural networks that classify bird song")
    code, out = cli("idea", "similar", "-")
    assert code == 0 and out["data"]["results"][0]["file"] == waiting


def test_a_waiting_seed_is_embedded_once_and_dropped_from_the_cache_when_taken_in(cli, new_idea, paths):
    query = new_idea(ZEBRA)
    waiting = cli("idea", "capture", BIRDS)[1]["data"]["file"]
    first = cli("idea", "similar", query)[1]["data"]
    assert first["embedded"] == 2
    again = cli("idea", "similar", query)[1]["data"]
    assert again["embedded"] == 0 and again["from_cache"] == 2
    taken = cli("idea", "intake", waiting)[1]["data"]["id"]
    after = cli("idea", "similar", query)[1]["data"]
    assert [(r["kind"], r.get("id")) for r in after["results"]] == [("idea", taken)]
    assert after["compared_inbox"] == 0


def test_idea_results_say_they_are_ideas(cli, new_idea):
    one = new_idea(ZEBRA)
    new_idea(BIRDS)
    results = cli("idea", "similar", one)[1]["data"]["results"]
    assert results and all(r["kind"] == "idea" for r in results)
