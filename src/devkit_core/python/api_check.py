"""`dk python api-check`: fail on a breaking public-API change since the last release tag (griffe).

Compares the package with the newest `v*` tag. With no tag yet there is nothing to break, and it
says so. A deliberate break is a major version bump. griffe runs from the project's venv
(`uv run --directory <stack>`), since dk itself is stdlib only.
"""

import subprocess
from pathlib import Path

from devkit_core.facts import Layout


def last_tag(root: Path) -> str | None:
    tags = subprocess.run(
        ["git", "tag", "--list", "v*", "--sort=-v:refname"],
        capture_output=True,
        text=True,
        check=True,
        cwd=root,
    ).stdout.split()
    return tags[0] if tags else None


def command(layout: Layout, tag: str) -> list[str]:
    package = layout.facts.require_package()
    search = layout.src.relative_to(layout.stack).as_posix()
    uv = ["uv", "run", "--directory", str(layout.stack)]
    return [*uv, "griffe", "check", package, "--search", search, "--against", tag, "--verbose"]


def main(layout: Layout) -> int:
    package = layout.facts.require_package()  # first: a repo without a package has no API to check
    tag = last_tag(layout.facts.root)
    if tag is None:
        print("api-check: no release tag yet, so no API to break")
        return 0
    print(f"api-check: {package} against {tag}")
    return subprocess.run(command(layout, tag), check=False).returncode
