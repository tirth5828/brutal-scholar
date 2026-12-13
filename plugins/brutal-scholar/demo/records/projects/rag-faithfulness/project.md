---
id: rag-faithfulness
title: Faithfulness monitoring for retrieval-augmented generation
stage: writing
venues:
- key: acl
  year: {{year:+21}}
  track: main
deadline: '{{date:+21}}'
folders:
- '{{root}}/papers-demo/drafts'
drafts:
- '{{root}}/papers-demo/drafts/faithfulness-draft.pdf'
ideas: []
team: faithful-rag
pin: null
waiting_on_me:
- Rewrite the related-work section after the internal review
- Answer Mira's comments on the evaluation section
blockers:
- The human agreement study needs a second annotator
created: '{{time:-75}}'
updated: '{{time:-2}}'
---

The draft is in papers-demo/drafts. It monitors faithfulness while the model decodes,
instead of checking the answer afterwards.

- Main results are in; the ablation without the retrieval-score features is ready to run.
- Tomas owns the human agreement study; Mira reads the evaluation section.
- Before submission: page limit, anonymity, the responsible-NLP checklist.
