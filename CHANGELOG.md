# Changelog

Releasing is merging a PR that bumps `[project].version` and adds its section here, then tagging the
merge commit `v<version>` (git tags only; no PyPI).
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions: [SemVer](https://semver.org).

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
