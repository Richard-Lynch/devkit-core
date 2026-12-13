"""Changelog fragments: each PR adds one, one release PR collects them (template-core#117).

A PR that changes what consumers receive adds a fragment, so two PRs never edit the same
CHANGELOG lines and merge in either order without a conflict:

    <stack>/changelog.d/<slug>.<type>.md   type: breaking|added|changed|deprecated|removed|fixed|
                                           security; the body is the bullet's text
    <stack>/changelog.d/<slug>.notes.md    optional plain-language notes for the release

`<stack>` is `python/` (the root with `--layout flat`). The directory's other files (README.md,
.gitkeep) are left alone, and its presence turns the fragment flow on: a repo without it is not
checked.

    dk release fragment TYPE TEXT [--slug S]   write one (slug: the branch's last part)
    dk release prepare [--notes F] [--dry-run] collect them into the next release (file work only)
    dk release pr [--lock CMD] [--notes F] [--dry-run]   the release PR, on the host
    dk release check-fragments [--base REF] [--no-changelog]   the PR gate

`prepare` bumps the newest `v*` tag by the strongest fragment (breaking or removed: major, a minor
while 0.x; added or deprecated: minor; else patch), writes `## [X.Y.Z] - DATE` into the CHANGELOG
(the stack's, else the root's) above the newest section, grouped Breaking, then Keep a Changelog's
order, each bullet ending with the PR that added its fragment (`(#N)` at the end of the subject of
the commit that added the file, as a squash merge writes it). Notes go under `## X.Y.Z (DATE)` in
the notes file: `--notes`, else `<stack>/docs/release-notes.md` when it exists. It deletes the
fragments and sets `[project].version`. It refuses while `[project].version` is ahead of the newest
tag (a prepared release is not tagged yet).

`pr` rebuilds `release/next` from `origin/main` every time (never a rebase), prepares, runs the
lock refresh (`--lock`, e.g. `uv lock --directory python`), commits, force-pushes and opens or
updates the one release PR, then switches back. `--dry-run` reads origin/main and writes nothing.

`check-fragments`, outside a `release/*` branch, fails when `[project].version` or a CHANGELOG
version heading changed against the base, and when a shipped path changed without a typed
fragment, unless the PR is labelled `no-changelog` (or `--no-changelog`). Shipped is
`.github/release-rules.json`'s `shipped` less `template_owned` when the file exists, else the
stack's `src/**` and `pyproject.toml`; a pyproject.toml counts only when its `[project]` table
(less `version`) changed. In CI it reads the pull request from `GITHUB_EVENT_PATH` (branch, base
SHA, labels). A detached checkout with no event (a workflow that runs dk inside a devcontainer,
which does not see the runner's event file) asks GitHub through `gh` for the open pull request
whose head is HEAD, or HEAD's second parent when HEAD is the merge commit Actions checks out.
Locally the base is the merge-base with origin/main.
"""

import json
import os
import re
import shlex
import subprocess
import time
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from devkit_core import release, selfpins
from devkit_core.classify import RULES, git, load_rules, matches
from devkit_core.facts import DkError, Layout
from devkit_core.python import release as python_release

FRAGMENTS = "changelog.d"
KEPT = frozenset({"README.md", ".gitkeep"})
GROUPS = {
    "breaking": "Breaking",
    "added": "Added",
    "changed": "Changed",
    "deprecated": "Deprecated",
    "removed": "Removed",
    "fixed": "Fixed",
    "security": "Security",
}
NOTES = "notes"
MAJOR = frozenset({"breaking", "removed"})
MINOR = frozenset({"added", "deprecated"})
NAME = re.compile(rf"([A-Za-z0-9][A-Za-z0-9_-]*)\.({'|'.join([*GROUPS, NOTES])})\.md")
PR = re.compile(r"\(#(\d+)\)\s*$")
HEADING = re.compile(r"^## \[([^\]]+)\]", re.MULTILINE)
BRANCH = "release/next"
SETTLE_TRIES = 5  # asks for the release PR after a push, while GitHub catches up
SETTLE_SECONDS = 2.0
LABEL = "no-changelog"
# What the gate reads of each pull request in `gh api .../commits/<sha>/pulls`, one per line.
PULL_FIELDS = (
    ".[] | {number, state, labels: [.labels[] | {name}],"
    " head: {ref: .head.ref, sha: .head.sha, repo: {full_name: .head.repo.full_name}},"
    " base: {sha: .base.sha, repo: {full_name: .base.repo.full_name}}}"
)
SHOWN = 3


