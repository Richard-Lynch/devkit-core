`dk python api-check` reads the modules that are the project's API from `[tool.devkit] api` in
its pyproject.toml (arguments still win), so an application can scope the check without editing
the template-owned `make api-check`. A deliberate break now has a way through: griffe still lists
the breaks, but the check passes when `[project].version` has a major above the tag's, when an
unreleased `breaking` or `removed` fragment declares it, or, on a 0.x release PR, when the prepared
version's CHANGELOG section has a Breaking or Removed group. Found by agent-sessions
(template-core#119).
