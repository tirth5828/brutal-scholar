---
name: doctor
description: Health check for brutal-scholar, the key-free research assistant built on your own paper library. Runs the brutal-scholar doctor command and reports each prerequisite as pass, warn or fail with its fix - Python and libraries, uv, git, the installed command and its version, the data folder, disk space, the embedding model, the search index, the config, the persona files, the watch list and approaching deadlines, the venue data's age, the drop folder, seeds waiting and the idea budget, the board's last build, the outbound log, key-like environment variables by name only, and the harness and edition. Use when the user runs /brutal-scholar:doctor, asks whether brutal-scholar is installed or working, or when a brutal-scholar command fails in a way its own fix does not explain.
---

# brutal-scholar doctor

Check that everything brutal-scholar needs is in place, show what is not, and offer the safe fixes.

## Run it

```
brutal-scholar doctor --json
```

If the shell cannot find the command, it is not installed or not on PATH: run the `brutal-scholar:setup` skill, which installs it.

The command prints one JSON object. `data.status` is the overall result (`pass`, `warn` or `fail`), `data.summary` counts the checks by status, `data.checks` is a list of `{"id", "status", "detail", "fix"}`, and `data.notes` lists what only Claude itself can show. Doctor exits 0 whenever it could run: a failing check is a finding, not an error. If `ok` is false, show `error.message` and `error.fix`.

Doctor reads local files only. It does not contact the network, does not load the embedding model, and never reads an idea's seed, a draft or a review: ideas are counted by id, files by name and time. Whether the sources answer (`--probe-sources`) is coming in a later version.

## What it checks

| Area | Checks |
|---|---|
| The command | `python`, `lib-*`, `uv`, `git`, `command`, `installed-version` |
| The data folder | `data-folder` (and `-writable`, `-synced`, `-in-repo`), `disk-space`, `long-paths`, `config` |
| Search | `embedding-model`, `index` |
| The panels | `personas`: the nine built-in persona files and any custom ones parse |
| Venues | `watch-list` (readable), `venue-cache` (ccfddl's data and its age), `deadlines` (watched dates in the next 14 days; a warning inside 7) |
| Ideas | `drop-folder` (there when set), `inbox` (seeds waiting, and for how long), `idea-queue` (today's runs against `idea_daily_runs`) |
| The board and logs | `board` (built since the last change to the records), `outbound-log` (the outbound log and the send log can be written) |
| Safety | `key-variables`, `anthropic-api-key`: names only |
| Edition | `harness`: Claude Code is the full edition; Cursor, Codex and anything else get the lite edition |

## Report

1. Start with one line: the overall status, the edition (`data.edition`, and the harness from `data.harness`) and the data folder (`data.data_dir`, or "not set up yet").
2. Show a short table of the checks that did not pass, failures first: check, status, what is wrong, the fix. Use the `detail` and `fix` text as given.
3. Give the count of passing checks. Do not list them unless the user asks.
4. Then the notes in `data.notes`, one line each: connectors are checked by the user with `/mcp` in Claude Code (Gmail and Google Calendar for collaboration; an artifacts tool for publishing the board), and `/status` shows which account background runs use. Never probe a connector and never read mail or calendar entries to check one.

Key-like environment variables are reported by NAME only. Never print, read or test the value of any of them. If `ANTHROPIC_API_KEY` is named, pass its warning on as written: headless and background runs, including the idea runner's, would bill that API account instead of the user's subscription.

## Offer the fixes

Offer to apply the safe ones, and wait for a yes before running anything.

Safe to run for the user:

- A missing or stale search index: `brutal-scholar index sync --json`. It rebuilds the index from the plain files; nothing in the library changes.
- A missing embedding model: `brutal-scholar models pull --json`. A 67 MB download, once. Ask first.
- Old venue data: `brutal-scholar venue refresh --json`, then `brutal-scholar venue watch check --json` to record any extended deadline. Both fetch ccfddl's public venue list; skip them when the data folder is set to offline.
- A board built before the latest change: `brutal-scholar board build --json`, or the `brutal-scholar:board` skill, which also republishes the artifact.
- Seeds waiting for days: offer the `brutal-scholar:idea-pipeline` skill now, or the `brutal-scholar:idea-runner` skill to research them while the user is away.
- A daily idea budget of 0 with seeds waiting: `brutal-scholar config set idea_daily_runs 3 --json`, with the number the user wants.
- An installed version that differs, a library that does not import, the wrong Python, or a command that is not on PATH: run the `brutal-scholar:setup` skill. Its first step reinstalls the command and it keeps every answer.
- No data folder yet, or no config in it: run the `brutal-scholar:setup` skill.
- Persona files that are missing or broken: the plugin's install is damaged. Ask the user to update it (`claude plugin update brutal-scholar@brutal-scholar-marketplace`) and restart Claude Code.

Only the user can do these; explain them and do not attempt them:

- Unsetting an environment variable in their shell profile.
- Turning on Windows long paths (it needs an administrator).
- Moving the data folder out of a synced folder or out of another git repository. After they move it, the `brutal-scholar:setup` skill points brutal-scholar at the new place.
- Starting the sync app (iCloud, Dropbox) that fills the drop folder.
- Making a read-only log file writable again.
- Installing `uv` or `git`.

After applying fixes, run `brutal-scholar doctor --json` once more and report what changed.

If something still fails and the fix does not help, offer the `brutal-scholar:report-issue` skill. It drafts an issue from the doctor report and the failing command, without ideas, drafts or findings, for the user to check and file.