class Tree:
    """The repo's files: the working tree, or those of commit ``rev``."""

    def __init__(self, root: Path, rev: str | None = None) -> None:
        self.root = root
        self.rev = rev

    def read(self, rel: str) -> str | None:
        if self.rev is None:
            path = self.root / rel
            return path.read_text() if path.is_file() else None
        try:
            git(self.root, "cat-file", "-e", f"{self.rev}:{rel}")
        except DkError:
            return None
        return git(self.root, "show", f"{self.rev}:{rel}")

    def names(self, rel_dir: str) -> list[str] | None:
        """The file names in ``rel_dir``, or None when it has none (git keeps no empty dir)."""
        if self.rev is None:
            path = self.root / rel_dir
            names = (
                sorted(p.name for p in path.iterdir() if p.is_file() or p.is_symlink())
                if path.is_dir()
                else []
            )
        else:
            out = git(self.root, "ls-tree", "--name-only", "-z", self.rev, f"{rel_dir}/")
            names = sorted(basename(n) for n in filter(None, out.split("\0")))
        return names or None

    def check_regular(self, rel: str) -> None:
        """``rel`` is a regular file at its own path: no symlink, and none on the way to it.

        Raises:
            DkError: it is a symlink, or resolves elsewhere (a PR could point it at a host file).
        """
        if self.rev is None:
            path = self.root / rel
            linked = path.is_symlink() or path.resolve() != self.root.resolve() / rel
        else:
            linked = git(self.root, "ls-tree", self.rev, "--", rel).startswith("120000 ")
        if linked:
            msg = f"{rel} is a symlink (or under one): dk only reads and writes regular files here"
            raise DkError(msg)


def basename(rel: str) -> str:
    return rel.rsplit("/", 1)[-1]


@dataclass(frozen=True)
class Fragment:
    rel: str  # from the repo root
    slug: str
    kind: str  # a GROUPS key, or NOTES
    body: str
    pr: int | None = None


@dataclass(frozen=True)
class Plan:
    version: str
    section: str  # the CHANGELOG section, heading included
    notes: str  # the notes section, or "" without notes fragments
    fragments: tuple[Fragment, ...]


def stack_rel(layout: Layout, *parts: str) -> str:
    return layout.rel(layout.stack.joinpath(*parts))


def parse(rel: str, text: str) -> Fragment:
    """A fragment from its path and text.

    Raises:
        DkError: the name is not ``<slug>.<type>.md`` or the body is empty.
    """
    name = basename(rel)
    found = NAME.fullmatch(name)
    if found is None:
        kinds = "|".join([*GROUPS, NOTES])
        msg = f"{rel}: a fragment is named <slug>.<type>.md, type one of {kinds}"
        raise DkError(msg)
    if not text.strip():
        msg = f"{rel}: empty fragment: write what changed for a consumer"
        raise DkError(msg)
    return Fragment(rel, found.group(1), found.group(2), text.strip())


def collect(layout: Layout, tree: Tree) -> list[Fragment] | None:
    """Every fragment in the stack's changelog.d/, or None when the directory does not exist.

    Raises:
        DkError: a misnamed, empty or symlinked fragment.
    """
    rel_dir = stack_rel(layout, FRAGMENTS)
    names = tree.names(rel_dir)
    if names is None:
        return None
    out: list[Fragment] = []
    for name in names:
        rel = f"{rel_dir}/{name}"
        tree.check_regular(rel)
        if name in KEPT:
            continue
        out.append(parse(rel, tree.read(rel) or ""))
    return out


