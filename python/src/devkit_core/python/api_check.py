"""`dk python api-check`: fail on a breaking public-API change since the last release tag (griffe).

Compares the package with the newest `v*` tag. With no tag yet there is nothing to break, and it
says so. A deliberate break is declared; griffe still lists the breaks, but the check passes. A
version whose major is above the tag's (`[project].version`) declares every break. Otherwise each
break must be named, by the dotted path of the object griffe reports (`pkg.mod.Class.method`, its
module from the file griffe names), in an unreleased `breaking` or `removed` changelog fragment,
or, on a 0.x release PR, in the Breaking or Removed group of the prepared version's CHANGELOG
section (`dk release prepare` moved the fragments there and bumped only the minor). A failure lists
the breaks nothing names. griffe failing without listing a break (it could not load the package)
always fails.

Fragments are read from the working tree, so a local untracked fragment counts here and not in CI.
On 0.x, between merging the release PR and pushing its tag, main still passes on the CHANGELOG
section; once tagged, the check compares with the new tag.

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
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

from devkit_core import changelog, release
from devkit_core.facts import DkError, Layout

BREAK = re.compile(r"(?P<file>\S+\.py):\d+: (?P<object>\S+):")
PARAMETER = re.compile(r"\(.*\)$")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
# griffe's log lines: "%(levelname)-10s %(message)s"
LOG = re.compile(r"(DEBUG|INFO|WARNING|ERROR|CRITICAL) +\S")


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
    if not isinstance(api, list) or not api or not all(isinstance(item, str) for item in api):
        msg = (
            f"{layout.rel(layout.stack / 'pyproject.toml')}: [tool.devkit] api must be a non-empty "
            f'list of module names, e.g. ["{layout.facts.require_package()}.cli"], got {api!r}'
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


def version_of(project: dict[str, object]) -> release.Semver | None:
    """``[project].version`` as numbers, None when it is absent or not MAJOR.MINOR.PATCH."""
    table = project.get("project")
    version = table.get("version") if isinstance(table, dict) else None
    return release.parse_semver(f"v{version}") if isinstance(version, str) else None


def broken(layout: Layout, output: str) -> list[str] | None:
    """The dotted paths of the objects griffe's verbose output reports broken.

    Each break is a block ending in a blank line, starting with ``<file>:<line>: <object>:``: the
    file relative to the repo root, the object relative to its module (``<module>`` for the module
    itself, ``(param)`` for a parameter). griffe's log lines (``WARNING   ...``) are skipped.

    None when no block does (griffe failed for another reason, e.g. it could not load the package).

    Raises:
        DkError: some blocks are breaks and another is not: an unread break must not pass unseen.
    """
    prefix = f"{layout.rel(layout.src)}/"
    found: list[str] = []
    unread: list[str] = []
    lines = [line for line in ANSI.sub("", output).splitlines() if not LOG.match(line)]
    for block in "\n".join(lines).split("\n\n"):
        first = block.strip("\n").partition("\n")[0]
        if not first:
            continue
        head = BREAK.fullmatch(first)
        if head is None:
            unread.append(first)
            continue
        module = head["file"].removeprefix(prefix).removesuffix(".py").removesuffix("/__init__")
        member = PARAMETER.sub("", head["object"])
        dotted = module.replace("/", ".") + ("" if member == "<module>" else f".{member}")
        if dotted not in found:
            found.append(dotted)
    if found and unread:
        msg = (
            f"api-check: griffe reported {unread[0]!r}, which is not a break dk can read "
            "(`<file>:<line>: <object>:`), so this check cannot pass: report it on devkit-core"
        )
        raise DkError(msg)
    return found or None


def names(text: str, dotted: str) -> bool:
    """Whether ``text`` names ``dotted`` (not a longer path that starts with it)."""
    return re.search(rf"(?<![\w.-]){re.escape(dotted)}(?!\.?[\w-])", text) is not None


def command(layout: Layout, tag: str, target: str | None = None) -> list[str]:
    target = target or layout.facts.require_package()
    search = layout.rel(layout.src)
    uv = ["uv", "run", "--project", str(layout.stack)]
    return [*uv, "griffe", "check", target, "--search", search, "--against", tag, "--verbose"]


def run(layout: Layout, targets: Sequence[str], tag: str) -> list[str] | int:
    """Griffe on each target against ``tag``, its report shown: the broken objects' dotted paths.

    An exit code instead when griffe failed without reporting a break.

    Raises:
        DkError: a break in griffe's report that dk cannot read.
    """
    breaks: list[str] = []
    for target in targets:
        print(f"api-check: {target} against {tag}", flush=True)
        result = subprocess.run(
            command(layout, tag, target),
            check=False,
            cwd=layout.facts.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        output = result.stdout or ""
        sys.stdout.write(output)
        if not result.returncode:
            continue
        found = broken(layout, output)
        if found is None:
            return result.returncode  # griffe failed without a break: not something to declare
        breaks += [b for b in found if b not in breaks]
    return breaks


def main(layout: Layout, objects: Sequence[str] = ()) -> int:
    """Run griffe on each target; pass breaks a major bump or a changelog entry declares.

    Raises:
        DkError: a break nothing declares (with a fragment problem found on the way).
    """
    project = pyproject(layout)
    # first: a repo without a package has no API to check
    targets = scope(layout, list(objects) or configured(layout, project))
    tag = last_tag(layout.facts.root)
    if tag is None:
        print("api-check: no release tag yet, so no API to break")
        return 0
    breaks = run(layout, targets, tag)
    if isinstance(breaks, int):
        return breaks
    if not breaks:
        return 0
    version, ours = version_of(project), release.parse_semver(tag)
    if version and ours and version[0] > ours[0]:
        bump = ".".join(map(str, version))
        print(f"api-check: {bump} is a major above {tag}, so these breaks are allowed")
        return 0
    try:
        declared, problem = changelog.declarations(layout, version, ours), ""
    except DkError as error:
        declared, problem = [], f"\n{error}"
    missing: list[str] = []
    for dotted in breaks:
        sources = [source for source, text in declared if names(text, dotted)]
        if sources:
            print(f"api-check: {dotted}: declared in {sources[0]}")
        else:
            missing.append(dotted)
    if not missing:
        return 0
    msg = (
        f"api-check: breaks no breaking or removed fragment names: {', '.join(missing)}: name each "
        "in one (`dk release fragment breaking TEXT`), or bump the major"
    )
    raise DkError(msg + problem)
