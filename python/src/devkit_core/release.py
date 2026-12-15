"""`dk release tag VERSION [--dry-run]`: tag a green, clean main and push the tag (lifecycle L5).

Runs on the host: it pushes as you and asks `gh` about CI. It refuses (one line, exit 1) unless:

1. HEAD is on `main`, the tree is clean, and HEAD is `origin/main` after a fetch;
2. CI for HEAD is green: `gh run list --commit` finds at least one run, and every one has
   completed successfully;
3. VERSION is `vX.Y.Z` and newer (semver) than the newest `v*` tag;
4. something shipped changed since that tag: a path that matches the `shipped` globs of
   `.github/release-rules.json` and is not template-owned (`dk release classify`'s rules). The
   first release, with no tag yet, ships everything.

A shipped path deleted (or renamed) since the last tag breaks consumers, so it needs a major bump
(before 1.0, a minor one: `0.x` minors are majors). When the repo has `[project].version`
(python/pyproject.toml, else the root's), it must equal VERSION without the `v`. A repo whose
workflows pin themselves by commit (`selfpins.py`) releases in two passes: the first opens the PR
that repins them to the release, the second, after it is squash-merged, tags. Tagging creates the
annotated tag VERSION on HEAD and pushes it to origin; `--dry-run` runs every check and says what
it would do, writing nothing.

Releasing template-core itself (`gh repo view` names `friction.TEMPLATE`, under any owner) closes
the friction loop: after the push, every `friction` issue closed since the previous tag's date gets
a comment, "fixed in VERSION: take it with `make update`". Any other repo skips this, so nobody
passes a flag and no other repo can comment there by mistake.
"""

import json
import re
import subprocess
import tomllib
from datetime import datetime
from pathlib import Path

from devkit_core import selfpins
from devkit_core.classify import RULES, git, load_rules, matches
from devkit_core.facts import DkError
from devkit_core.friction import LABEL, TEMPLATE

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
    found = parse_semver(tag)
    if found is None:
        msg = f"{tag!r} is not vX.Y.Z, e.g. v1.2.0"
        raise DkError(msg)
    return found


def parse_semver(tag: str) -> Semver | None:
    """``vX.Y.Z`` as numbers, None when it is not one."""
    found = VERSION.fullmatch(tag)
    if found is None:
        return None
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


def check_major(root: Path, version: str, previous: str) -> None:
    """A shipped path deleted since ``previous`` needs a major bump (a minor one before 1.0).

    Raises:
        DkError: one was deleted and ``version`` is not such a bump.
    """
    rules = load_rules(root / RULES)
    out = git(
        root, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=D", f"{previous}..HEAD"
    )
    gone = [
        path
        for path in filter(None, out.split("\0"))
        if matches(path, rules["shipped"]) and not matches(path, rules["template_owned"])
    ]
    if not gone:
        return
    (major, minor, _), (was_major, was_minor, _) = semver(version), semver(previous)
    breaking = major > was_major or (was_major == 0 and minor > was_minor)
    if not breaking:
        more = f" and {len(gone) - SHOWN} more" if len(gone) > SHOWN else ""
        need = f"v{was_major + 1}.0.0" if was_major else f"v0.{was_minor + 1}.0"
        msg = (
            f"{', '.join(gone[:SHOWN])}{more} shipped in {previous} and is gone: consumers break, "
            f"so release a major ({need} or later), not {version}"
        )
        raise DkError(msg)


def self_pin_pr(root: Path, repo: str, version: str, head: str, *, dry_run: bool) -> int:
    """Pass 1: repin every self-pin to HEAD with ``# version`` in a PR, then come back to main."""
    branch = selfpins.branch_name(version)
    print(f"self-pins: point them at {head[:12]} (# {version}) in a PR, then run this again")
    if dry_run:
        print(f"dry run: would push {branch} and open its PR; nothing written")
        return 0
    git(root, "switch", "--quiet", "--create", branch)
    try:
        for path in selfpins.find(root, repo):
            path.write_text(selfpins.repinned(path.read_text(), repo, head, version))
        message = f"chore: self-pins point at {version}'s feature commit"
        git(root, "commit", "--quiet", "--all", "--message", message)
        git(root, "push", "--quiet", "--set-upstream", "origin", branch)
        body = (
            f"Points every self-pin at {head} for {version}. Squash-merge it, then run the "
            "release again: it tags the merge."
        )
        url = gh(
            root, "pr", "create", "--base", "main", "--head", branch,
            "--title", f"chore: self-pins for {version}", "--body", body,
        )  # fmt: skip
    finally:
        git(root, "switch", "--quiet", "main")
    print(f"opened {url.strip()}")
    return 0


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


def fixed_friction(root: Path, template: str, previous: str | None) -> list[int]:
    """``template``'s friction issues closed since ``previous`` was tagged (all closed without it).

    Raises:
        DkError: gh failed or answered with an unexpected shape.
    """
    since = None
    query = ["--state", "closed", "--limit", "1000"]
    if previous is not None:
        stamp = git(
            root, "for-each-ref", "--format=%(creatordate:iso-strict)", f"refs/tags/{previous}"
        )
        since = datetime.fromisoformat(stamp.strip())
        query += ["--search", f"closed:>={since.date().isoformat()}"]
    out = gh(
        root, "issue", "list", "-R", template, "--label", LABEL, *query,
        "--json", "number,closedAt",
    )  # fmt: skip
    issues = json.loads(out or "[]")
    if not isinstance(issues, list):
        msg = f"gh issue list: unexpected output {out.strip()[:80]!r}"
        raise DkError(msg)
    return sorted(
        int(issue["number"])
        for issue in issues
        if isinstance(issue, dict)
        and (since is None or datetime.fromisoformat(str(issue["closedAt"])) >= since)
    )


def announce(root: Path, version: str, previous: str | None) -> None:
    """Comment on the friction issues this release fixed, when the repo is template-core.

    Raises:
        DkError: gh failed; the tag is pushed already, and the message says so.
    """
    try:
        name = gh(root, "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner")
        template = name.strip()
        if template.rpartition("/")[2] != TEMPLATE:
            return
        fixed = fixed_friction(root, template, previous)
        for number in fixed:
            text = f"fixed in {version}: take it with `make update`"
            gh(root, "issue", "comment", str(number), "-R", template, "--body", text)
    except DkError as error:
        msg = f"pushed {version}, but commenting on friction issues failed: {error}"
        raise DkError(msg) from None
    listed = ", ".join(f"#{number}" for number in fixed) or "none"
    print(f"friction issues fixed in {version}: {listed}")


def tag(root: Path, version: str, *, dry_run: bool) -> int:
    semver(version)
    head = check_main(root)
    check_ci(root, head)
    previous = newest_tag(root)
    check_newer(version, previous)
    changed = shipped_changes(root, previous) if previous is not None else []
    if previous is not None:
        check_major(root, version, previous)
    check_pyproject(root, version)
    repo = selfpins.slug(root)
    pins = selfpins.find(root, repo) if repo else {}
    if repo and pins and not selfpins.pinned_for(root, version, head, pins):
        return self_pin_pr(root, repo, version, head, dry_run=dry_run)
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
    announce(root, version, previous)
    return 0
