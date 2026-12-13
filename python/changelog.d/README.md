# Changelog fragments

A PR that changes what consumers receive (`.github/release-rules.json` `shipped`) adds one file
here instead of editing CHANGELOG.md, so PRs never conflict over it:

- `<slug>.<type>.md`, type one of `breaking`, `added`, `changed`, `deprecated`, `removed`,
  `fixed`, `security`: the body is the bullet's text, without the PR number.
- `<slug>.notes.md` (optional): plain-language release notes.

`dk release fragment TYPE "text"` writes one, named after the branch. A release collects them:
`dk release prepare` (or `dk release pr`, which also opens the release PR) bumps the version from
the strongest type, writes the CHANGELOG section with each fragment's PR number, and deletes them.
This README stays: it keeps the directory, which switches the fragment check on.
