`dk release check-fragments` in a devcontainer CI job (template-core#117): with no
`GITHUB_EVENT_PATH` and a detached checkout (Actions' merge commit), it asks GitHub through `gh`
for the open pull request whose head is HEAD's second parent, so `release/next` passes and the
`no-changelog` label counts. A push to main (no open PR at HEAD) is not a pull request.
