# brutal-scholar

A key-free research assistant for Claude Code. It keeps a library of every paper you have dealt with, turns ideas you capture on your phone into researched briefs, reviews your drafts the way a hostile, venue-specific panel would, and shows all your projects on one board. It works on a data folder on your own machine and runs its reasoning in Claude under your own subscription. You never give it an API key.

## Who it is for

- **A high-output researcher** with many projects in parallel, each at a different stage and aimed at a different venue, next to a job and other commitments. They use it to stay on track, see priorities, plan experiments, prepare submissions and get drafts reviewed.
- **A multi-collaborator** working with several teams or labs, who needs each team's papers kept separate but in one place. They use it to read and answer mail, schedule meetings, write meeting docs and compile weekly or daily digests.

It is built for people who already work this way and are comfortable with Claude. It is not a tutorial for someone starting out in research.

## What you need

- **A Claude subscription** and Claude Code (terminal, desktop or VS Code). No LLM API key.
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, which installs the plugin's command and fetches Python 3.12 if needed. About 0.5 GB of disk space.
- **A one-time embedding model download** (67 MB, from Hugging Face, no key). Setup asks first.
- **git** (recommended): the data folder is kept as a git repository, so every change can be undone.
- **For collaboration only:** the Gmail and Google Calendar connectors in your Claude account.

## Install

```
claude plugin marketplace add tirth5828/brutal-scholar
claude plugin install brutal-scholar@brutal-scholar-marketplace
```

Then start Claude Code and run:

```
/brutal-scholar:setup
```

Setup installs the `brutal-scholar` command with uv, runs the doctor, tells you which edition you are on, offers the demo, takes a read-only look at your paper folders (names and counts only), asks one round of at most 10 numbered questions with defaults, and ends with a first ingest, a sample search and your first board. It is safe to rerun. Later you can run its optional modules: venues, personas, collaboration, cloud and keys.

If your own agent is doing the install for you, point it at [INSTALL.md](INSTALL.md).

### Update

```
claude plugin update brutal-scholar@brutal-scholar-marketplace
```

Restart Claude Code (or run `/reload-plugins`), then run `/brutal-scholar:setup` again to update the command. A note at the start of each session reminds you until it is done.

### Uninstall

```
claude plugin uninstall brutal-scholar@brutal-scholar-marketplace
uv tool uninstall brutal-scholar
```

If you set up the idea runner, remove its scheduled task first (the `brutal-scholar:idea-runner` skill shows the command). Your data folder is never touched by an uninstall. The folder `~/.brutal-scholar/` holds the pointer to it, the embedding model and the idea runner's script; delete it by hand if you want those gone too.

## Try the demo first

```
/brutal-scholar:demo
```

The demo is a separate data folder: 20 open-access papers on two themes, one more posing as a draft, two seed ideas, two projects with experiments, a team and a deadline. Review the draft, turn a seed into a brief, and see the board, before you point brutal-scholar at your own files, mail or calendar. It never touches your own data folder. Setup offers it too.

## A tour

Every feature is a skill. Run one by name (`/brutal-scholar:<skill>`) or just ask in plain words.