def declarations(
    layout: Layout, version: release.Semver | None, tag: release.Semver | None
) -> list[tuple[str, str]]:
    """What declares public-API breaks since ``tag`` (`dk python api-check`): (source, text) pairs.

    Each unreleased fragment of a major type (breaking, removed): every fragment in the working
    tree is one since the last release, which deleted the ones before. And, on a 0.x release PR
    (``version`` above a 0.x ``tag``), the Breaking and Removed groups of the prepared version's
    CHANGELOG section: `prepare` moved the fragments there and bumped only the minor. A 1.x release
    bumps the major, which declares every break by itself.

    Raises:
        DkError: a misnamed, empty or symlinked fragment.
    """
    tree = Tree(layout.facts.root)
    found = [(f.rel, f.body) for f in collect(layout, tree) or [] if f.kind in MAJOR]
    if version is None or tag is None or tag[0] != 0 or version <= tag:
        return found
    path = python_release.changelog(layout)
    wanted = ".".join(map(str, version))
    try:
        section = python_release.notes(path.read_text() if path.is_file() else "", wanted)
    except DkError:
        return found
    titles = {GROUPS[kind] for kind in MAJOR}
    for group in re.split(r"^(?=### )", section, flags=re.MULTILINE):
        title, _, body = group.partition("\n")
        if title.removeprefix("### ").strip() in titles:
            found.append((f"{layout.rel(path)} [{wanted}] {title.strip()}", body))
    return found


def pr_number(root: Path, rev: str, rel: str) -> int | None:
    """The PR that added ``rel``: ``(#N)`` ending the subject of the commit that added it."""
    subjects = git(root, "log", "--diff-filter=A", "--format=%s", rev, "--", rel).splitlines()
    found = PR.search(subjects[0]) if subjects else None
    return int(found.group(1)) if found else None


def bump(previous: release.Semver, kinds: set[str]) -> release.Semver:
    """The next version after ``previous`` for fragments of ``kinds``.

    Breaking or removed is a major (a minor while 0.x), added or deprecated a minor, else a patch.
    """
    major, minor, patch = previous
    if kinds & MAJOR and major:
        return major + 1, 0, 0
    if kinds & (MAJOR | MINOR):
        return major, minor + 1, 0
    return major, minor, patch + 1


def bullet(fragment: Fragment) -> str:
    lines = fragment.body.splitlines()
    lines[0] = lines[0].removeprefix("- ")
    if fragment.pr is not None:
        lines[-1] += f" (#{fragment.pr})"
    return "\n".join([f"- {lines[0]}", *(f"  {line}" if line else "" for line in lines[1:])])


def render(version: str, date: str, fragments: list[Fragment]) -> str:
    parts = [f"## [{version}] - {date}"]
    for kind, title in GROUPS.items():
        bullets = [bullet(f) for f in fragments if f.kind == kind]
        if bullets:
            parts += [f"### {title}", "\n".join(bullets)]
    return "\n\n".join(parts) + "\n"


def render_notes(version: str, date: str, fragments: list[Fragment]) -> str:
    bodies = [f.body for f in fragments if f.kind == NOTES]
    return "\n\n".join([f"## {version} ({date})", *bodies]) + "\n" if bodies else ""


def insert(text: str, section: str, heading: str) -> str:
    """``text`` with ``section`` above its first line matching ``heading``, else at the end."""
    found = re.search(heading, text, re.MULTILINE)
    if found is None:
        return f"{text.rstrip()}\n\n{section}"
    return f"{text[: found.start()]}{section}\n{text[found.start() :]}"


def project_version(text: str, rel: str) -> str:
    """``[project].version`` of a pyproject.toml.

    Raises:
        DkError: not TOML, or no static version.
    """
    try:
        project = tomllib.loads(text).get("project", {})
    except tomllib.TOMLDecodeError as error:
        msg = f"{rel}: {error}"
        raise DkError(msg) from None
    found = project.get("version") if isinstance(project, dict) else None
    if not isinstance(found, str):
        msg = f"{rel}: no static [project].version to bump"
        raise DkError(msg)
    return found


