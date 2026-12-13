Changelog fragments (template-core#117): a PR adds `<stack>/changelog.d/<slug>.<type>.md`
instead of editing CHANGELOG.md, and one release PR collects them. `dk release fragment TYPE TEXT`
writes one; `dk release prepare [--notes F] [--dry-run]` bumps `[project].version` from the newest
`v*` tag by the strongest type (breaking or removed: major, a minor while 0.x; added or
deprecated: minor; else patch), writes the Keep a Changelog section with each fragment's PR
number, puts `<slug>.notes.md` into the release notes file and deletes the fragments; `dk release
pr [--lock CMD] [--notes F] [--dry-run]` (host) rebuilds `release/next` from origin/main, prepares
it, refreshes the lock, and opens or updates the release PR; `dk release check-fragments [--base
REF] [--no-changelog]` is the PR gate: no version or CHANGELOG heading edits outside `release/*`,
and a fragment for every shipped change unless the PR is labelled `no-changelog`.
