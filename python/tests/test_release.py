"""`dk release tag`: tags only a clean pushed green main with a newer version and a shipped change.

Real git (a clone of a bare origin in tmp_path); gh stubbed at its edge (`release.gh`).
"""

import json
import subprocess
from pathlib import Path

import pytest

from devkit_core import release, selfpins
from devkit_core.cli import main
from devkit_core.facts import DkError
from tests.conftest import git, write

RULES = {
    "template_owned": [".github/workflows/ci.yml", "Makefile"],
    "shipped": ["src/**", ".github/workflows/**", "pyproject.toml"],
    "pin_files": [],
    "pin_line": "^$",
}
GREEN = [{"workflowName": "ci", "status": "completed", "conclusion": "success"}]


def pyproject(version: str) -> str:
    return f'[project]\nname = "x"\nversion = "{version}"\n'


def publish(work: Path, message: str) -> None:
    git(work, "add", "-A")
    git(work, "commit", "--quiet", "-m", message)
    git(work, "push", "--quiet", "origin", "main")


def stub_gh(monkeypatch: pytest.MonkeyPatch, runs: object) -> list[tuple[str, ...]]:
    """`gh run list` answers ``runs`` (as JSON); returns the calls."""
    calls: list[tuple[str, ...]] = []

    def gh(_root: Path, *args: str) -> str:
        calls.append(args)
        return json.dumps(runs)

    monkeypatch.setattr(release, "gh", gh)
    return calls


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A clone of a repo released as v1.0.0, one shipped change ahead, pushed; CI green."""
    for var in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{var}_NAME", "t")
        monkeypatch.setenv(f"{var}_EMAIL", "t@example.com")
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--quiet", "--bare", "--initial-branch=main", str(origin))
    clone = tmp_path / "work"
    git(tmp_path, "clone", "--quiet", str(origin), str(clone))
    git(clone, "symbolic-ref", "HEAD", "refs/heads/main")
    write(clone / ".github" / "release-rules.json", json.dumps(RULES))
    write(clone / "src" / "pkg" / "a.py", "x = 1\n")
    write(clone / "pyproject.toml", pyproject("1.0.0"))
    write(clone / "README.md", "# x\n")
    publish(clone, "v1")
    git(clone, "tag", "v1.0.0")
    git(clone, "push", "--quiet", "origin", "v1.0.0")
    write(clone / "src" / "pkg" / "a.py", "x = 2\n")
    write(clone / "pyproject.toml", pyproject("1.1.0"))
    publish(clone, "change")
    stub_gh(monkeypatch, GREEN)
    return clone


def remote_tags(work: Path) -> set[str]:
    refs = git(work, "ls-remote", "--tags", "--refs", "origin").split()[1::2]
    return {ref.removeprefix("refs/tags/") for ref in refs}


def dk_tag(work: Path, *argv: str) -> int:
    return main(["release", "tag", "--root", str(work), *argv])


def test_dry_run_checks_everything_and_writes_nothing(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert dk_tag(work, "v1.1.0", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "2 shipped change(s) since v1.0.0" in out
    assert "  src/pkg/a.py\n" in out
    assert "dry run: would tag v1.1.0" in out
    assert "  pyproject.toml\n" in out
    assert remote_tags(work) == {"v1.0.0"}
    assert git(work, "tag", "--list") == "v1.0.0\n"


def test_tags_head_annotated_and_pushes(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_gh(monkeypatch, GREEN)
    assert dk_tag(work, "v1.1.0") == 0
    assert "pushed v1.1.0" in capsys.readouterr().out
    assert remote_tags(work) == {"v1.0.0", "v1.1.0"}
    head = git(work, "rev-parse", "HEAD").strip()
    assert git(work, "rev-parse", "v1.1.0^{commit}").strip() == head
    assert git(work, "cat-file", "-t", "v1.1.0").strip() == "tag"
    assert git(work, "tag", "--list", "--format=%(contents:subject)", "v1.1.0") == "v1.1.0\n"
    assert calls == [
        ("run", "list", "--commit", head, "--json", "status,conclusion,workflowName"),
        ("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"),
    ]


def test_the_first_release_needs_no_shipped_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for var in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{var}_NAME", "t")
        monkeypatch.setenv(f"{var}_EMAIL", "t@example.com")
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--quiet", "--bare", "--initial-branch=main", str(origin))
    clone = tmp_path / "work"
    git(tmp_path, "clone", "--quiet", str(origin), str(clone))
    git(clone, "symbolic-ref", "HEAD", "refs/heads/main")
    write(clone / "README.md", "# no rules, no pyproject\n")
    publish(clone, "first")
    stub_gh(monkeypatch, GREEN)
    assert dk_tag(clone, "v0.1.0") == 0
    assert "first release" in capsys.readouterr().out
    assert remote_tags(clone) == {"v0.1.0"}


def refused(work: Path, capsys: pytest.CaptureFixture[str], version: str = "v1.1.0") -> str:
    """Release ``version``: it must fail, tag nothing, and say why in one line."""
    tags = git(work, "tag", "--list")
    assert dk_tag(work, version) == 1
    err = capsys.readouterr().err
    assert err.startswith("dk: ")
    assert err.count("\n") == 1
    assert remote_tags(work) == {"v1.0.0"}
    assert git(work, "tag", "--list") == tags
    return err


# 1. on a clean main at origin/main


def test_refuses_another_branch(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(work, "switch", "--quiet", "--create", "topic")
    assert (
        refused(work, capsys) == "dk: on topic, not main: release from main (`git switch main`)\n"
    )


def test_refuses_a_detached_head(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(work, "switch", "--quiet", "--detach", "HEAD")
    assert "on a detached HEAD, not main" in refused(work, capsys)


def test_refuses_a_dirty_tree(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(work / "untracked.txt", "x\n")
    assert refused(work, capsys) == (
        "dk: the tree is not clean: commit or stash first (`git status`)\n"
    )


def test_refuses_an_unpushed_main(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(work / "src" / "pkg" / "a.py", "x = 3\n")
    git(work, "commit", "--quiet", "-am", "local")
    assert refused(work, capsys) == "dk: main is not at origin/main: pull or push first\n"


def test_refuses_a_main_behind_origin(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(work, "reset", "--quiet", "--hard", "HEAD~1")
    assert refused(work, capsys) == "dk: main is not at origin/main: pull or push first\n"


# 2. CI green on HEAD


@pytest.mark.parametrize(
    ("runs", "why"),
    [
        ([], "no CI run on {sha} yet: wait for CI on main, then retry"),
        (
            [*GREEN, {"workflowName": "e2e", "status": "completed", "conclusion": "failure"}],
            "CI on {sha} is not green: e2e (failure)",
        ),
        (
            [{"workflowName": "ci", "status": "in_progress", "conclusion": ""}],
            "CI on {sha} is not green: ci (in_progress)",
        ),
        (
            [{"workflowName": f"w{n}", "status": "queued", "conclusion": ""} for n in range(5)],
            "CI on {sha} is not green: w0 (queued), w1 (queued), w2 (queued) and 2 more",
        ),
        (["x"], "gh run list: unexpected output '[\"x\"]'"),
    ],
)
def test_refuses_unless_every_ci_run_succeeded(
    work: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    runs: object,
    why: str,
) -> None:
    stub_gh(monkeypatch, runs)
    sha = git(work, "rev-parse", "HEAD").strip()[:12]
    assert refused(work, capsys) == f"dk: {why.format(sha=sha)}\n"


def test_gh_reports_its_failure_in_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, "", "not logged in\n")

    monkeypatch.setattr(release.subprocess, "run", run)
    with pytest.raises(DkError, match=r"^gh run list: not logged in$"):
        release.gh(tmp_path, "run", "list")


def test_gh_missing_says_where_to_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(DkError, match="gh is not installed; release runs on the host"):
        release.gh(tmp_path, "run", "list")


def test_gh_returns_stdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, "[]\n", "")

    monkeypatch.setattr(release.subprocess, "run", run)
    assert release.gh(tmp_path, "run", "list") == "[]\n"


# 3. VERSION is vX.Y.Z and newer than the newest v* tag


@pytest.mark.parametrize(
    ("version", "why"),
    [
        ("1.1.0", "'1.1.0' is not vX.Y.Z, e.g. v1.2.0"),
        ("v1.1", "'v1.1' is not vX.Y.Z, e.g. v1.2.0"),
        ("v1.0.0", "v1.0.0 is not newer than the newest tag v1.0.0"),
        ("v0.9.9", "v0.9.9 is not newer than the newest tag v1.0.0"),
    ],
)
def test_refuses_a_bad_or_old_version(
    work: Path, capsys: pytest.CaptureFixture[str], version: str, why: str
) -> None:
    assert refused(work, capsys, version) == f"dk: {why}\n"


def test_newest_is_by_semver_not_by_name(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(work, "tag", "v1.10.0", "HEAD~1")
    git(work, "tag", "v1.9.0", "HEAD~1")
    git(work, "tag", "vnext", "HEAD~1")
    assert dk_tag(work, "v1.2.0", "--dry-run") == 1
    assert "v1.2.0 is not newer than the newest tag v1.10.0" in capsys.readouterr().err


# 4. something shipped changed since that tag


def test_refuses_when_nothing_shipped_changed(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(work, "tag", "v1.0.1")
    write(work / "README.md", "# y\n")
    write(work / "Makefile", "x:\n")
    write(work / ".github" / "workflows" / "ci.yml", "on: push\n")  # template-owned wins
    publish(work, "docs and template only")
    assert refused(work, capsys) == (
        "dk: nothing shipped changed since v1.0.1 (.github/release-rules.json `shipped`): "
        "nothing to release\n"
    )


def test_refuses_a_broken_rules_file(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (work / ".github" / "release-rules.json").unlink()
    publish(work, "no rules")
    assert "release-rules.json" in refused(work, capsys)


# the version in pyproject.toml


def test_refuses_a_pyproject_version_that_differs(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert refused(work, capsys, "v1.2.0") == (
        "dk: pyproject.toml: [project].version is '1.1.0', not '1.2.0': bump it\n"
    )


def test_the_stack_layout_pyproject_wins(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(work / "python" / "pyproject.toml", pyproject("1.0.5"))
    publish(work, "python stack")
    assert refused(work, capsys) == (
        "dk: python/pyproject.toml: [project].version is '1.0.5', not '1.1.0': bump it\n"
    )


def test_a_pyproject_without_a_version_is_not_checked(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(work / "pyproject.toml", "[tool.x]\ny = 1\n")
    publish(work, "no version")
    assert dk_tag(work, "v1.1.0", "--dry-run") == 0
    capsys.readouterr()


def test_refuses_a_pyproject_that_is_not_toml(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(work / "pyproject.toml", "[project\n")
    publish(work, "broken")
    assert refused(work, capsys).startswith("dk: pyproject.toml: ")


def stub_template_core(
    monkeypatch: pytest.MonkeyPatch, name: str, closed: object, *, fail: bool = False
) -> list[tuple[str, ...]]:
    """gh as template-core (``name``) with the ``closed`` friction issues; returns the calls."""
    calls: list[tuple[str, ...]] = []

    def gh(_root: Path, *args: str) -> str:
        calls.append(args)
        if args[:2] == ("run", "list"):
            return json.dumps(GREEN)
        if args[:2] == ("repo", "view"):
            return f"{name}\n"
        if args[:2] == ("issue", "list"):
            return json.dumps(closed)
        if fail:
            msg = "gh issue comment: HTTP 403"
            raise DkError(msg)
        return ""

    monkeypatch.setattr(release, "gh", gh)
    return calls


CLOSED = [
    {"number": 3, "closedAt": "2000-01-01T00:00:00Z"},  # before v1.0.0: an older release fixed it
    {"number": 5, "closedAt": "2999-01-01T00:00:00Z"},
]


@pytest.mark.parametrize("owner", ["Richard-Lynch", "code-is-magic"])
def test_releasing_template_core_comments_on_the_friction_it_fixed(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], owner: str
) -> None:
    """template-core under any owner: its own friction issues, where gh says the repo is."""
    calls = stub_template_core(monkeypatch, f"{owner}/template-core", CLOSED)
    assert dk_tag(work, "v1.1.0") == 0
    assert capsys.readouterr().out.endswith("pushed v1.1.0\nfriction issues fixed in v1.1.0: #5\n")
    listed = next(call for call in calls if call[:2] == ("issue", "list"))
    assert listed[2:6] == ("-R", f"{owner}/template-core", "--label", "friction")
    assert any(arg.startswith("closed:>=") for arg in listed)
    comments = [call for call in calls if call[:2] == ("issue", "comment")]
    assert comments == [
        (
            "issue", "comment", "5", "-R", f"{owner}/template-core",
            "--body", "fixed in v1.1.0: take it with `make update`",
        )
    ]  # fmt: skip


def test_releasing_another_repo_comments_on_nothing(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_template_core(monkeypatch, "Richard-Lynch/devkit-core", CLOSED)
    assert dk_tag(work, "v1.1.0") == 0
    assert capsys.readouterr().out.endswith("pushed v1.1.0\n")
    assert not [call for call in calls if call[0] == "issue"]


def test_a_dry_run_comments_on_nothing(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = stub_template_core(monkeypatch, "Richard-Lynch/template-core", CLOSED)
    assert dk_tag(work, "v1.1.0", "--dry-run") == 0
    assert [call[:2] for call in calls] == [("run", "list")]


def test_a_failed_comment_says_the_tag_is_pushed(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub_template_core(monkeypatch, "Richard-Lynch/template-core", CLOSED, fail=True)
    assert dk_tag(work, "v1.1.0") == 1
    assert capsys.readouterr().err == (
        "dk: pushed v1.1.0, but commenting on friction issues failed: gh issue comment: HTTP 403\n"
    )
    assert "v1.1.0" in remote_tags(work)


def test_without_a_previous_tag_every_closed_friction_issue_is_fixed(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_template_core(monkeypatch, "Richard-Lynch/template-core", CLOSED)
    release.announce(work, "v1.0.0", None)
    assert capsys.readouterr().out == "friction issues fixed in v1.0.0: #3, #5\n"
    assert not [arg for call in calls for arg in call if arg.startswith("closed:")]


def test_an_unexpected_issue_list_is_an_error(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub_template_core(monkeypatch, "Richard-Lynch/template-core", {"not": "a list"})
    with pytest.raises(DkError, match=r"^pushed v1\.1\.0, but .*unexpected output"):
        release.announce(work, "v1.1.0", "v1.0.0")


# --- self-pins: two passes (selfpins.py) -------------------------------------------------------

OLD = "1" * 40
CALLER = """\
jobs:
  python:
    uses: o/r/.github/workflows/python.yml@{sha} # {version}
  other:
    uses: someone/else/.github/workflows/x.yml@v3
