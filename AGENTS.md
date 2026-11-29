# AGENTS.md

Rules for any agent working in devkit-core.

- **`make <target>` is the only entrypoint**, on the host and inside the devcontainer alike: on the
  host it runs the target in this checkout's devcontainer (starting it if needed). Never install
  tools on the host. `make check` is the gate: run it before declaring work done.
- **Git:** edit, commit and push from the host; the hooks run in the devcontainer. Work on a branch
  and open a PR (`gh pr create`): `main` only accepts squash-merged PRs with green CI.
- Every development operation is a make target (`make` lists them). Add this project's own to
  `project.mk`, with a `## ` description; never edit the template-owned `Makefile`.
- Files headed `managed by template-python-app` are owned by the template: never edit them here;
  change the template and take it with `make update`. Answers (the Python minor, features) change
  the same way: `make update ARGS="-d python_version=3.15"`; Renovate never bumps Python here.
  `pyproject.toml`: only `[project]` is this repo's.
- Suppressions name the rule and give a reason: `# ruff: ignore[rule-name] why`. No `Any`, no `cast`.
- Dependencies: `make add ARGS=<pkg>` (respects the cooldown), then commit `uv.lock`.
- Scripts are Python (stdlib where possible); shell only where clearly better.

## devkit-core

- **This repo is `dk`:** a stdlib-only CLI. `dependencies = []` in pyproject.toml is a hard rule
  (dk installs from a git SHA, which is not hash-locked); a project tool dk needs runs in the
  target repo's venv (`uv run --directory python ...`). Dev tools are dev dependencies only.
- One module per command under `src/devkit_core/` (the `python` stack's under
  `src/devkit_core/python/`); `cli.py` only parses and dispatches. A command reads the repo's facts
  through `facts.load` and paths through `facts.Layout`, never by hand, and reports a problem the
  user can fix as a `DkError` (one line, exit 1).
- Every rule a check enforces gets a passing test and a near-miss test that fails it with the
  message the user sees (file:line and the fix). Tests build throwaway repos in `tmp_path`
  (`tests/conftest.py`: `repo`, `put`, `layout`).
- The doc schemas (`src/devkit_core/schemas/`) are a public contract: the validator supports only
  `schema.KEYWORDS` (a test checks), and `tests/test_schema.py` must agree with check-jsonschema.
  The frontmatter subset is in `frontmatter.py`; keep it a subset YAML parses identically.
- Releasing: bump `[project].version`, add the CHANGELOG section, merge; the owner tags it.
  Consumers pin the commit SHA with a `# vX.Y.Z` comment.
