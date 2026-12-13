"""`dk python api-check`: fail on a breaking public-API change since the last release tag (griffe).

Compares the package with the newest `v*` tag. With no tag yet there is nothing to break, and it
says so. A deliberate break is declared; griffe still lists the breaks, but the check passes. It is
declared by `[project].version` with a major above the tag's, or by an unreleased `breaking` or
`removed` changelog fragment (on the release PR, by the prepared version's CHANGELOG section with
that group: `dk release prepare` bumps only the minor while 0.x).

griffe runs from the project's venv (`uv run --project <stack>`), since dk itself is stdlib only,
with the repo root as its working directory: griffe resolves `--search` against a checkout of the
tag's root, so the search path is the source directory relative to the repo root (`python/src`),
the same in both trees.

By default the whole package is the API. A project whose Python API is narrower (an application,
or dk itself, whose contract is its CLI) names the modules that are its API, in its pyproject.toml
(`[tool.devkit] api = ["pkg.cli"]`) or as arguments, which win: only those are checked, each
against the tag. They must be modules: griffe passes a function path unchecked.
"""

import re
import subprocess
import tomllib
from collections.abc import Sequence
from pathlib import Path

from devkit_core import changelog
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


def pyproject(layout: Layout) -> dict[str, object]:
    """The stack's pyproject.toml (empty when there is none).

    Raises:
        DkError: it is not valid TOML.
    """
    path = layout.stack / "pyproject.toml"
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as error:
        msg = f"{layout.rel(path)}: {error}"
        raise DkError(msg) from error


def configured(layout: Layout, project: dict[str, object]) -> list[str]:
    """``[tool.devkit] api``: the modules that are the project's API (none: the whole package).

    Raises:
        DkError: it is not a list of strings.
    """
    tool = project.get("tool")
    devkit = tool.get("devkit") if isinstance(tool, dict) else None
    api = devkit.get("api") if isinstance(devkit, dict) else None
    if api is None:
        return []
    if not isinstance(api, list) or not all(isinstance(item, str) for item in api):
        msg = (
            f"{layout.rel(layout.stack / 'pyproject.toml')}: [tool.devkit] api must be a list of "
            f'module names, e.g. ["{layout.facts.require_package()}.cli"], got {api!r}'
        )
        raise DkError(msg)
    return [str(item) for item in api]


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


def major_bump(project: dict[str, object], tag: str) -> str | None:
    """``[project].version`` when its major is above ``tag``'s: a break is then intended."""
    table = project.get("project")
    version = table.get("version") if isinstance(table, dict) else None
    ours = re.match(r"(\d+)\.", version) if isinstance(version, str) else None
    theirs = re.match(r"v(\d+)\.", tag)
    if ours and theirs and int(ours[1]) > int(theirs[1]):
        return str(version)
    return None


def command(layout: Layout, tag: str, target: str | None = None) -> list[str]:
    target = target or layout.facts.require_package()
    search = layout.rel(layout.src)
    uv = ["uv", "run", "--project", str(layout.stack)]
    return [*uv, "griffe", "check", target, "--search", search, "--against", tag, "--verbose"]


def main(layout: Layout, objects: Sequence[str] = ()) -> int:
    project = pyproject(layout)
    # first: a repo without a package has no API to check
    targets = scope(layout, list(objects) or configured(layout, project))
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
    if not failed:
        return 0
    bump = major_bump(project, tag)
    if bump:
        print(f"api-check: {bump} is a major above {tag}, so these breaks are allowed")
        return 0
    declared = changelog.declared_break(layout, tag)
    if declared:
        print(f"api-check: {declared} declares these breaks, so they are allowed")
        return 0
    return failed
