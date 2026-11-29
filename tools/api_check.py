"""Fail on a breaking public-API change since the last release tag (D13: griffe).

managed by template-python-app. Compares src/devkit_core with the newest `v*` tag. With no tag
yet there is nothing to break, and it says so. A deliberate break is a major version bump: bump
[project].version's major and this check compares against the new baseline after release.
"""

import subprocess
import sys

PACKAGE = "devkit_core"


def last_tag() -> str | None:
    tags = subprocess.run(
        ["git", "tag", "--list", "v*", "--sort=-v:refname"],
        capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    return tags[0] if tags else None


def main() -> int:
    tag = last_tag()
    if tag is None:
        print("api-check: no release tag yet, so no API to break")
        return 0
    print(f"api-check: {PACKAGE} against {tag}")
    return subprocess.run(
        ["griffe", "check", PACKAGE, "--search", "src", "--against", tag, "--verbose"],
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