"""


def stub(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    calls: list[tuple[str, ...]] = []

    def gh(_root: Path, *args: str) -> str:
        calls.append(args)
        if args[:2] == ("pr", "create"):
            return "https://github.com/o/r/pull/9\n"
        return json.dumps(GREEN)

    monkeypatch.setattr(release, "gh", gh)
    return calls


@pytest.fixture
def pinned(work: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The release fixture, with origin written as github.com/o/r and a self-pinned caller."""
    bare = git(work, "remote", "get-url", "origin").strip()
    git(work, "remote", "set-url", "origin", "https://github.com/o/r.git")
    git(work, "config", f"url.{bare}.insteadOf", "https://github.com/o/r.git")
    write(work / ".github/workflows/caller.yml", CALLER.format(sha=OLD, version="v1.0.0"))
    publish(work, "a self-pinned caller")
    stub(monkeypatch)
    return work


def tag_v110(work: Path, *argv: str) -> int:
    return main(["release", "tag", "v1.1.0", "--root", str(work), *argv])


def test_slug_reads_origin_as_written(pinned: Path) -> None:
    assert selfpins.slug(pinned) == "o/r"


def test_pass_one_opens_the_self_pin_pr(
    pinned: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub(monkeypatch)
    head = git(pinned, "rev-parse", "HEAD").strip()
    assert tag_v110(pinned) == 0
    out = capsys.readouterr().out
    assert f"self-pins: point them at {head[:12]} (# v1.1.0) in a PR" in out
    assert "opened https://github.com/o/r/pull/9" in out
    assert git(pinned, "branch", "--show-current").strip() == "main"
    assert remote_tags(pinned) == {"v1.0.0"}  # nothing tagged yet
    pushed = git(pinned, "show", "origin/release/v1.1.0:.github/workflows/caller.yml")
    assert pushed == CALLER.format(sha=head, version="v1.1.0")
    assert any(call[:2] == ("pr", "create") for call in calls)


def test_pass_one_dry_run_writes_nothing(pinned: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert tag_v110(pinned, "--dry-run") == 0
    assert "dry run: would push release/v1.1.0 and open its PR" in capsys.readouterr().out
    assert "release/v1.1.0" not in git(pinned, "branch", "--all")


def test_pass_two_tags_the_merged_self_pin_pr(
    pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    feature = git(pinned, "rev-parse", "HEAD").strip()
    write(pinned / ".github/workflows/caller.yml", CALLER.format(sha=feature, version="v1.1.0"))
    publish(pinned, "chore: self-pins for v1.1.0 (#9)")  # the squash-merge
    assert tag_v110(pinned) == 0
    assert "pushed v1.1.0" in capsys.readouterr().out
    assert remote_tags(pinned) == {"v1.0.0", "v1.1.0"}


def test_pins_for_another_version_are_pass_one(
    pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    feature = git(pinned, "rev-parse", "HEAD").strip()
    write(pinned / ".github/workflows/caller.yml", CALLER.format(sha=feature, version="v1.0.9"))
    publish(pinned, "pins naming the wrong version")
    assert tag_v110(pinned, "--dry-run") == 0
    assert "self-pins: point them at" in capsys.readouterr().out


def test_an_origin_off_github_has_no_self_pins(work: Path) -> None:
    assert selfpins.slug(work) is None


# --- a removed shipped file needs a major ------------------------------------------------------


@pytest.mark.parametrize(
    ("previous", "version", "ok"),
    [
        ("v1.0.0", "v1.1.0", False),
        ("v1.0.0", "v2.0.0", True),
        ("v0.3.0", "v0.3.1", False),
        ("v0.3.0", "v0.4.0", True),  # before 1.0 a minor is the major
    ],
)
def test_a_removed_shipped_file_needs_a_major(
    work: Path, capsys: pytest.CaptureFixture[str], previous: str, version: str, ok: bool
) -> None:
    if previous != "v1.0.0":
        git(work, "tag", previous, "HEAD~1")
        git(work, "push", "--quiet", "origin", previous)
        git(work, "push", "--quiet", "origin", ":refs/tags/v1.0.0")
        git(work, "tag", "-d", "v1.0.0")
    (work / "src/pkg/a.py").unlink()
    write(work / "src/pkg/b.py", "x = 3\n")
    write(work / "pyproject.toml", pyproject(version.removeprefix("v")))
    publish(work, "a.py goes")
    code = main(["release", "tag", version, "--root", str(work), "--dry-run"])
    err = capsys.readouterr().err
    if ok:
        assert code == 0, err
    else:
        assert code == 1
        assert f"src/pkg/a.py shipped in {previous} and is gone: consumers break" in err
