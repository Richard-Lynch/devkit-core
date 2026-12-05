"""`dk python release status|notes`: release facts for CI, on the runner.

    dk python release status   print version=<x> and released=<true|false> (for GITHUB_OUTPUT)
    dk python release notes    print the CHANGELOG.md section for [project].version

Both read the stack's pyproject.toml (python/ in the stack layout); notes read python/CHANGELOG.md
when it exists, else the repo root's.

`released` asks the GitHub API whether release v<version> exists (GH_TOKEN, GITHUB_REPOSITORY). The
notes must exist and be non-empty: releasing without saying what changed fails here.
"""

import json
import os
import re
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

from devkit_core.facts import DkError, Layout

NOT_FOUND = 404


class ReleaseError(DkError):
    """The version or the changelog is not releasable."""


def version(layout: Layout) -> str:
    """``[project].version`` of the stack's pyproject.toml.

    Raises:
        ReleaseError: it is not MAJOR.MINOR.PATCH.
    """
    found = tomllib.loads((layout.stack / "pyproject.toml").read_text())["project"]["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", found):
        msg = f"[project].version {found!r} is not MAJOR.MINOR.PATCH"
        raise ReleaseError(msg)
    return found


def released(tag: str) -> bool:
    """Whether GitHub has release ``tag`` (the runner's GITHUB_REPOSITORY and GH_TOKEN).

    Raises:
        HTTPError: any answer but found or not found.
    """
    env = os.environ  # ruff: ignore[banned-api] CI's own variables; dk has no Settings
    request = urllib.request.Request(
        f"https://api.github.com/repos/{env['GITHUB_REPOSITORY']}/releases/tags/{tag}",
        headers={"Authorization": f"Bearer {env['GH_TOKEN']}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10):  # ruff: ignore[suspicious-url-open-usage] fixed https URL
            return True
    except urllib.error.HTTPError as error:
        with error:  # an HTTPError holds the response open until closed
            if error.code == NOT_FOUND:
                return False
            raise


def notes(text: str, wanted: str) -> str:
    """The body of the ``## [wanted]`` section of a keep-a-changelog file.

    Raises:
        ReleaseError: the section is missing or empty.
    """
    section = re.search(
        rf"^## \[{re.escape(wanted)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.MULTILINE | re.DOTALL
    )
    body = section.group(1).strip() if section else ""
    if not body:
        msg = f"CHANGELOG.md has no non-empty '## [{wanted}]' section"
        raise ReleaseError(msg)
    return body


def changelog(layout: Layout) -> Path:
    """The stack's own CHANGELOG.md (python/CHANGELOG.md) when it has one, else the repo's."""
    own = layout.stack / "CHANGELOG.md"
    return own if own.is_file() else layout.facts.root / "CHANGELOG.md"


def main(layout: Layout, action: str) -> int:
    if action == "status":
        current = version(layout)
        print(f"version={current}")
        print(f"released={json.dumps(released(f'v{current}'))}")
    else:
        print(notes(changelog(layout).read_text(), version(layout)))
    return 0
