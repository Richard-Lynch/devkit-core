`dk release check-fragments` in a devcontainer CI job (template-core#117): with no
`GITHUB_EVENT_PATH` and a detached checkout, it asks GitHub through `gh` for the open pull request
at HEAD, else at the second parent of Actions' merge commit, so `release/next` passes and the
`no-changelog` label counts. It fails closed when CI's merge commit has no open pull request or the clone is shallow, refuses
two it cannot tell apart, and gives a fork's `release/*` branch no exemption.
