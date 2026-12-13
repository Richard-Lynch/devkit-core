<!-- Seeded by template-core: this file is yours. -->
# AGENTS.md

Rules for any agent working in devkit-core.

## Find your way: REPO.md → PURPOSE.md → MODULE.md

Read the docs before the code. Three kinds of doc describe this repo, each with validated YAML
frontmatter (a flat subset: `key: value` or `key: [a, b]`, one per line):

- **`REPO.md`** (root): what the repo is, its stacks and entrypoints, and an index of every
  directory and module (between the `dk:index` markers; generated, never edited by hand).
- **`PURPOSE.md`** (every top-level directory): what the directory is for, who owns it (`template`
  or `project`) and whether it is committed.
- **`MODULE.md`** (every module under `python/src/<package>/modules/`): what the module does, its
  status, the interfaces it serves and `depends_on`, the other modules it may import.

## Rules

- **`make <target>` is the only entrypoint**, on the host and inside the devcontainer alike: on the
  host it runs the target in this checkout's devcontainer (starting or rebuilding it if needed).
  Never install tools on the host. `make check` is the gate: run it before declaring work done.
- **Git:** edit, commit and push from the host; the hooks run in the devcontainer. Work on a branch
  and open a PR (`gh pr create`): `main` only accepts squash-merged PRs with green CI.
- **Lifecycles** (add a stack or module, take a template release, clean up...) are listed in
  `docs/template/lifecycles.md`, each with its make target and the `.claude/skills/template-*`
  skill that drives it: use them rather than the tools underneath.
- **Is it the template's problem?** If a failure involves a file headed `managed by template-core`
  or `Seeded by template-core`, `dk`, the make bridge, a hook, the devcontainer, CI or a Renovate
  preset, or began with a template update, `make template-why FILE=<path>` says whose it is. Don't
  patch an owned file: report it with the `template-friction` skill (`make friction`), and work
  around it only in a project-owned place, with a comment linking the issue.
- Every development operation is a make target (`make` lists them). Add this project's own to
  `project.mk`, with a `## ` description; never edit the template-owned `Makefile` or `stack.mk`.
- **Ownership.** Files headed `managed by template-core` are the template's: never edit them here;
  change the template and take it with `make update`. Files headed `Seeded by template-core` (this
  one, README.md, REPO.md, the config overlays such as `python/ruff.toml`) were written once and
  are yours. Answers change through `make update ARGS="-d <question>=<value>"`.
- Python: suppressions name the rule and give a reason (`# ruff: ignore[rule-name] why`); no `Any`,
  no `cast`. Dependencies: `make python-add ARGS=<pkg>` (respects the cooldown), then commit
  `python/uv.lock`. Patterns for typing and pydantic: `docs/template/python.md`.
- Scripts are Python (stdlib where possible); shell only where clearly better.
- Session output and scratch files go in `logs/` (gitignored); local datasets in `data/`.

## devkit-core

- **This repo is `dk`:** a stdlib-only CLI. `dependencies = []` in python/pyproject.toml is a hard
  rule (dk installs from a git SHA, which is not hash-locked); a project tool dk needs runs in the
  target repo's venv (`uv run --directory python ...`). Dev tools are dev dependencies only.
- One module per command under `python/src/devkit_core/` (the `python` stack's under
  `python/src/devkit_core/python/`); `cli.py` only parses and dispatches. A command reads the repo's
  facts through `facts.load` and paths through `facts.Layout`, never by hand, and reports a problem
  the user can fix as a `DkError` (one line, exit 1).
- Every rule a check enforces gets a passing test and a near-miss test that fails it with the
  message the user sees (file:line and the fix). Tests build throwaway repos in `tmp_path`
  (`python/tests/conftest.py`: `repo`, `put`, `layout`).
- The doc schemas (`python/src/devkit_core/schemas/`) are a public contract: the validator supports
  only `schema.KEYWORDS` (a test checks), and `python/tests/test_schema.py` must agree with
  check-jsonschema. The frontmatter subset is in `frontmatter.py`; keep it a subset YAML parses
  identically.
- Changelog: a PR that changes `python/src/**` or `[project]` adds a fragment,
  `python/changelog.d/<slug>.<type>.md` (`dk release fragment TYPE TEXT`); never edit
  `[project].version` or add a python/CHANGELOG.md section outside a `release/*` branch.
- Releasing: the release PR (`dk release pr`) bumps `[project].version` and writes the
  python/CHANGELOG.md section from the fragments; merge it; the owner tags it. Consumers pin the
  commit SHA with a `# vX.Y.Z` comment.
