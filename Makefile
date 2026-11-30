# managed by template-python-app: `make` lists targets; `make check` is the gate (D63).
# Add this project's own targets to project.mk (seeded; yours), never here.
include make/bridge.mk

ifeq ($(IN_DEVCONTAINER),1)
.PHONY: setup ci check check-extra fix lint types test test-on add audit upgrade drift update

setup: ## install dependencies (creates/refreshes uv.lock; CI's UV_LOCKED=1 fails a stale one) and git hooks
	uv sync --all-groups
	git config core.hooksPath .githooks

ci: ## what CI runs: install exactly what uv.lock pins, then the gate
	uv sync --locked --all-groups
	$(MAKE) check

check: lint types test check-extra ## the gate: everything CI checks

check-extra: api-check

fix: ## format + autofix
	uv run ruff format
	uv run ruff check --fix

lint: ## every prek hook over every file, the ast-grep rule tests, deptry
	prek run --all-files
	uv run ast-grep test --skip-snapshot-tests
	uv run deptry src

types: ## pyrefly
	uv run pyrefly check

test: ## pytest + coverage; extra pytest args: ARGS="-k hello -x"
	uv run pytest $(ARGS)

test-on: ## tests on another interpreter in its own venv: PYTHON=3.13 [ARGS=...]
	$(if $(PYTHON),,$(error PYTHON is required, e.g. make test-on PYTHON=3.13))
	UV_PROJECT_ENVIRONMENT=/tmp/venv-$(PYTHON) uv run --locked --all-groups --python $(PYTHON) pytest $(ARGS)

add: ## add dependencies inside the cooldown: ARGS="httpx2" or ARGS="--dev x"
	$(if $(ARGS),,$(error ARGS is required, e.g. make add ARGS=httpx2))
	uv add $(ARGS)

audit: ## known vulnerabilities in the locked dependencies
	uv audit --preview-features audit-command # opted in: uv marks the command experimental

upgrade: ## upgrade every dependency inside the cooldown, then run the gate
	uv lock --upgrade
	$(MAKE) check

drift: ## fail if a newer template-python-app version exists (`make update` takes it)
	@copier check-update --quiet || { status=$$?; copier check-update; \
		echo "take it with \`make update\` (Renovate also opens it as a PR)"; exit $$status; }

update: ## take a template-python-app version, then the gate: [VERSION=v1.2.0] [ARGS="-d python_version=3.15"]
	copier update --defaults $(if $(VERSION),--vcs-ref $(VERSION)) $(ARGS)
	$(MAKE) setup
	$(MAKE) check

.PHONY: build api-check
build: ## sdist + wheel into dist/
	uv build

api-check: ## fail on a breaking public-API change since the last release tag (griffe)
	uv run dk python api-check --layout flat devkit_core.cli

-include project.mk
endif
