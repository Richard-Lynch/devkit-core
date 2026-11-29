# syntax=docker/dockerfile:1
# managed by template-python-app. Stage `dev` is the devcontainer and the CI gate environment
# (RULE-0077): toolchain only, the source is bind-mounted at /workspace.
FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv
FROM hadolint/hadolint:v2.15.1-debian@sha256:9a3944b7fddcb947d1ffd90829ac1a6e5c30479223358f249d8b96c7d0019e27 AS hadolint

# ---- python: the interpreter .python-version names, installed by uv (RULE-0078)
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS python
# `python`/`python3` go on every user's PATH (uv's default bin dir is root's ~/.local/bin).
ENV UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    UV_PYTHON_BIN_DIR=/usr/local/bin \
    UV_PYTHON_PREFERENCE=only-managed
COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /opt/toolchain
COPY .python-version .
# --default opted in explicitly: uv marks it a preview feature
RUN uv python install --default --preview-features python-install-default \
    && chmod -R a+rX /opt/uv-python

# ---- dev: python + uv + make + prek + copier + hadolint + git
FROM python AS dev
COPY --from=hadolint /bin/hadolint /usr/local/bin/hadolint
# renovate: datasource=pypi depName=prek
ARG PREK_VERSION=0.5.11
# renovate: datasource=pypi depName=copier
ARG COPIER_VERSION=9.19.1
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl git less make openssh-client sudo \
    && rm -rf /var/lib/apt/lists/*
ENV UV_TOOL_DIR=/opt/uv-tools \
    UV_TOOL_BIN_DIR=/usr/local/bin
RUN uv tool install "prek==${PREK_VERSION}" \
    && uv tool install "copier==${COPIER_VERSION}" \
    && prek --version && copier --version && make --version && hadolint --version
# The bind-mounted checkout belongs to another uid in CI; git must still work in it. Any uid may
# create the venv and install extra interpreters (`make test-on`). Passwordless sudo is the devcontainer
# convention: features (docker-outside-of-docker's socket proxy) need it. Dev image only, never prod.
RUN git config --system safe.directory '*' \
    && useradd --create-home --uid 1000 --shell /bin/bash dev \
    && echo 'dev ALL=(root) NOPASSWD:ALL' > /etc/sudoers.d/dev && chmod 0440 /etc/sudoers.d/dev \
    && mkdir -p /opt/venv /cache/uv /workspace \
    && chmod 1777 /opt/venv /cache/uv /opt/uv-python /opt/uv-python/.temp /workspace
# The venv and every cache live outside the checkout, so any uid can run the gate in it.
ENV IN_DEVCONTAINER=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_CACHE_DIR=/cache/uv \
    UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    RUFF_CACHE_DIR=/tmp/ruff-cache \
    COVERAGE_FILE=/tmp/.coverage \
    PYTEST_ADDOPTS="-p no:cacheprovider" \
    PREK_HOME=/tmp/prek
WORKDIR /workspace
# By name: the devcontainer CLI remaps dev's uid to the host user's on Linux, and a numeric USER
# would then name a uid with no passwd entry (sudo, and with it the docker socket proxy, fail).
# hadolint ignore=DL3066
USER dev
CMD ["sleep", "infinity"]