def set_version(text: str, version: str, rel: str) -> str:
    """``text`` with ``[project].version`` set to ``version``, every other byte kept.

    Raises:
        DkError: no ``version = "..."`` line in ``[project]``.
    """
    table = re.search(r"^\[project\][^\n]*\n(.*?)(?=^\[|\Z)", text, re.MULTILINE | re.DOTALL)
    line = re.search(r'^version\s*=\s*"[^"]*"', table.group(1), re.MULTILINE) if table else None
    if table is None or line is None:
        msg = f'{rel}: no `version = "..."` line in [project] to set'
        raise DkError(msg)
    start = table.start(1) + line.start()
    return f'{text[:start]}version = "{version}"{text[table.start(1) + line.end() :]}'


def notes_path(layout: Layout, given: Path | None) -> str:
    if given is not None:
        return layout.rel(given.resolve())
    return stack_rel(layout, "docs", "release-notes.md")


def plan(layout: Layout, tree: Tree, notes: Path | None, date: str) -> Plan:
    """The next release from the fragments in ``tree``.

    Raises:
        DkError: no fragments, notes with nowhere to go, or a release prepared and not tagged.
    """
    root = layout.facts.root
    fragments = collect(layout, tree)
    if not fragments or not any(f.kind != NOTES for f in fragments):
        rel_dir = stack_rel(layout, FRAGMENTS)
        msg = f"no change fragments in {rel_dir}/: nothing to release"
        raise DkError(msg)
    rev = tree.rev or "HEAD"
    fragments = sorted(
        (Fragment(f.rel, f.slug, f.kind, f.body, pr_number(root, rev, f.rel)) for f in fragments),
        key=lambda f: (f.pr is None, f.pr or 0, f.slug),
    )
    pyproject = stack_rel(layout, "pyproject.toml")
    current = project_version(tree.read(pyproject) or "", pyproject)
    tag = release.newest_tag(root)
    if tag is None:
        version = current  # the first release ships the version as it stands
    else:
        if release.semver(f"v{current}") > release.semver(tag):
            msg = (
                f"{pyproject} is at {current}, ahead of the newest tag {tag}: tag the release "
                "prepared already (`make release`) before preparing another"
            )
            raise DkError(msg)
        kinds = {f.kind for f in fragments}
        version = "{}.{}.{}".format(*bump(release.semver(tag), kinds))
    section = render(version, date, fragments)
    notes_section = render_notes(version, date, fragments)
    if notes_section and tree.read(notes_path(layout, notes)) is None:
        msg = (
            f"notes fragments, but no {notes_path(layout, notes)} to put them in: create it, "
            "or pass --notes FILE"
        )
        raise DkError(msg)
    return Plan(version, section, notes_section, tuple(fragments))


def today() -> str:
    return datetime.now(UTC).date().isoformat()


def apply(layout: Layout, steps: Plan, notes: Path | None) -> None:
    """Write the plan into the working tree.

    Raises:
        DkError: the CHANGELOG has the version already, pyproject.toml cannot be set, or a file
            it writes is a symlink.
    """
    root = layout.facts.root
    changelog = python_release.changelog(layout)
    pyproject = layout.stack / "pyproject.toml"
    written = [changelog, pyproject] + ([root / notes_path(layout, notes)] if steps.notes else [])
    for path in written:
        Tree(root).check_regular(layout.rel(path))
    text = changelog.read_text() if changelog.is_file() else "# Changelog\n"
    if steps.version in HEADING.findall(text):
        msg = f"{layout.rel(changelog)} has a [{steps.version}] section already"
        raise DkError(msg)
    bumped = set_version(pyproject.read_text(), steps.version, layout.rel(pyproject))
    changelog.write_text(insert(text, steps.section, r"^## \["))
    pyproject.write_text(bumped)
    if steps.notes:
        path = root / notes_path(layout, notes)
        path.write_text(insert(path.read_text(), steps.notes, r"^## "))
    for fragment in steps.fragments:
        (root / fragment.rel).unlink()


def show(steps: Plan) -> None:
    print(f"v{steps.version} from {len(steps.fragments)} fragment(s)\n")
    print(steps.section, end="")
    if steps.notes:
        print(f"\nNotes:\n\n{steps.notes}", end="")


