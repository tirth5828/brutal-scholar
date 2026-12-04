---
name: doctor
description: Health check for brutal-scholar, the key-free research assistant built on your own paper library. Runs the brutal-scholar doctor command and reports each prerequisite as pass, warn or fail with its fix (Python and libraries, uv, git, the installed command and its version, the data folder, disk space, the embedding model, the search index, key-like environment variables by name only, and the edition). Use when the user runs /brutal-scholar:doctor, asks whether brutal-scholar is installed or working, or when a brutal-scholar command fails in a way its own fix does not explain.
---

# brutal-scholar doctor

Check that everything brutal-scholar needs is in place, show what is not, and offer the safe fixes.

## Run it

```
brutal-scholar doctor --json
```

If the shell cannot find the command, it is not installed or not on PATH: run the `brutal-scholar:setup` skill, which installs it.

The command prints one JSON object. `data.status` is the overall result (`pass`, `warn` or `fail`), `data.summary` counts the checks by status, and `data.checks` is a list of `{"id", "status", "detail", "fix"}`. Doctor exits 0 whenever it could run: a failing check is a finding, not an error. If `ok` is false, show `error.message` and `error.fix`.

Doctor does not contact the network. Whether the sources answer (`--probe-sources`) is coming in a later version.

## Report

1. Start with one line: the overall status, the edition (`data.edition`) and the data folder (`data.data_dir`, or "not set up yet").
2. Show a short table of the checks that did not pass, failures first: check, status, what is wrong, the fix. Use the `detail` and `fix` text as given.
3. Give the count of passing checks. Do not list them unless the user asks.

Key-like environment variables are reported by NAME only. Never print, read or test the value of any of them. If `ANTHROPIC_API_KEY` is named, pass its warning on as written: headless and background runs would bill that key instead of the user's subscription.

## Offer the fixes

Offer to apply the safe ones, and wait for a yes before running anything.

Safe to run for the user:

- A missing or stale search index: `brutal-scholar index sync --json`. It rebuilds the index from the plain files; nothing in the library changes.
- A missing embedding model: `brutal-scholar models pull --json`. A 67 MB download, once. Ask first.
- An installed version that differs, a library that does not import, the wrong Python, or a command that is not on PATH: run the `brutal-scholar:setup` skill. Its first step reinstalls the command and it keeps every answer.
- No data folder yet: run the `brutal-scholar:setup` skill.

Only the user can do these; explain them and do not attempt them:

- Unsetting an environment variable in their shell profile.
- Turning on Windows long paths (it needs an administrator).
- Moving the data folder out of a synced folder or out of another git repository. After they move it, the `brutal-scholar:setup` skill points brutal-scholar at the new place.
- Installing `uv` or `git`.

After applying fixes, run `brutal-scholar doctor --json` once more and report what changed.
