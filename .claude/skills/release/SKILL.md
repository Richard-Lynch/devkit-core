---
name: release
description: Release devkit-core (lifecycle L5) by tagging a green main as vX.Y.Z and pushing the tag, so Renovate can bump dk's pin downstream. Use when the user asks to release, tag or publish devkit-core / dk.
user-invocable: true
disable-model-invocation: true
allowed-tools:
  - Bash(make release:*)
---

# Release devkit-core (L5)

`make release` runs on the host: it pushes the tag as you and asks `gh` about CI. Releasing starts
before it. A merged PR bumps `[project].version` (python/pyproject.toml) and adds its
`python/CHANGELOG.md` section, and that merge commit is what gets tagged.

1. `make release VERSION=vX.Y.Z ARGS=--dry-run` runs every check and lists the shipped changes
   since the last tag. It writes nothing.
2. Confirm the version with the user. A patch is for fixes. A minor is for new commands or flags.
   A major is for a changed command, flag, message, exit code or schema, the CLI contract.
3. `make release VERSION=vX.Y.Z` creates the annotated tag `vX.Y.Z` on HEAD and pushes it.
   Consumers pin its commit SHA, and Renovate bumps them.

## Refusals (`dk: ...`, exit 1; nothing is tagged)

| Message                                                    | Meaning and fix                                                                          |
| ---------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `on <branch>, not main`                                    | Release from `main` only: `git switch main`.                                             |
| `the tree is not clean`                                    | Commit or stash first; untracked files count too.                                        |
| `main is not at origin/main`                               | Local main is ahead of or behind GitHub: pull (or merge the PR) first.                   |
| `no CI run on <sha> yet`                                   | CI has not started on that commit: wait, then retry.                                     |
| `CI on <sha> is not green: <workflow> (<state>)`           | Every run must have completed successfully. Wait for running ones; fix failed ones by PR. |
| `'X' is not vX.Y.Z`                                        | Pass VERSION as `v` plus three numbers, e.g. `v0.4.0`.                                   |
| `vX.Y.Z is not newer than the newest tag ...`              | Pick a version above the newest `v*` tag (semver order).                                 |
| `nothing shipped changed since ...`                        | No `shipped` path in `.github/release-rules.json` changed, so there is nothing to release. |
| `pyproject.toml: [project].version is 'A', not 'B'`        | The version bump PR has not merged, or VERSION is wrong: bump by PR, or fix VERSION.     |
| `gh ...` / `git ...`                                       | The tool failed (e.g. `gh auth login`); the message is its own.                          |

Never tag by hand or retry with a different VERSION to get past a refusal: fix the cause. Tags
are immutable (the `version-tags` ruleset).