def prepare(layout: Layout, notes: Path | None, *, dry_run: bool, date: str | None = None) -> int:
    steps = plan(layout, Tree(layout.facts.root), notes, date or today())
    show(steps)
    if dry_run:
        print("dry run: nothing written")
        return 0
    apply(layout, steps, notes)
    return 0


def branch_slug(root: Path) -> str:
    branch = git(root, "branch", "--show-current").strip().rsplit("/", 1)[-1]
    return re.sub(r"[^A-Za-z0-9_-]+", "-", branch).strip("-")


def fragment(layout: Layout, kind: str, text: str, slug: str | None) -> int:
    """Write ``<stack>/changelog.d/<slug>.<kind>.md``.

    Raises:
        DkError: no slug (a detached HEAD without --slug), the file exists, or the layout's
            Python directory does not (``python/`` in a repo with Python at the root).
    """
    if not layout.stack.is_dir():
        msg = f"no {layout.rel(layout.stack)}/ here: use --layout flat when Python is at the root"
        raise DkError(msg)
    slug = slug or branch_slug(layout.facts.root)
    if not slug:
        msg = "no branch to name the fragment after: pass --slug"
        raise DkError(msg)
    path = layout.stack / FRAGMENTS / f"{slug}.{kind}.md"
    parse(layout.rel(path), text)
    if path.exists():
        msg = f"{layout.rel(path)} exists: edit it, or pass another --slug"
        raise DkError(msg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.strip() + "\n")
    print(f"wrote {layout.rel(path)}")
    return 0


# --- the release PR (host) ---------------------------------------------------------------------


def body(steps: Plan) -> str:
    notes = f"\n\nRelease notes:\n\n{steps.notes}" if steps.notes else ""
    return (
        f"Releases v{steps.version}: rebuilt from origin/main by `dk release pr` (`make "
        f"release-pr`), which overwrites this branch on its next run. Squash-merge it to release."
        f"\n\n{steps.section}{notes}"
    )


def open_pr(root: Path, head: str) -> tuple[str, str] | None:
    """(number, url) of this repo's open ``release/next`` PR, which must be at ``head``.

    `gh pr list --head` matches a fork's branch of the same name too: those are ignored, so a
    fork can never have its PR edited. GitHub may take a moment to see the push, so a PR at
    another commit is asked about again before giving up.

    Raises:
        DkError: our PR stays at another commit than the one just pushed.
    """
    ours: list[dict[str, object]] = []
    for attempt in range(SETTLE_TRIES):
        out = release.gh(
            root, "pr", "list", "--head", BRANCH, "--state", "open",
            "--json", "number,url,isCrossRepository,headRefOid",
        )  # fmt: skip
        found = json.loads(out or "[]")
        ours = [
            pr
            for pr in (found if isinstance(found, list) else [])
            if isinstance(pr, dict) and pr.get("isCrossRepository") is False
        ]
        if not ours:
            return None
        if ours[0].get("headRefOid") == head:
            return str(ours[0]["number"]), str(ours[0]["url"])
        if attempt + 1 < SETTLE_TRIES:
            time.sleep(SETTLE_SECONDS)
    msg = (
        f"the open {BRANCH} PR #{ours[0]['number']} is at {str(ours[0].get('headRefOid'))[:12]}, "
        f"not {head[:12]} just pushed: did someone else push {BRANCH}? Rerun `make release-pr`"
    )
    raise DkError(msg)


def publish(root: Path, steps: Plan) -> str:
    """Push ``release/next`` and open or update its PR; returns the PR's URL."""
    git(root, "push", "--quiet", "--force", "origin", BRANCH)
    head = git(root, "rev-parse", "HEAD").strip()
    title = f"chore: release v{steps.version}"
    found = open_pr(root, head)
    if found is not None:
        number, url = found
        release.gh(root, "pr", "edit", number, "--title", title, "--body", body(steps))
        return url
    return release.gh(
        root, "pr", "create", "--base", "main", "--head", BRANCH,
        "--title", title, "--body", body(steps),
    ).strip()  # fmt: skip


