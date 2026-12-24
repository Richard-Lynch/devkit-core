# devkit-core

Versioned behaviour for template-core repos: the `dk` CLI.

Repos generated from [template-core](https://github.com/Richard-Lynch/template-core) copy only their
host bootstrap (`tools/dev.py`, the make bridge). Everything else they _do_ (list targets, check
GitHub settings, validate their self-describing docs, keep module dependencies honest, scaffold
modules, add and remove stacks, smoke-test images, classify and tag releases) is `dk`, pinned by commit SHA, so every repo runs
the same tested behaviour and takes fixes through one Renovate bump.

- **Stdlib only, zero runtime dependencies.** A git install is not hash-locked, so dk installs
  nothing else. Where it needs a project tool (copier, ruff, griffe) it runs it in the project's
  own venv (`uv run --directory python ...`).
- **Reads the repo, not flags.** Every command reads `project_name`, `package_name`, `kind` and
  `stacks` (absent: `[python]`) from `.copier-answers.yml` at `--root` (default: the top of the git
  checkout holding the current directory). A core-only repo has no `package_name`: `docs`, `help`
  and `repo` work there, and the commands that need a package say so when run.
- **Shipped through git tags only** (no PyPI). Python >= 3.13.

## Install

Pin a commit SHA with the version as a comment: a SHA is fully cached, while a tag re-resolves the
remote on every run. The package lives in `python/` (template-core v2's layout), so the URL names
that subdirectory; releases up to v0.6.x had it at the root, without the fragment.

```bash
# in a dev image (template-core's Dockerfile does this, Renovate-annotated)
uv tool install "git+https://github.com/Richard-Lynch/devkit-core@<sha>#subdirectory=python"  # vX.Y.Z

# on the host, for what must not run in the container (an admin gh token for `repo apply`)
uvx --from "git+https://github.com/Richard-Lynch/devkit-core@<sha>#subdirectory=python" --python 3.14 dk repo apply
```

## Commands

Every command takes `--root DIR` and `--layout stack|flat` (Python under `python/`, the default,
or at the repo root as before template-core v2). Errors are one line on stderr, exit 1.

| Command                                        | What it does                                                                                                                                                                                            |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `dk help MAKEFILE...`                          | list the make targets documented with `## ` (`make help`), under a usage line naming the variables their recipes read                                                                                                                                               |
| `dk repo check` / `apply`                      | compare / apply `.github/rulesets/*.json` (one ruleset per file; GitHub layers them) and `.github/repo-settings.json` (settings, environments, pages, `labels`: created or updated, never deleted); only declared fields count as drift, but a live ruleset no file declares is deleted. Needs an admin `gh`, so it runs on the host |
| `dk repo check --rulesets-only` / `--contexts` | only the read-only parts, which CI's `GITHUB_TOKEN` can run: `--rulesets-only` compares each ruleset's `enforcement`, `conditions` and `rules` (not `bypass_actors`, which GitHub shows admins only) and on a difference names the ruleset and field and says "run `make repo-apply` on the host"; `--contexts` fails, naming each required check that never reported on the default branch's newest commit (a job or matrix renamed without its ruleset). Give both flags for both (the weekly drift job) |
| `dk repo checks [--json]`                      | offline: every status check an active branch ruleset requires, with its ruleset, the workflow that produces it (the caller job before the context's first ` / `) and the make target the context names (`make check-core`, `make test-on PYTHON=3.13`); `--json` for tools (the repo-gate skill) |
| `dk docs check`                                | REPO.md, every PURPOSE.md and MODULE.md valid; `committed: false` dirs gitignored but for their PURPOSE.md; REPO.md `stacks` = the answers'; the index and the required-checks table fresh           |
| `dk docs index`                                | rewrite REPO.md's generated index and required-checks table, adding the table (under `## Required checks`, after the index) to a REPO.md without its markers (`make docs-index`)                      |
| `dk docs schema repo\|purpose\|module`         | print a schema, e.g. for check-jsonschema in CI                                                                                                                                                         |
| `dk deps show`                                 | each module's declared and actual dependencies (`make deps`)                                                                                                                                            |
| `dk deps check [--module M]`                   | fail on a stale `depends_on` or a forbidden import, with file:line and the fix                                                                                                                          |
| `dk deps sync [--module M]`                    | write `depends_on` from the imports: its only writer (`make deps-sync`)                                                                                                                                 |
| `dk module new NAME [--kind K] [--stack S] [--description D] [--db] [--worker]` | render the kind's copier template `<stack>/scaffold/<kind>/` (default `feature`), passing the module's flags and the repo's `package_name`, `interfaces`, `stacks` and `kind` (each kind validates what it needs); register it in registry.py when it renders a `module.py`; record `scaffold: <stack>/<kind>@<template version>` in its MODULE.md; format (`make module`); a kind in several stacks renders every stack's half (python first, `--stack` for one; a web half goes to `<stack>/src/modules/<name>/`, formatted by its prettier) |
| `dk module kinds`                              | list the kinds, each with the `# summary:` line of its copier.yml |
| `dk module remove NAME [--keep-code]`          | delete the module's code and tests (`--keep-code`: keep them), drop its import and `build_NAME(),` from registry.py, rewrite REPO.md's index. Idempotent (finishes what copier started); refuses `common` and a module still imported |
| `dk stack add\|remove NAME`                   | switch a stack on (with its seeds: `-d reseed=[NAME]`) or off (deleting its directory and the seeds it put elsewhere, found by rendering the template with and without it) by `copier update` at the repo's current template version; refuses a dirty tree; then sets REPO.md's `stacks` and rewrites its index (`make add-stack`/`remove-stack`) |
| `dk python smoke`                              | build the prod image, wait for healthy, probe `/mcp`, remove it (apps); with the [made-up settings](#settings-for-dk-python-smoke) of `python/smoke.toml`. An app that never gets healthy: whether it exited (its status) or still runs, and the end of its log |
| `dk python api-check [MODULE...]`              | griffe: fail on a public-API break since the newest `v*` tag, in the whole package or only the named modules (default: `[tool.devkit] api` in pyproject.toml); passes a declared break: `[project].version` a major above the tag (every break), or each broken object's dotted path (`pkg.mod.func`) named in a `breaking`/`removed` fragment |
| `dk python release status\|notes`              | release facts for CI: version + released?, the CHANGELOG section (`python/CHANGELOG.md` if present, else the root's)                                                                                                                                        |
| `dk release classify [--rules F] [--base REF]` | the diff since the last tag: `pin-bump-only` (exit 0, auto-tag), `shipped-surface` (1, manual release), `template-update-only` / `none` (2, refuse)                                                     |
| `dk release tag VERSION [--dry-run]`          | on the host (`make release`): refuse unless on a clean `main` at `origin/main`, every CI run on HEAD succeeded (`gh run list`), VERSION is `vX.Y.Z` above the newest `v*` tag, a `shipped` path changed since it, `[project].version` (if any) matches, and a deleted `shipped` path comes with a major bump; then push the annotated tag (a repo whose workflows pin themselves by commit first gets a PR repinning them, and tags on the run after it merges); releasing template-core then comments "fixed in VERSION" on each `friction` issue closed since the previous tag |
| `dk release fragment TYPE TEXT [--slug S]`    | write the changelog fragment `<stack>/changelog.d/<slug>.<type>.md` (TYPE `breaking\|added\|changed\|deprecated\|removed\|fixed\|security\|notes`; slug: the branch's last part) |
| `dk release prepare [--notes F] [--dry-run]`  | collect the fragments into the next release: bump the newest `v*` tag by the strongest type, write the CHANGELOG section with each fragment's PR, the notes into the notes file, set `[project].version`, delete the fragments (file work only; [Changelog fragments](#changelog-fragments)) |
| `dk release pr [--lock CMD] [--notes F] [--dry-run]` | on the host (`make release-pr`): rebuild `release/next` from `origin/main` (never a rebase), prepare, run the lock refresh, commit, force-push, open or update the one release PR, switch back. `--dry-run` reads origin/main and writes nothing |
| `dk release check-fragments [--base REF] [--no-changelog]` | the PR gate: outside `release/*`, fail on a `[project].version` or CHANGELOG version-heading change, and on a shipped change without a fragment unless the PR is labelled `no-changelog` |
| `dk template-why FILE...`                     | per file: its owner (`owned`/`seeded` from its header marker; `example` for the hello module; `owned` for a headerless file the template renders at the answers' `_commit`, rendered by copier into a temp dir; else `project`), its layer (its top directory when a stack, else `core`), the template version, and whether an owned file is edited locally (an update will conflict). Offline; without copier it answers from the markers and says the render was skipped |
| `dk friction DRAFT.md [--dry-run] [--no-search]` | on the host: file a friction draft (`# title`, `## What happened`, `## Expected`, `## Workaround`, `## Paths`) in template-core with the label `friction`, adding the repo, `_commit`, stacks, kind, dk version and each path's `template-why` block; comment on the first open friction issue whose title has the draft's words instead of creating one. `--dry-run` prints the action and body; `--no-search` skips the duplicate search |

### Settings for `dk python smoke`

The app starts with no setting but the db stack's `DATABASE_URL`. One that refuses to start without
another gets it from the project's own `python/smoke.toml`, which is committed:

```toml
# Made up for `make smoke`: anyone who can read this repo reads these. Never a real credential.
[made-up-settings]
MY_APP_TOKENS = '{"made-up-token": "smoke"}'
```

Every value is a string. No other table is allowed, a value with a 1Password reference (`op://`) is
refused, and nothing is taken from the environment. The names are printed, the values aren't, but
the app's log is shown when it fails: at most 50 lines, with a password in a URL masked.

### Module rules (`dk deps`)

`depends_on` in MODULE.md is derived, never edited. `check` fails when it is stale ("run `make
deps-sync`") and on imports sync cannot fix: reaching into another module other than through its
`ports`, `common` importing a module (`common` itself is implicit and never listed), a cycle, a
layer importing upwards (`domain` < `ports` < `application` < `adapters`; `application` is
optional), a framework in `domain` or `application`, an outbound adapter (or fake) that subclasses its port
but that no test runs through the port's contract suite.

### Release classification

Rules live in `.github/release-rules.json` (this repo's is an example):

```json
{
  "template_owned": ["globs the template writes, + .copier-answers.yml"],
  "shipped": ["globs consumers receive"],
  "pin_files": ["globs that hold pins"],
  "pin_line": "a regex every changed line of a pin file must match"
}
```

Template-owned paths are claimed first, then pin-only changes, then shipped globs. Any error
refuses (exit 2), so a broken rules file never tags. A repo releases only when what its consumers
receive changes, so template updates never cascade into release cycles.

### Changelog fragments

A PR adds a fragment instead of editing CHANGELOG.md, so PRs merge in any order without
conflicts, and one release PR collects them (template-core#117). Fragments live in
`<stack>/changelog.d/` (`python/`; the root with `--layout flat`), and that directory existing
(with a README.md, which is kept) switches the flow on; a repo without it is not checked.

- `<slug>.<type>.md`: the body is the bullet's text. `breaking` (listed first, under Breaking) or
  `removed` bumps the major (a minor while 0.x), `added` or `deprecated` the minor, `changed`,
  `fixed` or `security` the patch. Each bullet gets the PR that added its file: `(#N)` at the end
  of that commit's subject, as a squash merge writes it.
- `<slug>.notes.md`: plain-language notes, written under `## X.Y.Z (DATE)` above the newest
  section of the notes file: `--notes FILE`, else `<stack>/docs/release-notes.md` when it exists
  (notes with neither fail).

A fragment, or a file `prepare` writes, that is a symlink (or under one) is refused: a PR must not
point the release at a file on the host. `pr` edits only this repo's open `release/next` PR (never
a fork's branch of the same name), and only once GitHub shows it at the commit just pushed.

The CHANGELOG is the stack's (`python/CHANGELOG.md`), else the root's; the section is
`## [X.Y.Z] - DATE`. `prepare` refuses while `[project].version` is ahead of the newest tag: a
prepared release must be tagged first. With no tag yet, the release is `[project].version` as is.

`check-fragments` compares the working tree (untracked files included) with the base: in Actions,
the pull request's base SHA from `GITHUB_EVENT_PATH` (fetched at depth 1 when the checkout lacks
it), else the merge-base with `origin/main` (`--base` overrides). A `release/*` branch passes, and
so does an event that is not a pull request. Shipped is `.github/release-rules.json`'s `shipped`
less its `template_owned` when the file exists, else the stack's `src/**` and `pyproject.toml`; a
`pyproject.toml` counts only when its `[project]` table, less `version`, changed (a dev-dependency
bump needs no fragment). Notes alone are not a fragment. The `no-changelog` label skips the
fragment rule only, and its workflow must rerun on `labeled`/`unlabeled` to see it.

The four fragment commands need only the checkout, so they also run in a repo with no
`.copier-answers.yml` (template-core itself, with `--layout flat`).

A job that runs dk inside a devcontainer has no `GITHUB_EVENT_PATH` (the event file stays on the
runner). From a detached checkout with no event, `check-fragments` asks GitHub through `gh` (the
job's `GH_TOKEN`, every page) for the open pull request whose head is HEAD, else, when HEAD is a
merge commit (Actions' checkout of a pull request), its second parent; two from one head are told
apart by the merge's first parent, else refused. Found none: in CI (`CI`, which the job forwards) a
merge commit on no branch fails closed, and a commit on a branch (a push, a merge commit's too) is
not a pull request; in CI a shallow clone is refused (`fetch-depth: 0`), since it hides a merge
commit's parents; outside CI, or with
an origin not on GitHub, the local rules apply. A head in another repository (a fork) gets no
`release/*` exemption, from the event or from the API.

## Frontmatter docs

`REPO.md` (root), `PURPOSE.md` (every top-level non-dot directory) and `MODULE.md` (every module)
start with a `---` block in a **flat YAML subset**, which dk parses with the stdlib and GitHub
renders as a table:

```markdown
---
name: hello
summary: "Says hello: politely" # quote values YAML would misread
owner: template
status: example
depends_on: [] # written by `make deps-sync` only
interfaces: [rest, mcp]
---

# hello
```

One `key: value` per line; a value is a scalar or a one-line flow list. Comments and blank lines are
fine. Nesting, block lists, multi-line strings, anchors and duplicate keys are rejected with
`file:line`. Scalars resolve as YAML 1.2's core schema does, so dk and a full YAML parser always
agree (`true` is a bool, `1.0` a number, `yes` a string); a plain value YAML would read differently
(`a: b`, `#x`, `[x`) must be quoted, and dk says so.

The JSON Schemas (2020-12) ship in the package (`dk docs schema KIND`); dk validates with a small
stdlib validator, and its tests cross-check every case against check-jsonschema:

| Doc        | Fields (all required)                                                                                                                                                              |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| REPO.md    | `name`, `summary`, `owner`, `stacks` (= the answers'), `entrypoints`                                                                                                               |
| PURPOSE.md | `name` (= the directory), `purpose`, `owner` (template\|project), `committed` (bool), `contents`                                                                                   |
| MODULE.md  | `name` (= the directory, `^[a-z][a-z0-9_]*$`), `summary`, `owner` (template\|project), `status` (example\|active\|deprecated), `depends_on`, `interfaces` (rest\|mcp\|cli\|worker) |

REPO.md holds the generated index between `<!-- dk:index:start -->` and `<!-- dk:index:end -->`:
every directory with its PURPOSE.md `purpose`, every module with its summary and `depends_on`.
Between `<!-- dk:checks -->` and `<!-- /dk:checks -->` it holds the required-checks table (`dk repo
checks` as Markdown), ending "Any other job is optional; a skipped optional job is not missing
evidence."

## Design notes

- **Rendered with `features=[]`.** template-core's default features (cli, http, data) bring
  typer, httpx2 and polars; dk must have zero runtime dependencies, so the CLI is stdlib
  `argparse`.
- **Release rules default to `.github/release-rules.json`** (`--rules` overrides it); this repo
  ships its own, with `python/src/**` and `python/pyproject.toml` as the shipped surface.
- **Names:** MODULE.md `name` and `depends_on` use `^[a-z][a-z0-9_]*$` (importable, never coerced
  by YAML). REPO.md and PURPOSE.md `name` also allow `-`, since project and directory names do
  (`devkit-core`). PURPOSE.md `name` must equal its directory, like MODULE.md's.
- **API check:** `make api-check` is the python stack's (template-owned) `dk python api-check`, so
  dk's API is named in `python/pyproject.toml` (`[tool.devkit] api = ["devkit_core.cli"]`, below;
  template-core#119).
- **Declaring an API break:** a major bump declares every break. Short of one, each break griffe
  reports must be named in an unreleased `breaking` or `removed` fragment (or, on a 0.x release
  PR, in the prepared section's Breaking or Removed group) by its dotted path: the module griffe's
  file names, then the object (`agent_sessions.config.NewDefaults.__init__` for
  `python/src/agent_sessions/config.py:0: NewDefaults.__init__(backend):`). The path must appear
  whole in the text; a parent (`pkg.mod`) does not cover its members, so one declared break never
  lets another through. A failure lists the breaks nothing names. Known gaps: fragments are read
  from the working tree, so a local untracked one counts there and not in CI; and on 0.x, between
  merging a release PR and pushing its tag, main passes on that release's CHANGELOG section.
- **The public contract is the CLI and the schemas, not the Python modules.** Consumers run `dk`
  and read `dk docs schema`; nothing imports `devkit_core`. So the API griffe checks is
  `devkit_core.cli` alone, whose `__all__ = ["main"]` makes the console script's entry point its
  only public object; every other module is internal and changes freely in a minor release. The
  CLI's own contract (commands, flags, messages, exit codes) and the schemas are held by the
  tests. (griffe treats every module without a leading `_` as public whatever `__all__` says, so
  this scopes the check rather than renaming every module.)

## Develop

Generated from template-core (v2.0.2, library, the python stack); `.copier-answers.yml` records it. Host needs:
docker, python3 and node (for the devcontainer CLI). Everything else runs in this checkout's
devcontainer, the same one CI uses.

```bash
make up         # build/start the devcontainer (postCreate: `make setup` = deps + git hooks)
make            # list targets; on the host every target runs in this checkout's container
make check      # the gate: the core's hooks and gitleaks, then python-check (prek, ast-grep, deptry,
                # pyrefly, pytest + coverage, api-check)
make fix        # format + autofix
make test-on PYTHON=3.13 # tests on another interpreter of the support window
```

`main` is protected: changes land by squash-merged PR once CI is green. Repository settings are
code in `.github/`: `make repo-check`, `make repo-apply`.

## Release

Each PR that changes `python/src/**` or `python/pyproject.toml`'s `[project]` adds a fragment to
`python/changelog.d/` ([Changelog fragments](#changelog-fragments)). To release, `make release-pr`
(template-core's host target, `dk release pr` underneath) opens the PR that bumps
`[project].version` and writes the `python/CHANGELOG.md` section from them; merge it, then tag the
merge commit with
`make release VERSION=vX.Y.Z` (dry run first: `ARGS=--dry-run`; the `release` skill drives it). The
`version-tags` ruleset makes tags immutable. Consumers pin the tag's commit SHA.
