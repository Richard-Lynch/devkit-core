# This project's own make targets (seeded by template-python-app; yours to change). Document each
# with `## ` so `make help` lists it; on the host they run in the devcontainer automatically.
# Keep recipes to single tool or script invocations (logic goes in tools/ or src/).
#
# .PHONY: seed
# seed: ## load example data
# 	uv run python -m mypackage.seed

# Host-only: it pushes a tag as you and asks gh about CI, so it never runs in the devcontainer.
# The host has uv but no venv (the container's lives in a volume), and its uv may predate
# [tool.uv].required-version, which only the container's tooling needs: so dk runs from this
# checkout in a throwaway env (--isolated --with-editable .; stdlib-only, nothing to resolve) with
# the project config skipped (--no-config). NB: the bridge must see `HOST_TARGETS += release`
# before it computes FORWARD; while the Makefile includes project.mk only in the container, the
# host forwards `make release` there (see progress.md).
HOST_TARGETS += release
.PHONY: release
release: ## host: tag a green main VERSION and push the tag: VERSION=vX.Y.Z [ARGS=--dry-run]
	$(if $(VERSION),,$(error VERSION is required, e.g. make release VERSION=v0.4.0))
	@uv run --no-config --no-project --isolated --with-editable . dk release tag $(VERSION) $(ARGS)
