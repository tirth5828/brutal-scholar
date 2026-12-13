---
captured: '{{time:-2T21:14:05}}'
via: shortcut
---

Does our faithfulness monitor transfer across retrievers? Hypothesis: a monitor trained on
dense-retriever contexts loses most of its AUROC on BM25 contexts, because it keys on
retrieval-score artefacts. Test: train on DPR contexts, evaluate on BM25 and hybrid contexts
across three QA sets.