def run_lock(root: Path, lock: str) -> None:
    """Run the stack's lock refresh, so the lockfile records the new version.

    Raises:
        DkError: it failed.
    """
    result = subprocess.run(shlex.split(lock), cwd=root, check=False)
    if result.returncode != 0:
        msg = f"the lock refresh `{lock}` failed (exit {result.returncode})"
        raise DkError(msg)


def pr(layout: Layout, lock: str | None, notes: Path | None, *, dry_run: bool) -> int:
    """Rebuild ``release/next`` from origin/main, prepare it, and open or update its PR.

    Raises:
        DkError: a dirty tree, nothing to release, or git/gh failed (the checkout is restored).
    """
    root = layout.facts.root
    if git(root, "status", "--porcelain").strip():
        msg = "the tree is not clean: commit or stash first (`git status`)"
        raise DkError(msg)
    git(root, "fetch", "--quiet", "--tags", "origin", "main")
    if dry_run:
        steps = plan(layout, Tree(root, "origin/main"), notes, today())
        show(steps)
        print(f"dry run: would rebuild {BRANCH} from origin/main and open its PR; nothing written")
        return 0
    start = git(root, "branch", "--show-current").strip() or git(root, "rev-parse", "HEAD").strip()
    git(root, "switch", "--quiet", "--force-create", BRANCH, "origin/main")
    try:
        steps = plan(layout, Tree(root), notes, today())
        show(steps)
        apply(layout, steps, notes)
        if lock:
            run_lock(root, lock)
        git(root, "add", "--all")
        git(root, "commit", "--quiet", "--message", f"chore: release v{steps.version}")
        url = publish(root, steps)
    except Exception:
        git(root, "reset", "--quiet", "--hard")  # the tree was clean: only our edits go
        git(root, "clean", "--quiet", "-d", "--force")
        raise
    finally:
        git(root, "checkout", "--quiet", start)
    print(f"release PR: {url}")
    return 0


# --- the PR gate ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pull:
    """What the gate needs about the change under test."""

    branch: str
    base: str | None  # a SHA from the event, or None (local: the merge-base with origin/main)
    labels: frozenset[str]
    is_pr: bool
    fork: bool = False  # its head is in another repository: its branch name exempts nothing


def field(data: object, *keys: str) -> object:
    """``data[k1][k2]...`` of parsed JSON, None where a level is missing or not an object."""
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def from_api(pull: object) -> Pull:
    """A pull request as the event and the REST API both describe it.

    A head whose repository is not the base's (a fork, or one GitHub no longer names) is a fork.
    """
    head_repo = field(pull, "head", "repo", "full_name")
    fork = head_repo is None or head_repo != field(pull, "base", "repo", "full_name")
    labels = field(pull, "labels")
    names = (
        frozenset(str(field(label, "name")) for label in labels or [])
        if isinstance(labels, list)
        else frozenset()
    )
    branch, base = field(pull, "head", "ref"), field(pull, "base", "sha")
    return Pull(str(branch), str(base), names, is_pr=True, fork=fork)


def event(root: Path) -> Pull | None:
    """The pull request from ``GITHUB_EVENT_PATH`` (None outside Actions)."""
    env = os.environ  # ruff: ignore[banned-api] CI's own variables; dk has no Settings
    path = env.get("GITHUB_EVENT_PATH")
    if not path:
        return None
    try:
        loaded = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as error:
        msg = f"GITHUB_EVENT_PATH: {error}"
        raise DkError(msg) from None
    pull = loaded.get("pull_request") if isinstance(loaded, dict) else None
    if not isinstance(pull, dict):
        return Pull(git(root, "branch", "--show-current").strip(), None, frozenset(), is_pr=False)
    return from_api(pull)


def open_pulls(root: Path, repo: str, sha: str) -> list[object]:
    """The open pull requests whose head is ``sha`` (every page of GitHub's answer)."""
    out = release.gh(
        root, "api", "--paginate", f"repos/{repo}/commits/{sha}/pulls", "--jq", PULL_FIELDS
    )
    pulls = [json.loads(line) for line in out.splitlines() if line.strip()]
    return [p for p in pulls if field(p, "state") == "open" and field(p, "head", "sha") == sha]


