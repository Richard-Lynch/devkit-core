"""`dk release tag VERSION [--dry-run]`: tag a green, clean main and push the tag (lifecycle L5).

Runs on the host: it pushes as you and asks `gh` about CI. It refuses (one line, exit 1) unless:

1. HEAD is on `main`, the tree is clean, and HEAD is `origin/main` after a fetch;
2. CI for HEAD is green: `gh run list --commit` finds at least one run, and every one has
   completed successfully;
3. VERSION is `vX.Y.Z` and newer (semver) than the newest `v*` tag;
4. something shipped changed since that tag: a path that matches the `shipped` globs of
   `.github/release-rules.json` and is not template-owned (`dk release classify`'s rules). The
   first release, with no tag yet, ships everything.

When the repo has `[project].version` (python/pyproject.toml, else the root's), it must equal
VERSION without the `v`. Then it creates the annotated tag VERSION on HEAD and pushes it to
origin; `--dry-run` runs every check and says what it would do, writing nothing.
"""

import json
import re
import subprocess
import tomllib
from pathlib import Path

from devkit_core.classify import RULES, git, load_rules, matches
from devkit_core.facts import DkError

VERSION = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
SHOWN = 3  # failing CI runs named in a refusal

type Semver = tuple[int, int, int]


def gh(root: Path, *args: str) -> str:
    """Gh's stdout.

    Raises:
        DkError: gh failed (not installed, not logged in, no such repo).
    """
    try:
        result = subprocess.run(
            ["gh", *args], cwd=root, capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        msg = "gh is not installed; release runs on the host, where gh is"
        raise DkError(msg) from None
    if result.returncode != 0:
        msg = f"gh {' '.join(args)}: {result.stderr.strip()}"
        raise DkError(msg)
    return result.stdout


def semver(tag: str) -> Semver:
    """``vX.Y.Z`` as numbers.

    Raises:
        DkError: ``tag`` is not ``vX.Y.Z``.
    """
    found = VERSION.fullmatch(tag)
    if found is None:
        msg = f"{tag!r} is not vX.Y.Z, e.g. v1.2.0"
        raise DkError(msg)
    major, minor, patch = (int(part) for part in found.groups())
    return major, minor, patch


def newest_tag(root: Path) -> str | None:
    tags = [t for t in git(root, "tag", "--list", "v*").split() if VERSION.fullmatch(t)]
    return max(tags, key=semver) if tags else None


def check_main(root: Path) -> str:
    """HEAD, on a clean ``main`` at ``origin/main`` (tags fetched too).

    Raises:
        DkError: another branch, a dirty tree, or HEAD is not ``origin/main``.
    """
    branch = git(root, "branch", "--show-current").strip()
    if branch != "main":
        msg = f"on {branch or 'a detached HEAD'}, not main: release from main (`git switch main`)"
        raise DkError(msg)
    if git(root, "status", "--porcelain").strip():
        msg = "the tree is not clean: commit or stash first (`git status`)"
        raise DkError(msg)
    git(root, "fetch", "--quiet", "--tags", "origin", "main")
    head = git(root, "rev-parse", "HEAD").strip()
    if head != git(root, "rev-parse", "origin/main").strip():
        msg = "main is not at origin/main: pull or push first"
        raise DkError(msg)
    return head


def check_ci(root: Path, commit: str) -> None:
    """Every CI run on ``commit`` completed successfully, and there is at least one.

    Raises:
        DkError: no run yet, one still running, or one that did not succeed.
    """
    out = gh(root, "run", "list", "--commit", commit, "--json", "status,conclusion,workflowName")
    runs = json.loads(out or "[]")
    if not isinstance(runs, list) or not runs:
        msg = f"no CI run on {commit[:12]} yet: wait for CI on main, then retry"
        raise DkError(msg)
    bad: list[str] = []
    for run in runs:
        if not isinstance(run, dict):
            msg = f"gh run list: unexpected output {out.strip()[:80]!r}"
            raise DkError(msg)
        status, conclusion = run.get("status"), run.get("conclusion")
        if status != "completed" or conclusion != "success":
            bad.append(f"{run.get('workflowName')} ({conclusion or status})")
    if bad:
        more = f" and {len(bad) - SHOWN} more" if len(bad) > SHOWN else ""
        msg = f"CI on {commit[:12]} is not green: {', '.join(bad[:SHOWN])}{more}"
        raise DkError(msg)


def check_newer(version: str, previous: str | None) -> None:
    """``version`` is newer than ``previous``.

    Raises:
        DkError: it is not.
    """
    if previous is not None and semver(version) <= semver(previous):
        msg = f"{version} is not newer than the newest tag {previous}"
        raise DkError(msg)


def shipped_changes(root: Path, previous: str) -> list[str]:
    """Paths changed since ``previous`` that consumers receive: shipped and not template-owned.

    Raises:
        DkError: the rules file is broken, or nothing shipped changed.
    """
    rules = load_rules(root / RULES)
    paths = git(root, "diff", "--name-only", "-z", "--no-renames", f"{previous}..HEAD").split("\0")
    shipped = [
        path
        for path in filter(None, paths)
        if matches(path, rules["shipped"]) and not matches(path, rules["template_owned"])
    ]
    if not shipped:
        msg = f"nothing shipped changed since {previous} ({RULES} `shipped`): nothing to release"
        raise DkError(msg)
    return shipped


def check_pyproject(root: Path, version: str) -> None:
    """``[project].version`` equals ``version`` without its ``v``, when the repo has one.

    Raises:
        DkError: it differs, or pyproject.toml is not TOML.
    """
    for path in (root / "python" / "pyproject.toml", root / "pyproject.toml"):
        if path.is_file():
            break
    else:
        return
    rel = path.relative_to(root).as_posix()
    try:
        project = tomllib.loads(path.read_text()).get("project", {})
    except tomllib.TOMLDecodeError as error:
        msg = f"{rel}: {error}"
        raise DkError(msg) from None
    found = project.get("version") if isinstance(project, dict) else None
    if found is not None and found != version.removeprefix("v"):
        msg = f"{rel}: [project].version is {found!r}, not {version.removeprefix('v')!r}: bump it"
        raise DkError(msg)


def tag(root: Path, version: str, *, dry_run: bool) -> int:
    semver(version)
    head = check_main(root)
    check_ci(root, head)
    previous = newest_tag(root)
    check_newer(version, previous)
    changed = shipped_changes(root, previous) if previous is not None else []
    check_pyproject(root, version)
    since = f"{len(changed)} shipped change(s) since {previous}" if previous else "first release"
    print(f"{version} at {head[:12]}: {since}")
    for path in changed:
        print(f"  {path}")
    if dry_run:
        print(f"dry run: would tag {version} (annotated) and push it to origin; nothing written")
        return 0
    git(root, "tag", "--annotate", version, "--message", version, head)
    git(root, "push", "--quiet", "origin", f"refs/tags/{version}")
    print(f"pushed {version}")
    return 0