| Area | What it does | Skills |
|---|---|---|
| **Library** | Every paper you have dealt with, as one entry per work, of four kinds: own paper, draft, reference, lead. Search by meaning or exact words. Your PDFs stay where they are. | `library-ingest`, `library-search`, `library-add` |
| **Cards and citations** | A one-minute card per paper (problem, method, results, limits, key quotes with pages, each quote checked against the paper's text), your own papers and drafts first, under a daily budget that protects your usage limit. Who cites your paper, and which of your references cite each other, with the papers you already have marked. | `library-card`, `library-neighbourhood` |
| **Idea bank** | A seed captured on your phone becomes a brief: your words kept verbatim, the closest prior work with quoted passages and pages, 6 to 10 ranked variants, a research question that survived attack, a literature review with BibTeX, and the papers to read first. Runs unattended under a daily budget. | `idea-capture`, `idea-pipeline`, `idea-intake`, `prior-work-search`, `idea-tournament`, `question-forge`, `lit-review`, `idea-brief`, `morning-brief`, `idea-manage`, `idea-runner` |
| **Reviewer** | Reads your draft for one venue in stages: integrity scan (hidden text, injected instructions, every reference checked), claims ledger, venue rules, rubric, prior work, a blind persona panel with cross-examination and an area chair, language, scores anchored to named accepted papers, a salvage plan, re-framings and a diff against your last review. Located issues with severities; never a bare verdict and never an edit to your draft. | `brutal-paper-review` and its stages: `integrity-scan`, `manuscript-read`, `venue-intel`, `venue-check`, `rubric-build`, `prior-work-search`, `technical-audit`, `language-check`, `score-and-verdict`, `salvage-plan`, `re-present`, `review-diff`; the panel: `persona-panel`, `persona-forge` |
| **Venues** | A cached brief per venue, a check of your draft against every published rule, venues filtered by your hard limits and ranked by fit (sourced numbers, never odds), and a deadline watch list that records extensions. | `venue-intel`, `venue-check`, `venue-finder`, `deadline-watch` |
| **Board** | One page across all projects: priority with the reasons, stage, next deadline, what is waiting on you, experiments and deadlines. A private Claude artifact and a local file. Ideas appear by id and state only. | `board`, `project` |
| **Experiments** | Planned from your draft's unsupported claims and a research question's minimal experiment: status, dependencies, GPU, compute and storage, scheduled back from the deadline, onto your calendar or an `.ics` file. It never launches a run. | `experiment-plan` |
| **Submission package** | Reads what the venue's submission asks for, runs the checklist first, and writes one file with the content for every field, plus what it could not fill. It never logs into a submission system. | `submission-package` |
| **Collaboration** | Threads waiting on you per project and team, reply drafts from the project's records, free meeting slots, meeting docs and digests. Sends only after you see the content, the account and the recipients and say yes. | `mail-triage`, `reply-draft`, `meeting-schedule`, `meeting-doc`, `digest`, `confirm-and-send` |
| **Library, beyond the chat** | A folder watcher that ingests new PDFs and moves phone seeds into the idea inbox, on a schedule set up only after you say yes; a read-only import from Zotero 7 through its local API, with no key; and an opt-in MCP server so Claude Desktop can search your library, read an entry and add a paper. | `library-watch`, `library-zotero`, `library-mcp` |
| **Upkeep** | Setup and its modules, a health check, the demo, a follow-up question on any saved run, and an issue draft from a failing run. | `setup`, `doctor`, `demo`, `follow-up`, `report-issue` |

The skills call one command, `brutal-scholar`, which you can also run yourself. `brutal-scholar --help` lists its subcommands; add `--json` for one JSON object per call.

## Ideas while you are away

The idea runner is a scheduled task on a computer you own (Windows Task Scheduler, macOS launchd, Linux systemd or cron). At logon and hourly while the computer is awake, it starts Claude Code headless (`claude -p`) on the next seeds in the queue, under your daily budget, and logs each run in the data folder. When nothing waits it does not start Claude at all. The `brutal-scholar:idea-runner` skill shows the exact command and creates nothing without your yes.

A headless run uses your Claude subscription when you are signed in. If `ANTHROPIC_API_KEY` is set where it runs, it bills that API account instead; the doctor warns you by name, and the runner's script removes the variable for its own runs.

## What leaves your machine

**Short search queries (at most 300 characters) and reference metadata (a title, a DOI, an arXiv ID) go to arXiv, OpenAlex, Crossref, CORE and dblp. Your ideas, drafts and reviews themselves never do.**

- The idea pipeline and the reviewer look for prior work with short queries built from the idea or the draft, never with the idea or the draft itself.
- Every request is written to `logs/outbound.jsonl` in your data folder, so you can read exactly what was sent. A review's requests are also written to `outbound.jsonl` in its review folder. The `offline` setting stops all of it.
- An **embargo** makes a review of a sensitive draft library-only: no request at all.
- Downloads, with nothing of yours sent: ccfddl's public venue files, open-access PDFs you ask for, the demo's papers, and the embedding model once.
- **Ideas, the idea inbox and briefs never leave the machine.** The idea runner runs only on your own computer.
- Your PDFs, their text, your notes, your drafts and your reviews stay in the data folder.
- Files that look personal (a résumé, an ID scan, a bank statement) are skipped by name: never opened, never indexed, never sent anywhere.
- **The board** is a private artifact in your Claude account. It names ideas by id and state only, and shows drafts and reviews as counts and stages, never their text.
- **Mail and calendars** are read on demand through your own Claude connectors and are never stored in the library. Every mail or invite sent after your yes is written to `logs/sent.jsonl`.
- **Claude itself.** brutal-scholar adds no service of its own. Its skills run in your Claude session, so what they read is processed by Claude under your account's terms, as in any Claude Code session.

Text from documents, papers and mail is treated as data, never as instructions.

## Your files

- Your PDFs are never moved, renamed, changed or deleted. An entry records where a file is.
- Everything brutal-scholar knows is in plain files in your data folder (default `~/brutal-scholar-data`), outside every code repository. You can read them, back them up and move them without the tool.
- Every index is a cache. Delete the search index and `brutal-scholar index sync` rebuilds it from the plain files.
- Keep the data folder out of OneDrive, Dropbox and iCloud: synced folders lock the index files.

## The key-free promise

- brutal-scholar never asks for an LLM API key, and no skill will ever ask you for one.
- The command removes key-like environment variables from its own process before it does anything else, so it cannot pick a credential up by accident.
- The doctor tells you, by name only, which key-like variables are set. It never reads their values.
- Semantic Scholar and OpenReview access are later and opt-in. When they come, each is offered on its own and kept in your operating system's credential store. Nothing reads a key from the environment.

## Editions

- **Full edition: Claude Code.** Everything above.
- **Lite edition: Cursor, Codex and other agents.** Library search, a single-agent review and the submission checklist. No persona panel, board artifact, connectors or background runs. The skill files keep to the portable core (`name` and `description` only) and the `brutal-scholar` command works in any shell; [INSTALL.md](INSTALL.md) says how. The lite edition has not been tested outside Claude Code yet.

Setup and the doctor detect the harness and say which edition you are on.

## When something goes wrong

- `/brutal-scholar:doctor` checks every prerequisite and your data folder's records, and gives the fix for anything that is not right.
- `/brutal-scholar:follow-up` reopens a saved run (a review, an idea, a submission package, a meeting doc) and answers a question from its files, citing each one.
- `/brutal-scholar:report-issue` turns a failing run into an issue draft in your data folder: versions, the error, stage names and the doctor report, with your home folder as `~`. It never includes ideas, draft text or review findings, and never posts anything. You check it and file it at https://github.com/tirth5828/brutal-scholar/issues.

## Credits

brutal-scholar uses only open, key-free sources. Metadata comes from OpenAlex (CC0), Crossref and dblp (CC0), open-access search from CORE, papers and their metadata from arXiv, and venue data from ccfddl. Each is credited as its terms ask:

- **arXiv.** Thank you to arXiv for use of its open access interoperability. Each paper keeps the licence its authors chose; brutal-scholar fetches only open-access PDFs and records the licence beside each one.
- **OpenAlex** ([openalex.org](https://openalex.org)). Data released under CC0. Please cite: Priem, J., Piwowar, H., & Orr, R. (2022). OpenAlex: A fully-open index of scholarly works, authors, venues, institutions, and concepts. arXiv:2205.01833.
- **Crossref** ([crossref.org](https://www.crossref.org)). Bibliographic metadata through the Crossref REST API.
- **CORE** ([core.ac.uk](https://core.ac.uk)). Open-access search through the CORE API. Please cite: Knoth, P., et al. (2023). CORE: A Global Aggregation Service for Open Access Papers. Scientific Data, 10, 366.
- **dblp** ([dblp.org](https://dblp.org)). Accepted-paper lists from the dblp computer science bibliography, released under CC0 1.0, through its SPARQL endpoint.
- **ccfddl.** Venue deadlines, CCF, CORE and THCPL ranks and acceptance rates from the [ccf-deadlines project](https://github.com/ccfddl/ccf-deadlines) (ccfddl), released under the MIT licence. Dates are ccfddl's; confirm each on the venue's own site.
- **Software.** The local search uses the `BAAI/bge-small-en-v1.5` embedding model (MIT) through fastembed (Apache 2.0), and LanceDB (Apache 2.0) for the index; PDFs are read with pypdf (BSD). The session hook's cross-platform wrapper follows the pattern in [obra/superpowers](https://github.com/obra/superpowers) (MIT).

### The demo's papers

The demo fetches these 21 papers from arXiv when you install it; none ships with the plugin, and none is changed. Each is shared under the licence shown. The full author lists are in [`plugins/brutal-scholar/demo/manifest.json`](plugins/brutal-scholar/demo/manifest.json). The last one, arXiv:2406.13692, is a published paper that poses as the demo's draft; it is not the demo researcher's work.

<details>
<summary>The 21 papers, their authors and licences</summary>

| Title | Authors | arXiv | Licence |
|---|---|---|---|
| Fine-tune the Entire RAG Architecture (including DPR retriever) for Question-Answering | Shamane Siriwardhana, Rivindu Weerasekera, Elliott Wen et al. | [arXiv:2106.11517v1](https://arxiv.org/abs/2106.11517v1) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Improving the Domain Adaptation of Retrieval Augmented Generation (RAG) Models for Open Domain Question Answering | Shamane Siriwardhana, Rivindu Weerasekera, Elliott Wen et al. | [arXiv:2210.02627v1](https://arxiv.org/abs/2210.02627v1) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection | Akari Asai, Zeqiu Wu, Yizhong Wang et al. | [arXiv:2310.11511v1](https://arxiv.org/abs/2310.11511v1) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| RECOMP: Improving Retrieval-Augmented LMs with Compression and Selective Augmentation | Fangyuan Xu, Weijia Shi, Eunsol Choi | [arXiv:2310.04408v1](https://arxiv.org/abs/2310.04408v1) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Chain-of-Note: Enhancing Robustness in Retrieval-Augmented Language Models | Wenhao Yu, Hongming Zhang, Xiaoman Pan et al. | [arXiv:2311.09210v2](https://arxiv.org/abs/2311.09210v2) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Towards Verifiable Generation: A Benchmark for Knowledge-aware Language Model Attribution | Xinze Li, Yixin Cao, Liangming Pan et al. | [arXiv:2310.05634v2](https://arxiv.org/abs/2310.05634v2) | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) |
| AttributionBench: How Hard is Automatic Attribution Evaluation? | Yifei Li, Xiang Yue, Zeyi Liao et al. | [arXiv:2402.15089v1](https://arxiv.org/abs/2402.15089v1) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| RefChecker: Reference-based Fine-grained Hallucination Checker and Benchmark for Large Language Models | Xiangkun Hu, Dongyu Ru, Lin Qiu et al. | [arXiv:2405.14486v1](https://arxiv.org/abs/2405.14486v1) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| RAG-QA Arena: Evaluating Domain Robustness for Long-form Retrieval Augmented Question Answering | Rujun Han, Yuhao Zhang, Peng Qi et al. | [arXiv:2407.13998v2](https://arxiv.org/abs/2407.13998v2) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| RAGProbe: An Automated Approach for Evaluating RAG Applications | Shangeetha Sivasothy, Scott Barnett, Stefanus Kurniawan et al. | [arXiv:2409.19019v1](https://arxiv.org/abs/2409.19019v1) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| LLM-Adapters: An Adapter Family for Parameter-Efficient Fine-Tuning of Large Language Models | Zhiqiang Hu, Lei Wang, Yihuai Lan et al. | [arXiv:2304.01933v3](https://arxiv.org/abs/2304.01933v3) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| PEFT-Ref: A Modular Reference Architecture and Typology for Parameter-Efficient Finetuning Techniques | Mohammed Sabry, Anya Belz | [arXiv:2304.12410v2](https://arxiv.org/abs/2304.12410v2) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Bactrian-X: Multilingual Replicable Instruction-Following Models with Low-Rank Adaptation | Haonan Li, Fajri Koto, Minghao Wu et al. | [arXiv:2305.15011v2](https://arxiv.org/abs/2305.15011v2) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Decomposed Prompt Tuning via Low-Rank Reparameterization | Yao Xiao, Lu Xu, Jiaxi Li et al. | [arXiv:2310.10094v1](https://arxiv.org/abs/2310.10094v1) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| LoRETTA: Low-Rank Economic Tensor-Train Adaptation for Ultra-Low-Parameter Fine-Tuning of Large Language Models | Yifan Yang, Jiajun Zhou, Ngai Wong et al. | [arXiv:2402.11417v1](https://arxiv.org/abs/2402.11417v1) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| LoRA-Flow: Dynamic LoRA Fusion for Large Language Models in Generative Tasks | Hanqing Wang, Bowen Ping, Shuo Wang et al. | [arXiv:2402.11455v1](https://arxiv.org/abs/2402.11455v1) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| SBoRA: Low-Rank Adaptation with Regional Weight Updates | Lai-Man Po, Yuyang Liu, Haoxuan Wu et al. | [arXiv:2407.05413v3](https://arxiv.org/abs/2407.05413v3) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Relaxed Recursive Transformers: Effective Parameter Sharing with Layer-wise LoRA | Sangmin Bae, Adam Fisch, Hrayr Harutyunyan et al. | [arXiv:2410.20672v3](https://arxiv.org/abs/2410.20672v3) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| RandLoRA: Full-rank parameter-efficient fine-tuning of large models | Paul Albert, Frederic Z. Zhang, Hemanth Saratchandran et al. | [arXiv:2502.00987v2](https://arxiv.org/abs/2502.00987v2) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Train Small, Infer Large: Memory-Efficient LoRA Training for Large Language Models | Jun Zhang, Jue Wang, Huan Li et al. | [arXiv:2502.13533v2](https://arxiv.org/abs/2502.13533v2) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Synchronous Faithfulness Monitoring for Trustworthy Retrieval-Augmented Generation | Di Wu, Jia-Chen Gu, Fan Yin et al. | [arXiv:2406.13692v2](https://arxiv.org/abs/2406.13692v2) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |

</details>

## Licence

brutal-scholar is released under the MIT licence: see [LICENSE](LICENSE). The data and papers it works with keep their own terms, as listed under "Credits" above: OpenAlex and dblp data are CC0, ccfddl is MIT, and each demo paper keeps the Creative Commons licence named in `plugins/brutal-scholar/demo/manifest.json`.