def lookup(root: Path) -> Pull | None:
    """The open pull request this detached checkout is, through ``gh``.

    HEAD itself is asked first; when no pull request heads it and it is a merge commit (Actions
    checks out a pull request's merge with its base), its second parent is. Two pull requests from
    one head are told apart by the base the merge was made with, else refused. Found none: in CI
    (`CI`, which devcontainer jobs forward) a merge commit on no branch is a pull request's
    checkout, so that fails closed; a commit on a branch (a push, a merge commit's too) is not a
    pull request. Outside CI the local rules apply (None, as when origin is not on GitHub). In CI a
    shallow clone is refused: it hides a merge commit's parents.

    Raises:
        DkError: gh failed, the pull request is ambiguous, CI's merge commit has none, or CI's
            clone is shallow.
    """
    ci = bool(os.environ.get("CI"))  # ruff: ignore[banned-api] CI's own variable; dk has no Settings
    if ci and git(root, "rev-parse", "--is-shallow-repository").strip() == "true":
        msg = (
            "a shallow checkout hides whether HEAD is a pull request's merge commit: check out "
            "with fetch-depth: 0"
        )
        raise DkError(msg)
    repo = selfpins.slug(root)
    if repo is None:
        return None
    commit, *parents = git(root, "rev-list", "--parents", "-n1", "HEAD").split()
    found = open_pulls(root, repo, commit)
    if not found and parents[1:]:
        found = open_pulls(root, repo, parents[1])
        if len(found) > 1:  # two pull requests from one head: the one this merge was made with
            found = [p for p in found if field(p, "base", "sha") == parents[0]] or found
    if len(found) > 1:
        numbers = ", ".join(f"#{field(p, 'number')}" for p in found)
        msg = f"pull requests {numbers} share this head: run the gate on one (close the others)"
        raise DkError(msg)
    if found:
        return from_api(found[0])
    if not ci:
        return None
    if parents[1:] and not git(root, "branch", "--remotes", "--contains", commit).strip():
        msg = (
            f"HEAD ({commit[:12]}) is a merge commit in CI, as a pull request's checkout is, but "
            f"no open pull request heads it or {parents[1][:12]}: rerun once GitHub has the "
            "pull request"
        )
        raise DkError(msg)
    return Pull("", None, frozenset(), is_pr=False)


def resolve_base(root: Path, given: str | None, pull: Pull | None) -> str:
    """The commit to compare with: the merge-base of HEAD with the base.

    Raises:
        DkError: the base is not in this clone.
    """
    ref = given or (pull.base if pull and pull.base else "origin/main")
    try:
        git(root, "cat-file", "-e", f"{ref}^{{commit}}")
    except DkError:
        if pull is None or pull.base is None:
            msg = f"no {ref} to compare with: `git fetch origin main`, or pass --base REF"
            raise DkError(msg) from None
        git(root, "fetch", "--quiet", "--depth=1", "origin", ref)  # a shallow CI checkout
    try:
        return git(root, "merge-base", ref, "HEAD").strip()
    except DkError:
        return ref  # shallow: the base itself; the PR checkout is its merge with it


def changed(root: Path, base: str) -> list[str]:
    """Paths that differ between ``base`` and the working tree, untracked ones included."""
    tracked = git(root, "diff", "--name-only", "-z", "--no-renames", base).split("\0")
    untracked = git(root, "ls-files", "-z", "--others", "--exclude-standard").split("\0")
    return sorted(set(filter(None, tracked + untracked)))


def shipped_globs(layout: Layout) -> tuple[list[str], list[str]]:
    """(shipped, template-owned) globs: the release rules' when present, else the stack's."""
    root = layout.facts.root
    if (root / RULES).is_file():
        rules = load_rules(root / RULES)
        return rules["shipped"], rules["template_owned"]
    return [stack_rel(layout, "src", "**"), stack_rel(layout, "pyproject.toml")], []


