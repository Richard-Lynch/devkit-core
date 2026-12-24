# Changelog

Releasing is merging a PR that bumps `[project].version` and adds its section here, then tagging the
merge commit `v<version>` (git tags only; no PyPI).
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions: [SemVer](https://semver.org).

## [0.10.0] - 2026-12-24

### Added

- `dk python smoke` gives the app the made-up settings in the project's own `python/smoke.toml` (`[made-up-settings]`), so an app that refuses to start without a setting can pass; a 1Password reference is refused (https://github.com/Richard-Lynch/template-core/issues/268). (#41)

### Changed

- `dk friction` files in the template-core the repo's `_src_path` names (`gh:<owner>/template-core`), and `dk release tag` closes the friction loop for template-core under any owner, so both keep working when the fleet moves to an organisation; a repo whose `_src_path` is not template-core on GitHub is refused with a one-line error. (#36)

### Fixed

- `dk python smoke` shows the end of the log of an app that never gets healthy, its stderr too, which was dropped, and says whether it exited, and with which status, or is still running (https://github.com/Richard-Lynch/template-core/issues/268). (#41)

## [0.9.1] - 2026-12-13

### Fixed

- `dk release fragment|prepare|pr|check-fragments` run in a repo with no `.copier-answers.yml`
  (template-core itself, `--layout flat`): they need only the checkout, so they no longer refuse it.
  A wrong answers file still fails as before. (#32)

## [0.9.0] - 2026-12-13

### Added

- `dk python api-check` reads the modules that are the project's API from `[tool.devkit] api` in
  its pyproject.toml (a non-empty list; arguments still win), so an application can scope the check
  without editing the template-owned `make api-check`. A deliberate break now has a way through:
  griffe still lists the breaks, and the check passes when `[project].version` has a major above the
  tag's, or when each break's dotted path (`pkg.mod.func`) is named in an unreleased `breaking` or
  `removed` fragment (on a 0.x release PR, in the prepared CHANGELOG section's Breaking or Removed
  group). A failure lists the breaks nothing names. Found by agent-sessions (template-core#119). (#26)

## [0.8.1] - 2026-12-13

### Fixed

- `dk release check-fragments` in a devcontainer CI job (template-core#117): with no
  `GITHUB_EVENT_PATH` and a detached checkout, it asks GitHub through `gh` for the open pull request
  at HEAD, else at the second parent of Actions' merge commit, so `release/next` passes and the
  `no-changelog` label counts. It fails closed when CI's merge commit has no open pull request
  or the clone is shallow, refuses two it cannot tell apart, and gives a fork's `release/*` branch
  no exemption. (#29)

## [0.8.0]

### Added

- Changelog fragments (template-core#117, #24): a PR adds `<stack>/changelog.d/<slug>.<type>.md`
  instead of editing CHANGELOG.md, and one release PR collects them. `dk release fragment TYPE
  TEXT` writes one; `dk release prepare [--notes F] [--dry-run]` bumps `[project].version` from the
  newest `v*` tag by the strongest type (breaking or removed: major, a minor while 0.x; added or
  deprecated: minor; else patch), writes the Keep a Changelog section with each fragment's PR
  number, puts `<slug>.notes.md` into the release notes file and deletes the fragments; `dk release
  pr [--lock CMD] [--notes F] [--dry-run]` (host) rebuilds `release/next` from origin/main,
  prepares it, refreshes the lock, and opens or updates the release PR; `dk release
  check-fragments [--base REF] [--no-changelog]` is the PR gate: no version or CHANGELOG heading
  edits outside `release/*`, and a fragment for every shipped change unless the PR is labelled
  `no-changelog`.

- `dk repo checks [--json]`: every status check an active branch ruleset in `.github/rulesets/`
  requires, with the ruleset, the workflow that produces it and the make target to run it locally
  (`make test-on PYTHON=3.13`). Offline; `--json` is for tools such as the repo-gate skill
  (template-core#116).
- A "Required checks" table in REPO.md between `<!-- dk:checks -->` and `<!-- /dk:checks -->`,
  written by `dk docs index` (`make docs-index`). `dk docs check` (`make lint`) fails while it is
  stale or missing; `dk docs index` adds it, under `## Required checks` after the index, to a
  REPO.md that has no markers yet.
- `dk repo check --rulesets-only`: compares only each ruleset's `enforcement`, `conditions` and
  `rules`, which a read-only `GITHUB_TOKEN` can read, so CI can run it. A difference names the
  ruleset and field and says "run `make repo-apply` on the host".
- `dk repo check --contexts`: fails, naming each required check that never reported on the default
  branch's newest commit (a job or matrix renamed in its workflow but not in the ruleset, which
  leaves every PR waiting). Only check runs from the ruleset's `integration_id` count.
- If GitHub refuses one of their reads with a 403 or 404, either flag fails, naming the endpoint
  and the status, and says a private repo may need a GitHub App token (template-core#115). Proven
  only on public repos: there a `GITHUB_TOKEN` with `permissions: {}` reads the rulesets (without
  `bypass_actors`) and the check runs.

### Changed

- A repo whose REPO.md has no `dk:checks` markers fails `make lint` until `make docs-index` adds
  them.

## [0.7.1]

### Fixed

- `dk python api-check` failed with ModuleNotFoundError in every repo whose release tag has its
  package under `python/src`: griffe resolves `--search` against a checkout of the tag's root, and
  dk passed `src` (relative to the stack). griffe now runs from the repo root (`uv run --project
  python`) and searches `python/src`, the same path in both trees. Found by agent-sessions.

## [0.7.0]

### Changed

- devkit-core is on template-core v2.0.2: the package lives in `python/`. Install it with
  `git+https://github.com/Richard-Lynch/devkit-core@<sha>#subdirectory=python` (template-core
  v2.0.3 does); an install from the repo root fails from this release on. Earlier releases are
  unchanged.

## [0.6.2]

### Fixed

- `dk python smoke` gives an app with the db stack its database: the prod container runs on this
  checkout's compose network (`<CHECKOUT_ID>_default`, the `db` service's) with the devcontainer's
  `DATABASE_URL`, so an app that opens its pool at startup gets healthy (template-core#80). Without
  CHECKOUT_ID or DATABASE_URL (not run through `make smoke`) it refuses before building. No change
  without the db stack.

## [0.6.1]

### Changed

- `dk stack add|remove` ends with the steps left, which template-core#36's live run missed. After
  add: "Next: `make check` (the host rebuilds the devcontainer), commit with any lockfile it
  writes, and after merging, `make repo-apply`". After remove: "Next: `make check`, commit, open
  the PR, then `make repo-apply` from its branch so its ruleset goes" (else the PR stays blocked
  on the removed stack's required checks).

## [0.6.0]

### Added

- Full-stack module kinds (template-core#34, web): a kind in more than one stack (`python/` and
  `web/scaffold/feature/`) renders every stack's half without `--stack`, python first; `--stack S`
  limits it to one. A non-python half renders into `<stack>/` with the same `--data` (no
  `package_name` when the repo has none), gets no registry lines, no Ruff and no MODULE.md, and is
  formatted with `pnpm --dir <stack> exec prettier --write src/modules/<name>` when the stack has
  prettier installed. Its destination is `<stack>/src/modules/<name>/`, which must not exist.
- A repo without the python stack (web only) can `dk module new` its other stacks' kinds.
- `dk module remove NAME` also deletes every other stack's `<stack>/src/modules/<name>/` (not with
  `--keep-code`); still idempotent, and a repo without python removes only those.

### Changed

- Every kind of a module renders into a scratch directory first and is copied in only when all
  of them succeeded: a refusal from any half's validators, or a rendered file that already
  exists (`module 'x' would overwrite <path>`), writes nothing anywhere.
- A kind outside python is no longer refused (`dk renders python module kinds only`), and a kind
  in two stacks no longer asks for STACK=.

## [0.5.1]

### Security

- `dk friction` wrote origin's URL verbatim into the issue body, filed on the public
  template-core: a remote with embedded credentials (`https://user:token@github.com/...`) would
  have leaked the token. It now writes only `owner/repo`, parsed strictly: a scheme URL must have
  the host github.com (its userinfo is never read), the scp form must be exactly
  `git@github.com:owner/repo`, and the slug must be `[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+`; anything
  else is `unknown`.
- `dk template-why`'s "render skipped" reason, which the friction body includes, no longer quotes
  copier's error (it can name the template URL, credentials and all): it says
  `copier failed (exit N)`.

## [0.5.0]

### Added

- `dk release tag` self-pins (for workflows-*): a repo whose `.github/**/*.y*ml` pin
  `<owner>/<repo>/<path>@<sha> # vX.Y.Z` (origin's owner/repo) releases in two passes. The first
  pushes `release/VERSION` with every self-pin repinned to HEAD (`# VERSION`) and opens its PR; the
  second, once it is squash-merged (every pin names HEAD's parent and VERSION), tags. With no
  self-pins it is one pass, as before; no flag either way.
- `dk release tag`: a `shipped` path deleted or renamed since the last tag needs a major bump (a
  minor one before 1.0); else it refuses, naming the paths and the version to use.
- `dk template-why FILE...` (template-core#40): for each file, its owner, layer, template version
  and, for an owned file, whether it is edited locally. Owner: `example` for the hello module's code
  and tests; `owned`/`seeded` from the header marker in the first five lines (`managed by
  template-core` / `Seeded by template-core`, any case, the earlier wins); `owned` for a headerless
  file that `copier copy` of the template at the answers' `_commit`, with the repo's answers,
  renders into a temp dir; else `project`. Offline: without copier (or with a failed render) it
  answers from the markers and says the render was skipped.
- `dk friction DRAFT.md [--dry-run] [--no-search]` (host): files a friction draft in
  `Richard-Lynch/template-core` under the label `friction`, with the facts (git remote, `_commit`,
  stacks, kind, dk version) and each listed path's template-why block. It comments on the first
  open friction issue the title's words find (`gh issue list --search`), else creates one, and
  prints the URL. `--dry-run` prints the action and body and writes nothing; `--no-search` skips
  the duplicate search.
- `dk release tag`: releasing template-core (`gh repo view` names it) comments "fixed in VERSION:
  take it with `make update`" on every `friction` issue closed since the previous tag.
- `dk repo check|apply`: `.github/repo-settings.json` `labels` (`name`, `color`, `description`):
  a missing or different label is a difference; apply creates or updates it and never deletes an
  undeclared label.
### Changed

- `dk stack remove NAME` also deletes the files the stack seeded outside its directory (db's seeds
  in python's `common`, say), which copier leaves because seeds are excluded on update. dk renders
  the template at the repo's `_commit` twice (`copier copy --data-file`, with and without the
  stack) and deletes what only the first render has, if it is byte-identical to that render (an
  edited file is left with `<path>: edited, left; delete it by hand`), then the directories that
  leaves empty. No per-stack table: the template's own `_exclude` says what is the stack's.

## [0.4.0]

### Added

- `dk release tag VERSION [--dry-run]` (lifecycle L5, shared by every tool repo and template-core):
  on the host, it pushes the annotated tag `VERSION` on HEAD only when HEAD is a clean `main` at
  `origin/main` (after a fetch), at least one CI run exists for HEAD and every one completed
  successfully (`gh run list --commit`), VERSION is `vX.Y.Z` and newer (semver) than the newest
  `v*` tag, a path matching `shipped` in `.github/release-rules.json` (and not template-owned)
  changed since that tag (the first release needs none), and `[project].version` (`python/`'s
  pyproject.toml, else the root's, when there is one) equals VERSION without the `v`. Each refusal
  is one line, exit 1. `--dry-run` checks everything and writes nothing.
- `make release VERSION=vX.Y.Z [ARGS=--dry-run]` and the `release` skill for devkit-core's own
  releases.
- Module kinds (template-core#42): `dk module new NAME --kind K` renders the copier template at
  `<stack>/scaffold/<K>/` (default `feature`); `--stack S` picks the stack when more than one has
  the kind; `--worker` joins `--db` as a flag. Every kind gets the same `--data`: `name`,
  `description`, its flags, and the repo's `package_name`, `interfaces`, `stacks` and `kind`, so
  each kind's own validators say what it needs and dk keeps no table of kinds. A module is
  registered in registry.py only when its kind renders a `module.py` (an integration serves no
  interface). `dk module kinds` lists the kinds with each copier.yml's `# summary:` line.
- MODULE.md `scaffold: <stack>/<kind>@<template version>` (optional in the schema): written by
  `dk module new`, the provenance a later `dk module diff` needs.
- `dk deps check` (so `make lint` and the `module-deps` hook): every outbound adapter runs its
  port's contract suite (template-core#43). A class in a module's `adapters/*.py` or
  `tests/modules/M/fakes.py` that subclasses a `Protocol` of `ports/outbound.py` needs a test
  class subclassing a `ContractSuite` (`tests.outbound`) of `tests/modules/M/contract.py` with
  `implementation = <it>`; else file:line and the fix. Structural implementations are not checked.

### Changed

- REPO.md's `stacks` accept kebab-case names (`web-next`): a stack is a directory and a make
  prefix, not an import name. MODULE.md names stay snake_case.
- **Breaking:** the module template moved from `<stack>/scaffold/module/` to
  `<stack>/scaffold/feature/`; template-core renames it in the same release that pins this one.
  Only python kinds render so far; a kind in another stack is listed and refused.

## [0.3.1]

### Changed

- `dk repo check|apply`: `.github/rulesets/` now declares every ruleset of the repository. A live
  ruleset no file declares is a difference (`ruleset 'ci-python': not declared in
  .github/rulesets/`), and `apply` deletes it: a stack removed with `make remove-stack` no longer
  leaves its `ci-<stack>` ruleset requiring a check that never runs. Organisation rulesets are left
  alone, and so is everything in a repo without a `.github/rulesets/` directory.

### Internal

- CI calls workflows-python at `v2`'s commit, pinned by SHA (was the floating `v2`; v3 needs
  template-core v2's `tools/dev.py env`, and no exact tag holds today's v2), a one-off pin by hand
  until this repo moves onto template-core v2.

## [0.3.0]

### Added

- `dk stack add|remove NAME` (template-core#25, for `make add-stack`/`remove-stack`; replaces
  template-core's `tools/stack.py`): `copier update` with the `stacks` answer changed, at the
  repo's current template version (`--vcs-ref=:current:`), so the diff is the stack alone. `add`
  passes `-d reseed=[NAME]` so the stack's seeds arrive; `remove` also deletes what copier never
  rendered in the stack's directory (its lock). Both refuse a dirty tree (untracked files
  included), a NAME that is not a plain directory name, and `core`; which stacks exist is the
  template's (copier refuses the rest). Then dk sets REPO.md's `stacks` and rewrites its index,
  which copier cannot (REPO.md is the project's), so `make check` passes as left.

### Fixed

- `dk python smoke` retries the MCP probe with backoff (1, 2, 4, 8s; five tries) while a fresh
  container is healthy but not yet answering: on a loaded host `docker exec` printed nothing
  (exit 0), which failed the smoke with a JSON error (#5). A reply is final: one without
  `serverInfo` still fails at once.

## [0.2.0]

### Added

- `dk module remove NAME [--keep-code]` (for template-core's `make module-remove`, lifecycle L9a): deletes the module's
  code and tests (unless `--keep-code`), removes its import (however Ruff wrapped it) and its
  `build_NAME(),` call from registry.py, then rewrites REPO.md's index so `make lint` is not left
  stale. Idempotent: whatever is already gone is skipped, so it finishes a removal copier started
  (the template turning its example off deletes `hello/` but not the registry). It refuses
  `common`, a module another module still imports, and a registry line it did not write, changing
  nothing; both layouts.
- `dk deps`: an optional fourth layer, `application`, between `ports` and `adapters` (ranks: domain
  0, ports 1, application 2, adapters 3); like `domain` it must stay framework-free. Modules
  without an `application/` are checked as before.
- `dk python api-check [MODULE...]`: check only the named modules of the package (default: all of
  it); anything else (a function, a path outside the package) is refused, since griffe would pass
  it unchecked.

### Changed

- dk's own `make api-check` checks only `devkit_core.cli`, where `__all__ = ["main"]`: dk's public
  contract is its CLI and schemas, so its other modules are internal and free to change.

## [0.1.1]

### Fixed

- `dk module new` passes the app's `interfaces` answer to the scaffold (`--data
  interfaces=[...]`), so a rest-only app no longer gets an MCP adapter.
- `dk python release notes` reads the stack's `python/CHANGELOG.md` when it exists, falling back
  to the root `CHANGELOG.md`; `notes` and `status` read the version from the stack's
  `pyproject.toml` (`python/` in the stack layout).
- A core-only repo (no `package_name`, no python stack) is no longer refused: `dk docs`, `dk help`
  and `dk repo` work without a package, and the commands that need one (`deps`, `module`,
  `python api-check`) say so when invoked.
- `dk help` derives its usage line from the Makefiles: the variables the documented targets'
  recipes read (`$(NAME)`, `$(value NAME)`), not a fixed list.

## [0.1.0]

### Added

- `dk`, a stdlib-only CLI with no runtime dependencies, reading repo facts from
  `.copier-answers.yml` (`--root`, `--layout stack|flat`).
- `dk help`: documented make targets (from template-core's `tools/make_help.py`).
- `dk repo check|apply`: GitHub settings as code (from `tools/repo.py`), now with every ruleset
  file aggregated, a name declared twice rejected, and environments and Pages optional.
- `dk docs check|index|schema`: REPO.md, PURPOSE.md and MODULE.md in a flat YAML frontmatter
  subset, validated against shipped JSON Schema 2020-12 files; gitignore rules for uncommitted
  directories; REPO.md's generated index.
- `dk deps show|check|sync`: `depends_on` derived from imports, the stale check and the module
  import rules, with file:line and the fix (from spike S11).
- `dk module new`: modules from `<stack>/scaffold/module` with copier (from `tools/module.py`),
  plus `--db`.
- `dk python smoke|api-check|release`: from `tools/smoke.py`, `tools/api_check.py` and
  `tools/release.py`; the MCP probe follows the app's `interfaces`.
- `dk release classify`: the release-trigger classifier (from spike S3).
