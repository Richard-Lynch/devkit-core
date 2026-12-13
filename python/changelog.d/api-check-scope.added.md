`dk python api-check` reads the modules that are the project's API from `[tool.devkit] api` in
its pyproject.toml (a non-empty list; arguments still win), so an application can scope the check
without editing the template-owned `make api-check`. A deliberate break now has a way through:
griffe still lists the breaks, and the check passes when `[project].version` has a major above the
tag's, or when each break's dotted path (`pkg.mod.func`) is named in an unreleased `breaking` or
`removed` fragment (on a 0.x release PR, in the prepared CHANGELOG section's Breaking or Removed
group). A failure lists the breaks nothing names. Found by agent-sessions (template-core#119).
