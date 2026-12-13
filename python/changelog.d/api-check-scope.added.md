`dk python api-check` reads the modules that are the project's API from `[tool.devkit] api` in
its pyproject.toml (arguments still win), so an application can scope the check without editing
the template-owned `make api-check`; and it lets a break through when `[project].version` has a
major above the tag's, as its docstring promised (griffe still lists the breaks). Found by
agent-sessions (template-core#119).
