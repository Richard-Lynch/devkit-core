# devkit-core progress (template-core v2 lift)

The dk workstream of template-core v2 (Richard-Lynch/template-core#12). A restart resumes from here.
Releases batch merged PRs: bump `[project].version`, rename CHANGELOG's Unreleased section, the
owner merges and tags, then template-core's `DEVKIT_CORE_REF` pin is bumped in a template-core PR.

## v0.3.0 (release PR: `feat/dk-stack`)

- [x] #5 `dk python smoke`: bounded retry/backoff for the MCP probe (branch `fix/smoke-mcp-retry`).
- [x] template-core#25 `dk stack add|remove` (branch `feat/dk-stack`); then a template-core PR
  deletes `tools/stack.py`, points `add-stack`/`remove-stack` at `dk stack`, bumps the pin:
  template-core branch `feat/dk-stack` (worktree `~/code/template-core-dk-stack`), D88; waits
  for the v0.3.0 tag to pin its SHA.
- [ ] Requests from the other workstreams (below).

## Requests from other workstreams

None yet.
