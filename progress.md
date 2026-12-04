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

## v0.3.1: released (f6cd20d)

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
- [x] team-lead: template-core#42 module kinds (dk side, PR #11, v0.4.0); #43's contract check
  in `dk deps check`; the template side is template-core `feat/module-kinds` (D120) and PR #56.
- [x] web-next (template-core#39): REPO.md `stacks` accept kebab-case (v0.4.0).

## v0.4.0: released (5bb798f): #10 `dk release tag` + #11 module kinds

## v0.5.0 (release PR: `feat/release-self-pins`): #12 friction + #13 stack seeds + #14 self-pins

- [x] lifecycle-lead (#40): `dk template-why FILE...`, `dk friction DRAFT.md [--dry-run]
  [--no-search]`, and `dk release tag` commenting on friction issues closed since the previous tag
  (gated on `gh repo view` = template-core); `labels` in repo-settings.json (`feat/friction`).
- [x] db-layer: `dk stack remove` also deletes the stack's files outside its directory (seeds in
  python's `common`), found by rendering the template at `_commit` with and without the stack
  (branch `feat/stack-remove-seeds`).
- [x] lifecycle-lead: `dk release tag` self-pins (two passes) and the major-bump rule for a
  deleted shipped path (`feat/release-self-pins`).

## v0.5.0: released (e75c2d7). v0.5.1: `dk friction` reports origin as owner/repo only (security)

## Next

- [ ] template-core#69: feature modules get `adapters/cli.py` (Typer sub-app) with the `cli`
  interface, mounted by discovery (template side; dk needs nothing).
- [ ] template-core#70: a `cli` module kind for command-only modules.
- [x] web-lead (#34): full-stack kinds, web halves, web-only repos, `module remove` of web halves (v0.6.0, `feat/web-module-kinds`).
- [x] release-lead (#36, AC8): `dk stack add|remove` says the next steps (v0.6.1).
- [x] adopt-lead (#37, template-core#80): `dk python smoke` runs db-stack apps on the checkout's database (v0.6.2, PR #17).
- [x] F3 (template-core#41): devkit-core onto template-core v2.0.2 (PR #20, replaces Renovate's #19); the
  package moves to python/, so consumers install with `#subdirectory=python` from v0.7.0 (template-core
  v2.0.3). The library kind's PyPI release.yml is removed locally until the `tool` kind
  (template-core#68); `make api-check` checks the whole package until v3 narrows it to `devkit_core.cli`.
