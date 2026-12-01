# devkit-core progress (template-core v2 lift)

The dk workstream of template-core v2 (Richard-Lynch/template-core#12). A restart resumes from here.
Releases batch merged PRs: bump `[project].version`, rename CHANGELOG's Unreleased section, the
owner merges and tags, then template-core's `DEVKIT_CORE_REF` pin is bumped in a template-core PR.

## v0.3.0: released (acebeda)

- [x] #5 `dk python smoke`: bounded retry/backoff for the MCP probe (branch `fix/smoke-mcp-retry`).
- [x] template-core#25 `dk stack add|remove` (branch `feat/dk-stack`); then a template-core PR
  deletes `tools/stack.py`, points `add-stack`/`remove-stack` at `dk stack`, bumps the pin:
  template-core branch `feat/dk-stack` (worktree `~/code/template-core-dk-stack`), D88; waits
  for the v0.3.0 tag to pin its SHA.
- [ ] Requests from the other workstreams (below).

## v0.3.1 (release PR: `feat/repo-undeclared-rulesets`)

- [x] ci-lead (template-core#35): `dk repo check|apply` report and delete live rulesets that no
  `.github/rulesets/*.json` declares (a removed stack's `ci-<stack>`).

## Requests from other workstreams

- [x] lifecycle-lead: `dk release tag VERSION [--dry-run]` for L5 (branch `feat/release-tag`), plus
  `make release` and the `release` skill here. Open: `HOST_TARGETS += release` in project.mk does
  not reach the bridge, because the template-owned Makefile includes project.mk only in the
  devcontainer (template-core v2's too), so the host still forwards `make release`. That needs a
  template change: include project.mk on the host before make/bridge.mk (template-core #61, D119).
- [x] ci-lead: devkit-core's ci.yml/drift.yml pinned to workflows-python `v2`'s commit by SHA (6c9765c) by hand (v3 needs template-core v2's `tools/dev.py env`; no exact tag holds today's v2): a
  documented one-off (team-lead) until devkit-core moves onto template-core v2 after v2.0.0 (OD-10).
- [ ] team-lead: template-core#42 module kinds, then #43 the python `integration` kind.
