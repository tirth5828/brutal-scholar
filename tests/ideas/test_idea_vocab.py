"""`idea vocab`: multi-word terms and acronyms from own papers and references, for jargon correction."""


def _terms(cli, *extra):
    code, out = cli("idea", "vocab", *extra)
    assert code == 0, out
    return out["data"]


def test_terms_come_from_own_papers_drafts_and_references_but_not_leads(cli, entry):
    entry("LoRA: Low-Rank Adaptation of Large Language Models", kind="own-paper",
          abstract="We freeze the weights and train low-rank adaptation matrices. LoRA cuts memory for "
                   "large language models such as GPT-3.")
    entry("Retrieval-Augmented Generation for Knowledge-Intensive NLP", kind="reference",
          abstract="RAG combines large language models with dense passage retrieval.")
    entry("Our draft on speculative decoding", kind="draft", abstract="Speculative decoding with draft models.")
    entry("Unrelated Lead about Protein Folding with AlphaFold", kind="lead",
          abstract="AlphaFold predicts protein folding.")
    data = _terms(cli)
    terms = {t["term"]: t for t in data["terms"]}
    assert data["entries_read"] == 3
    assert terms["large language models"]["entries"] == 2 and terms["large language models"]["kind"] == "phrase"
    assert {"LoRA", "GPT-3", "RAG", "NLP"} <= set(terms)
    assert terms["LoRA"]["kind"] == "acronym" and terms["LoRA"]["count"] == 2
    assert "low-rank adaptation" in terms and "speculative decoding" in terms
    assert "dense passage retrieval" not in terms             # once, in one abstract: not yet a term
    assert "large language" not in terms                      # always inside "large language models"
    assert not any("protein" in t.lower() or t == "AlphaFold" for t in terms)
    assert not any(w in t.split() for t in terms for w in ("the", "we", "with", "of"))


def test_a_title_in_capitals_gives_no_fake_acronyms(cli, entry):
    entry("TRACKING ZEBRA MIGRATION WITH LOW-COST COLLARS", abstract="")
    terms = {t["term"] for t in _terms(cli)["terms"]}
    assert not {"TRACKING", "ZEBRA", "MIGRATION", "COLLARS"} & terms
    assert "tracking zebra migration" in terms


def test_plural_acronyms_fold_into_one(cli, entry):
    entry("Pruning CNNs", abstract="A CNN is pruned; CNNs shrink.")
    terms = {t["term"]: t for t in _terms(cli)["terms"]}
    assert terms["CNN"]["count"] == 3 and "CNNs" not in terms


def test_n_caps_the_list(cli, entry):
    entry("Graph Neural Networks for Bird Song", abstract="GNN models and CNN baselines for bird song audio.")
    data = _terms(cli, "-n", "2")
    assert len(data["terms"]) == 2 and data["total"] > 2
    assert cli("idea", "vocab", "-n", "-1")[0] == 2


def test_an_empty_library_gives_an_empty_list(cli):
    assert _terms(cli) == {"terms": [], "total": 0, "entries_read": 0, "kinds": ["own-paper", "draft", "reference"]}
