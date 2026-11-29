# managed by template-python-app: the one entrypoint's plumbing (D63). Every repo includes this file
# unchanged. `make <target>` is the only command people, Claude Code, CI, hooks and docs use:
# - host-only targets (up, down, urls, repo-check, repo-apply) run here: they act on this checkout's
#   container or on GitHub as you;
# - every other target, run on the host, re-runs itself in this checkout's devcontainer
#   (tools/dev.py starts it if needed); inside the devcontainer (IN_DEVCONTAINER=1) it runs directly.
# Every goal is .PHONY, so a file named like a target can never shadow it (TRAP-0017); recipes are
# single tool or script invocations, with logic in tools/*.py.
SHELL := /bin/bash
.SHELLFLAGS := -euo pipefail -c
MAKEFLAGS += --no-builtin-rules --no-print-directory
.DEFAULT_GOAL := help
HOST_TARGETS := up down clean urls repo-check repo-apply

.PHONY: $(HOST_TARGETS)
up: ## host: build/start this checkout's devcontainer
	@python3 tools/dev.py up
down: ## host: remove this checkout's devcontainer (volumes are kept)
	@python3 tools/dev.py down
clean: ## host: remove all this checkout made in Docker (container, venv volume, images)
	@python3 tools/dev.py clean
urls: ## host: where the dev servers' Docker-assigned ports are
	@python3 tools/dev.py urls
repo-check: ## host: compare GitHub settings with .github/ (needs admin gh)
	@python3 tools/repo.py check
repo-apply: ## host: apply .github/ rulesets, settings, environments, Pages (needs admin gh)
	@python3 tools/repo.py apply

ifneq ($(IN_DEVCONTAINER),1)
# On the host: anything else (and `make` alone) runs in the devcontainer, variables passed along
# verbatim: unexpanded ($(value)), single-quoted for the shell, any ' inside it escaped.
FORWARD := $(or $(filter-out $(HOST_TARGETS),$(MAKECMDGOALS)),help)
FORWARD_VARS := ARGS PYTHON VERSION ALIAS NAME DESCRIPTION
Q := '
shell-quote = $(Q)$(subst $(Q),$(Q)\$(Q)$(Q),$(value $(1)))$(Q)
.PHONY: $(FORWARD)
$(FORWARD):
	@python3 tools/dev.py run make $@ $(foreach v,$(FORWARD_VARS),$(if $(value $(v)),$(v)=$(call shell-quote,$(v))))
else
.PHONY: help
help: ## list targets (`make` alone)
	@python3 tools/make_help.py $(MAKEFILE_LIST)
endif
