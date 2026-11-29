"""Release facts for CI (managed by template-python-app). Stdlib only; runs on the runner.

    python3 tools/release.py status   print version=<x> and released=<true|false> (GITHUB_OUTPUT)
    python3 tools/release.py notes    print the CHANGELOG.md section for [project].version

`released` asks the GitHub API whether release v<version> exists (GH_TOKEN, GITHUB_REPOSITORY). The
notes must exist and be non-empty: releasing without saying what changed fails here.
"""

import json
import os
import re
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOT_FOUND = 404


def version() -> str:
    found = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", found):
        sys.exit(f"[project].version {found!r} is not MAJOR.MINOR.PATCH")
    return found


def released(tag: str) -> bool:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/releases/tags/{tag}",
        headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}"},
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
    """The body of the ``## [wanted]`` section of a keep-a-changelog file."""
    section = re.search(
        rf"^## \[{re.escape(wanted)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.MULTILINE | re.DOTALL
    )
    body = section.group(1).strip() if section else ""
    if not body:
        sys.exit(f"CHANGELOG.md has no non-empty '## [{wanted}]' section")
    return body


def main(argv: list[str]) -> None:
    match argv:
        case ["status"]:
            current = version()
            print(f"version={current}")
            print(f"released={json.dumps(released(f'v{current}'))}")
        case ["notes"]:
            print(notes((ROOT / "CHANGELOG.md").read_text(), version()))
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