def project_of(text: str | None) -> dict[str, object]:
    """A pyproject.toml's ``[project]`` table ({} when absent, or the file is not TOML)."""
    try:
        project = tomllib.loads(text or "").get("project", {})
    except tomllib.TOMLDecodeError:
        return {}
    return dict(project) if isinstance(project, dict) else {}


def ships(path: str, base: Tree, now: Tree) -> bool:
    """A shipped pyproject.toml changes what consumers get only through ``[project]``."""
    if basename(path) != "pyproject.toml":
        return True
    before, after = project_of(base.read(path)), project_of(now.read(path))
    return {**before, "version": None} != {**after, "version": None}


def version_problems(layout: Layout, base: Tree, now: Tree) -> list[str]:
    problems: list[str] = []
    pyproject = stack_rel(layout, "pyproject.toml")
    before = project_of(base.read(pyproject)).get("version")
    after = project_of(now.read(pyproject)).get("version")
    if before != after:
        problems.append(
            f"{pyproject}: [project].version changed ({before} -> {after}) outside a release/* "
            "branch: drop it; `make release-pr` bumps it from the fragments"
        )
    changelog = layout.rel(python_release.changelog(layout))
    added = set(HEADING.findall(now.read(changelog) or "")) - set(
        HEADING.findall(base.read(changelog) or "")
    )
    added.discard("Unreleased")
    if added:
        problems.append(
            f"{changelog}: new section(s) {', '.join(sorted(added))} outside a release/* branch: "
            "drop them and add a fragment (`dk release fragment TYPE TEXT`); `make release-pr` "
            "writes the section"
        )
    return problems


def fragment_problem(layout: Layout, paths: list[str], base: Tree, now: Tree) -> str | None:
    shipped, owned = shipped_globs(layout)
    touched = [
        p for p in paths if matches(p, shipped) and not matches(p, owned) and ships(p, base, now)
    ]
    rel_dir = stack_rel(layout, FRAGMENTS)
    typed = [
        p
        for p in paths
        if p.startswith(f"{rel_dir}/")
        and (layout.facts.root / p).is_file()
        and basename(p) not in KEPT
        and parse(p, now.read(p) or "").kind != NOTES
    ]
    if not touched or typed:
        return None
    more = f" and {len(touched) - SHOWN} more" if len(touched) > SHOWN else ""
    return (
        f"shipped paths changed ({', '.join(touched[:SHOWN])}{more}) without a fragment in "
        f"{rel_dir}/: add one (`dk release fragment TYPE TEXT`), or label the PR {LABEL} when "
        "consumers see no change"
    )


def check(layout: Layout, base_ref: str | None, *, no_changelog: bool) -> int:
    """Fail on a version or CHANGELOG edit outside release/*, or a shipped change unannounced.

    Raises:
        DkError: one of those, or a misnamed or empty fragment.
    """
    root = layout.facts.root
    now = Tree(root)
    rel_dir = stack_rel(layout, FRAGMENTS)
    if collect(layout, now) is None:
        print(f"no {rel_dir}/: changelog fragments are not in use here")
        return 0
    pull = event(root)
    if pull is None and not git(root, "branch", "--show-current").strip():
        pull = lookup(root)  # detached with no event: CI inside a devcontainer
    if pull is not None and not pull.is_pr:
        print("not a pull request: nothing to check")
        return 0
    branch = pull.branch if pull else git(root, "branch", "--show-current").strip()
    if branch.startswith("release/") and not (pull is not None and pull.fork):
        print(f"{branch}: a release branch may set the version and the CHANGELOG")
        return 0
    base = Tree(root, resolve_base(root, base_ref, pull))
    problems = version_problems(layout, base, now)
    skip = no_changelog or (pull is not None and LABEL in pull.labels)
    missing = None if skip else fragment_problem(layout, changed(root, str(base.rev)), base, now)
    if missing:
        problems.append(missing)
    if problems:
        raise DkError("\n".join(problems))
    print(f"changelog fragments: ok against {str(base.rev)[:12]}")
    return 0
