# brutal-scholar

A key-free research assistant for Claude Code. It works on a data folder on your own machine and runs its reasoning in Claude under your own subscription. You never give it an API key.

> **Draft.** This README describes version 0.1.0. Parts marked "coming" are not in this version.

## What it is

| Part | What it does | Status |
|---|---|---|
| **Library** | Every paper you have dealt with, as entries of four kinds (own paper, draft, reference, lead). Search by meaning or by exact words. Your PDFs stay where they are. | In this version |
| **Setup and doctor** | A first-run setup you can rerun, and a health check that reports each prerequisite as pass, warn or fail with its fix. | In this version |
| **Idea bank** | A spoken idea becomes a brief: the closest prior work, a research question that survived attack, the papers to read first. | Coming |
| **Reviewer** | Reads your draft the way a hostile, venue-specific panel would. Located issues with severities, never a bare verdict, never an edit to your draft. | Coming |
| **Venue skills, research board, experiments, submission package, collaboration** | | Coming |
| **Demo data folder** | Open-access papers to try every path before you point it at your own files. | Coming |

## Install

You need Claude Code, [uv](https://docs.astral.sh/uv/getting-started/installation/) and about 0.5 GB of disk space. git is recommended: the data folder is kept as a git repository so that every change can be undone. Python 3.12 is fetched by uv if you do not have it.

```
claude plugin marketplace add tirth5828/brutal-scholar
claude plugin install brutal-scholar@brutal-scholar-marketplace
```

Then start Claude Code and run:

```
/brutal-scholar:setup
```

Setup installs the `brutal-scholar` command with uv, runs the doctor, takes a read-only look at your paper folders (names and counts only), asks one round of at most 10 numbered questions with defaults, and ends with a first real ingest and a sample search. It is safe to rerun.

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

Your data folder is never touched by an uninstall. The folder `~/.brutal-scholar/` holds the pointer to it and the embedding model; delete it by hand if you want those gone too.

## Use

| Say or run | What happens |
|---|---|
| `/brutal-scholar:setup` | First-run setup; rerun it to change an answer or after an update. |
| `/brutal-scholar:doctor` | Checks the installation and shows the fix for anything that is not right. |
| `/brutal-scholar:library-ingest` | Scans your paper folders and adds what it finds. About 12 minutes per 1,000 PDFs; safe to interrupt. |
| `/brutal-scholar:library-search` | "What do I have on …?" Searches your library by meaning or by exact words. |
| `/brutal-scholar:library-add` | Adds one paper from a DOI, an arXiv ID or a title. |

The skills call one command, `brutal-scholar`, which you can also run yourself. `brutal-scholar --help` lists its subcommands; add `--json` for one JSON object per call.

## The key-free promise

- brutal-scholar never asks for an LLM API key, and no skill will ever ask you for one.
- The command removes key-like environment variables from its own process before it does anything else, so it cannot pick a credential up by accident.
- The doctor tells you, by name only, which key-like variables are set in your environment. It never reads their values. It warns in particular about `ANTHROPIC_API_KEY`, because headless and background runs would bill that key instead of your subscription.

## What leaves your machine

**Short search queries and reference metadata (a title, a DOI, an arXiv ID) go to arXiv, OpenAlex and Crossref. Nothing else.**

- Every request is written to an outbound log in your data folder, so you can read exactly what was sent.
- One switch (`offline`) stops all of it.
- Your PDFs, their text, your notes, your drafts and your ideas never leave the machine.
- Files that look personal (a résumé, an ID scan, a bank statement) are skipped by name: never opened, never indexed, never sent anywhere.
- Text from documents is treated as data, never as instructions.

What it downloads: at install, uv fetches Python 3.12 and the pinned libraries. Once, with your agreement, the command fetches the embedding model (about 67 MB, from Hugging Face, without a key). Nothing is uploaded by either.

## Your files

- Your PDFs are never moved, renamed, changed or deleted. An entry records where a file is.
- Everything brutal-scholar knows is in plain files in your data folder (default `~/brutal-scholar-data`), outside every code repository. You can read them, back them up and move them without the tool.
- The search index is a cache. Delete it and `brutal-scholar index sync` rebuilds it from the plain files.
- Keep the data folder out of OneDrive, Dropbox and iCloud: synced folders lock the index files.

## Editions

- **Full edition: Claude Code.** Everything described here.
- **Lite edition: Cursor, Codex and other harnesses. Coming.** Library search, a single-agent review and the submission checklist, without the persona panel, the board, connectors or background runs. The skill files already keep to the portable core (`name` and `description` only), and the `brutal-scholar` command works in any shell.

## Credits

Thank you to arXiv for use of its open access interoperability.

Metadata comes from OpenAlex (CC0), Crossref and dblp.

The local search uses the `BAAI/bge-small-en-v1.5` embedding model through fastembed, and LanceDB for the index.

## Licence

Coming before the public release.
