"""`dk python api-check`: fail on a breaking public-API change since the last release tag (griffe).

Compares the package with the newest `v*` tag. With no tag yet there is nothing to break, and it
says so. A deliberate break is a major version bump. griffe runs from the project's venv
(`uv run --project <stack>`), since dk itself is stdlib only, with the repo root as its working
directory: griffe resolves `--search` against a checkout of the tag's root, so the search path is
the source directory relative to the repo root (`python/src`), the same in both trees.

By default the whole package is the API. A project whose Python API is narrower (an application,
or dk itself, whose contract is its CLI) names the modules that are its API: only those are
checked, each against the tag. They must be modules: griffe passes a function path unchecked.
"""

import subprocess
from collections.abc import Sequence
from pathlib import Path

from devkit_core.facts import DkError, Layout


def last_tag(root: Path) -> str | None:
    tags = subprocess.run(
        ["git", "tag", "--list", "v*", "--sort=-v:refname"],
        capture_output=True,
        text=True,
        check=True,
        cwd=root,
    ).stdout.split()
    return tags[0] if tags else None


def scope(layout: Layout, objects: Sequence[str]) -> list[str]:
    """The modules to check: ``objects``, or the whole package when none are named.

    Raises:
        DkError: an object is outside the package or is not a module under src/.
    """
    package = layout.facts.require_package()
    for dotted in objects:
        base = layout.src.joinpath(*dotted.split("."))
        inside = dotted == package or dotted.startswith(f"{package}.")
        if not inside or not (
            base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()
        ):
            msg = (
                f"api-check: {dotted} is not a module of {package} under "
                f"{layout.rel(layout.src)}/ (griffe checks modules, e.g. {package}.cli)"
            )
            raise DkError(msg)
    return list(objects) or [package]


def command(layout: Layout, tag: str, target: str | None = None) -> list[str]:
    target = target or layout.facts.require_package()
    search = layout.rel(layout.src)
    uv = ["uv", "run", "--project", str(layout.stack)]
    return [*uv, "griffe", "check", target, "--search", search, "--against", tag, "--verbose"]


def main(layout: Layout, objects: Sequence[str] = ()) -> int:
    targets = scope(layout, objects)  # first: a repo without a package has no API to check
    tag = last_tag(layout.facts.root)
    if tag is None:
        print("api-check: no release tag yet, so no API to break")
        return 0
    failed = 0
    for target in targets:
        print(f"api-check: {target} against {tag}")
        argv = command(layout, tag, target)
        code = subprocess.run(argv, check=False, cwd=layout.facts.root).returncode
        failed = failed or code
    return failed
