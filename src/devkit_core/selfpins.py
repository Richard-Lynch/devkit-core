"""Self-pins: a repo's workflows calling its own workflows or actions, by commit (`dk release tag`).

A self-pin is `<owner>/<repo>/<path>@<40-hex sha> # vX.Y.Z` in `.github/**/*.y*ml`, `<owner>/<repo>`
being origin's. A release must ship pins that name its own version, so it takes two passes:

1. the pins do not yet point at the release: dk branches `release/VERSION` off main, repins every
   self-pin to HEAD (the feature commit) with `# VERSION`, commits, pushes and opens the PR;
2. once that PR is squash-merged, HEAD's parent is the feature commit and every pin names it with
   `# VERSION`: dk tags HEAD.

A repo without self-pins releases in one pass.
"""

import re
from pathlib import Path

from devkit_core.classify import git

ORIGIN = re.compile(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$")

type Pins = dict[Path, list[tuple[str, str]]]


def slug(root: Path) -> str | None:
    """``owner/repo`` of origin; None when origin is not on GitHub (no self-pins possible)."""
    found = ORIGIN.search(git(root, "config", "--get", "remote.origin.url").strip())  # as written
    return found.group(1) if found else None


def pattern(repo: str) -> re.Pattern[str]:
    return re.compile(rf"({re.escape(repo)}/[^@\s]+)@([0-9a-f]{{40}}) # (v\d+\.\d+\.\d+)")


def find(root: Path, repo: str) -> Pins:
    """Each workflow or action file's self-pins, as (commit, version) pairs."""
    found: Pins = {}
    for path in sorted((root / ".github").rglob("*.y*ml")):
        pins = [(m.group(2), m.group(3)) for m in pattern(repo).finditer(path.read_text())]
        if pins:
            found[path] = pins
    return found


def pinned_for(root: Path, version: str, head: str, pins: Pins) -> bool:
    """Whether HEAD is the merged self-pin PR for ``version``: every pin names HEAD's parent."""
    parent = git(root, "rev-parse", f"{head}^").strip()
    return all(commit == parent and v == version for found in pins.values() for commit, v in found)


def repinned(text: str, repo: str, commit: str, version: str) -> str:
    return pattern(repo).sub(lambda m: f"{m.group(1)}@{commit} # {version}", text)


def branch_name(version: str) -> str:
    return f"release/{version}"
