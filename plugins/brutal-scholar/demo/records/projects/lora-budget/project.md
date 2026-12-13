---
id: lora-budget
title: Low-rank adaptation under a fixed GPU budget
stage: experiments
venues:
- key: icml
  year: {{year:+66}}
  track: main
deadline: '{{date:+66}}'
folders: []
drafts: []
ideas: []
team: faithful-rag
pin: null
waiting_on_me:
- Approve the rank sweep grid before the cluster slot
blockers:
- The cluster quota for four A100s is not confirmed
created: '{{time:-40}}'
updated: '{{time:-1}}'
---

Question: at a fixed GPU-hour budget, does spending parameters on a few layers with a
higher rank beat a uniform low rank everywhere?

- The rank sweep comes first; the layer-wise allocation reuses its checkpoints.
- No writing until both experiments are done.
