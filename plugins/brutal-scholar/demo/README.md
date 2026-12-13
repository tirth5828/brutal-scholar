# The brutal-scholar demo folder

What `brutal-scholar demo install <dir>` builds, so you can try every path before you
point brutal-scholar at your own files.

- `manifest.json`: 20 open-access arXiv papers on two themes (evaluating retrieval-augmented
  generation; parameter-efficient fine-tuning), plus one more that plays the researcher's draft.
  Each has its arXiv ID and version, title, authors, year and licence. Only CC BY 4.0,
  CC BY-SA 4.0 and CC0 papers are listed; each licence was read from arXiv's OAI-PMH record
  on 2026-12-13. No PDF ships with the plugin: the install fetches each one from arXiv,
  one request every 3 seconds.
- **The draft is not the researcher's work.** `drafts/faithfulness-draft.pdf` is the real,
  published paper arXiv:2406.13692 (CC BY 4.0), posing as a draft so the reviewer has
  something to review. A prior-work search may find the original; that is expected.
- `records/`: two projects (one writing to a deadline three weeks out, one running
  experiments), five experiments with dependencies and GPU needs, a team of two fictional
  collaborators (`example.org` addresses) and a venue watch list. Dates are set relative to
  the install day; every venue date is marked "demo, not real".
- `seeds/`: two ideas waiting in the inbox, one crisp and one vague, as if dictated.

The researcher, Riley Example, is fictional and wrote none of the papers. All other names
in `records/` are fictional too. The papers' authors are credited in `manifest.json`.
