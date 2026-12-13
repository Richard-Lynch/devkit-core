"""Changelog fragments: `dk release fragment|prepare|pr|check-fragments`.

Real git (a clone of a bare origin in tmp_path, released as v0.4.0); gh stubbed at its edge
(`release.gh`).
"""

import json
from pathlib import Path

import pytest

from devkit_core import changelog, release
from devkit_core.cli import main
from devkit_core.facts import DkError
from tests.conftest import ANSWERS, git, write

CHANGELOG = """\
# Changelog

Intro.

## [0.4.0] - 2026-12-01

### Fixed

- Old.
"""
NOTES = "# Release notes\n\nThe plain-language version.\n\n## 0.4.0 (2026-12-01)\n\nOld.\n"


def pyproject(version: str, deps: str = "[]", dev: str = "[]") -> str:
    return (
        f'[project]\nname = "demo"\nversion = "{version}"\ndependencies = {deps}\n\n'
        f"[dependency-groups]\ndev = {dev}\n"
    )


def commit(work: Path, message: str) -> None:
    git(work, "add", "-A")
    git(work, "commit", "--quiet", "-m", message)


@pytest.fixture(autouse=True)
def no_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    """The gate's tests say for themselves whether they run in Actions."""
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.delenv("CI", raising=False)
    for var in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{var}_NAME", "t")
        monkeypatch.setenv(f"{var}_EMAIL", "t@example.com")


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A clone of a library released as v0.4.0, on main at origin/main, fragments switched on."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--quiet", "--bare", "--initial-branch=main", str(origin))
    clone = tmp_path / "work"
    git(tmp_path, "clone", "--quiet", str(origin), str(clone))
    git(clone, "symbolic-ref", "HEAD", "refs/heads/main")
    write(clone / ".copier-answers.yml", ANSWERS)
    write(clone / "python" / "pyproject.toml", pyproject("0.4.0"))
    write(clone / "python" / "CHANGELOG.md", CHANGELOG)
    write(clone / "python" / "docs" / "release-notes.md", NOTES)
    write(clone / "python" / "src" / "demo_proj" / "a.py", "x = 1\n")
    write(clone / "python" / "changelog.d" / "README.md", "Fragments.\n")
    commit(clone, "init (#1)")
    git(clone, "tag", "v0.4.0")
    git(clone, "push", "--quiet", "origin", "main", "v0.4.0")
    return clone


def land(work: Path, files: dict[str, str], subject: str) -> None:
    """Squash-merge a PR to main: one commit whose subject ends `(#N)`, pushed."""
    for rel, text in files.items():
        write(work / rel, text)
    commit(work, subject)
    git(work, "push", "--quiet", "origin", "main")


def frag(name: str) -> str:
    return f"python/changelog.d/{name}"


def dk(work: Path, *argv: str) -> int:
    return main([*argv[:2], "--root", str(work), *argv[2:]])


# --- the version ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("previous", "kinds", "expected"),
    [
        ((1, 2, 3), {"fixed"}, (1, 2, 4)),
        ((1, 2, 3), {"changed", "security"}, (1, 2, 4)),
        ((1, 2, 3), {"added", "fixed"}, (1, 3, 0)),
        ((1, 2, 3), {"deprecated"}, (1, 3, 0)),
        ((1, 2, 3), {"breaking", "added"}, (2, 0, 0)),
        ((1, 2, 3), {"removed"}, (2, 0, 0)),
        ((0, 4, 1), {"breaking"}, (0, 5, 0)),
        ((0, 4, 1), {"added"}, (0, 5, 0)),
        ((0, 4, 1), {"fixed"}, (0, 4, 2)),
    ],
)
def test_bump(previous: release.Semver, kinds: set[str], expected: release.Semver) -> None:
    assert changelog.bump(previous, kinds) == expected


# --- prepare -------------------------------------------------------------------------------------


def test_prepare_collects_fragments_with_their_prs(work: Path) -> None:
    land(work, {frag("parser.added.md"): "- A parser.\n"}, "feat: parser (#12)")
    land(work, {frag("crash.fixed.md"): "No crash on empty input,\nwhen piped.\n"}, "fix: x (#9)")
    land(work, {frag("parser.notes.md"): "**A parser.** It parses.\n"}, "docs: notes (#12)")
    write(work / frag("local.security.md"), "Unmerged.\n")  # no commit: no PR number

    assert dk(work, "release", "prepare") == 0

    text = (work / "python" / "CHANGELOG.md").read_text()
    date = changelog.today()
    assert text == CHANGELOG.replace(
        "## [0.4.0]",
        f"## [0.5.0] - {date}\n\n### Added\n\n- A parser. (#12)\n\n### Fixed\n\n"
        "- No crash on empty input,\n  when piped. (#9)\n\n### Security\n\n- Unmerged.\n\n"
        "## [0.4.0]",
    )
    notes = (work / "python" / "docs" / "release-notes.md").read_text()
    assert notes == NOTES.replace(
        "## 0.4.0", f"## 0.5.0 ({date})\n\n**A parser.** It parses.\n\n## 0.4.0"
    )
    assert 'version = "0.5.0"' in (work / "python" / "pyproject.toml").read_text()
    assert sorted(p.name for p in (work / "python" / "changelog.d").iterdir()) == ["README.md"]


def test_prepare_dry_run_writes_nothing(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    land(work, {frag("b.breaking.md"): "Gone.\n"}, "feat!: b (#3)")
    assert dk(work, "release", "prepare", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "v0.5.0 from 1 fragment(s)" in out
    assert "### Breaking\n\n- Gone. (#3)" in out
    assert "dry run" in out
    assert git(work, "status", "--porcelain") == ""


def test_prepare_first_release_keeps_the_version(work: Path) -> None:
    git(work, "tag", "-d", "v0.4.0")
    write(work / "python" / "pyproject.toml", pyproject("0.1.0"))
    land(work, {frag("a.added.md"): "First.\n"}, "feat: a (#2)")
    assert dk(work, "release", "prepare") == 0
    assert "Intro.\n\n## [0.1.0] - " in (work / "python" / "CHANGELOG.md").read_text()
    assert 'version = "0.1.0"' in (work / "python" / "pyproject.toml").read_text()


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({}, "no change fragments in python/changelog.d/: nothing to release"),
        ({frag("a.notes.md"): "Only notes.\n"}, "nothing to release"),
        ({frag("a.fix.md"): "x\n"}, "python/changelog.d/a.fix.md: a fragment is named"),
        ({frag("a.fixed.md"): "\n"}, "python/changelog.d/a.fixed.md: empty fragment"),
        (
            {frag("a.fixed.md"): "x\n", "python/pyproject.toml": pyproject("0.5.0")},
            "python/pyproject.toml is at 0.5.0, ahead of the newest tag v0.4.0",
        ),
        (
            {frag("a.fixed.md"): "x\n", "python/pyproject.toml": "[project]\nname = 'x'\n"},
            "no static [project].version",
        ),
        ({frag("a.fixed.md"): "x\n", "python/pyproject.toml": "[project\n"}, "python/pyproject"),
    ],
)
def test_prepare_refuses(
    work: Path, files: dict[str, str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    for rel, text in files.items():
        write(work / rel, text)
    assert dk(work, "release", "prepare") == 1
    assert message in capsys.readouterr().err


def test_prepare_needs_somewhere_for_notes(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (work / "python" / "docs" / "release-notes.md").unlink()
    write(work / frag("a.fixed.md"), "x\n")
    write(work / frag("a.notes.md"), "Words.\n")
    assert dk(work, "release", "prepare") == 1
    assert "no python/docs/release-notes.md to put them in" in capsys.readouterr().err
    other = write(work / "NOTES.md", "# Notes\n")
    assert dk(work, "release", "prepare", "--notes", str(other)) == 0
    assert other.read_text().startswith("# Notes\n\n## 0.4.1 (")


def test_prepare_refuses_a_version_the_changelog_has(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(work / "python" / "CHANGELOG.md", CHANGELOG + "\n## [0.4.1]\n\n- Odd.\n")
    write(work / frag("a.fixed.md"), "x\n")
    assert dk(work, "release", "prepare") == 1
    assert "has a [0.4.1] section already" in capsys.readouterr().err


def host_secret(tmp_path: Path) -> Path:
    return write(tmp_path / "host" / "secret.txt", "TOKEN-ON-THE-HOST\n")


def test_prepare_refuses_a_symlinked_fragment(
    work: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (work / frag("x.fixed.md")).symlink_to(host_secret(tmp_path))
    assert dk(work, "release", "prepare") == 1
    assert "python/changelog.d/x.fixed.md is a symlink (or under one)" in capsys.readouterr().err
    assert "TOKEN" not in (work / "python" / "CHANGELOG.md").read_text()


def test_prepare_refuses_a_symlinked_fragments_dir(
    work: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = host_secret(tmp_path).parent
    write(outside / "x.fixed.md", "TOKEN\n")
    git(work, "rm", "--quiet", "-r", "python/changelog.d")
    (work / "python" / "changelog.d").symlink_to(outside)
    assert dk(work, "release", "prepare") == 1
    assert "is a symlink (or under one)" in capsys.readouterr().err


def test_pr_dry_run_refuses_a_committed_symlink(
    work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub_gh(monkeypatch, [])
    (work / frag("x.fixed.md")).symlink_to(host_secret(tmp_path))
    commit(work, "fix: x (#4)")
    git(work, "push", "--quiet", "origin", "main")
    assert dk(work, "release", "pr", "--dry-run") == 1
    assert "python/changelog.d/x.fixed.md is a symlink" in capsys.readouterr().err


def test_prepare_never_writes_through_a_symlink(
    work: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = host_secret(tmp_path)
    notes = work / "python" / "docs" / "release-notes.md"
    notes.unlink()
    notes.symlink_to(secret)
    write(work / frag("a.fixed.md"), "x\n")
    write(work / frag("a.notes.md"), "Words.\n")
    assert dk(work, "release", "prepare") == 1
    assert "python/docs/release-notes.md is a symlink" in capsys.readouterr().err
    assert secret.read_text() == "TOKEN-ON-THE-HOST\n"
    assert git(work, "status", "--porcelain", "python/CHANGELOG.md", "python/pyproject.toml") == ""


def test_set_version_and_insert_edges() -> None:
    with pytest.raises(DkError, match="no `version"):
        changelog.set_version('[tool.x]\nversion = "1"\n', "2.0.0", "p.toml")
    text = '[project]\nname = "x"\nversion = "1.0.0" # pinned\n[tool.x]\nversion = "9"\n'
    assert changelog.set_version(text, "2.0.0", "p.toml") == text.replace('"1.0.0"', '"2.0.0"')
    assert changelog.insert("# Changelog\n", "## [1.0.0]\n", r"^## \[") == (
        "# Changelog\n\n## [1.0.0]\n"
    )


def test_prepare_without_a_changelog_starts_one(work: Path) -> None:
    (work / "python" / "CHANGELOG.md").unlink()
    write(work / frag("a.fixed.md"), "x\n")
    assert dk(work, "release", "prepare") == 0
    assert (work / "CHANGELOG.md").read_text().startswith("# Changelog\n\n## [0.4.1] - ")


# --- fragment ------------------------------------------------------------------------------------


def test_fragment_is_named_after_the_branch(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(work, "switch", "--quiet", "-c", "feat/Faster.parser")
    assert dk(work, "release", "fragment", "added", "A faster parser.") == 0
    assert (work / frag("Faster-parser.added.md")).read_text() == "A faster parser.\n"
    assert dk(work, "release", "fragment", "added", "Again.") == 1
    assert "exists: edit it, or pass another --slug" in capsys.readouterr().err
    assert dk(work, "release", "fragment", "notes", "Why.", "--slug", "why") == 0
    assert (work / frag("why.notes.md")).is_file()


def test_fragment_refuses_without_a_name_or_text(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(work, "switch", "--quiet", "--detach")
    assert dk(work, "release", "fragment", "fixed", "x") == 1
    assert "no branch to name the fragment after: pass --slug" in capsys.readouterr().err
    assert dk(work, "release", "fragment", "fixed", " ", "--slug", "s") == 1
    assert "empty fragment" in capsys.readouterr().err


# --- merging fragments never conflicts -----------------------------------------------------------


@pytest.mark.parametrize("first", ["one", "two"])
def test_two_branches_merge_in_either_order(work: Path, first: str) -> None:
    for name, kind in (("one", "added"), ("two", "fixed")):
        git(work, "switch", "--quiet", "-c", name, "main")
        write(work / frag(f"{name}.{kind}.md"), f"{name}\n")
        write(work / "python" / "src" / "demo_proj" / f"{name}.py", "y = 1\n")
        commit(work, name)
    git(work, "switch", "--quiet", "main")
    for name in (first, "two" if first == "one" else "one"):
        git(work, "merge", "--quiet", "--squash", name)
        commit(work, f"feat: {name} (#{len(name) + (first == name)})")
    assert dk(work, "release", "prepare") == 0
    text = (work / "python" / "CHANGELOG.md").read_text()
    assert "### Added\n\n- one (#" in text
    assert "### Fixed\n\n- two (#" in text


# --- the release PR ------------------------------------------------------------------------------


PUSHED = "<the commit pushed to release/next>"


def ours(number: int, head: str = PUSHED, *, fork: bool = False) -> dict[str, object]:
    url = f"https://github.com/o/r/pull/{number}"
    return {"number": number, "url": url, "isCrossRepository": fork, "headRefOid": head}


def stub_gh(monkeypatch: pytest.MonkeyPatch, open_prs: list[object]) -> list[tuple[str, ...]]:
    """`gh pr list` answers ``open_prs`` (PUSHED: origin's release/next); returns the calls."""
    calls: list[tuple[str, ...]] = []

    def gh(root: Path, *args: str) -> str:
        calls.append(args)
        if args[:2] == ("pr", "list"):
            pushed = git(root, "rev-parse", "origin/release/next").strip()
            return json.dumps(open_prs).replace(PUSHED, pushed)
        return "https://github.com/o/r/pull/7\n"

    monkeypatch.setattr(release, "gh", gh)
    monkeypatch.setattr(changelog, "SETTLE_SECONDS", 0)
    return calls


def test_pr_rebuilds_release_next_and_opens_its_pr(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_gh(monkeypatch, [])
    git(work, "switch", "--quiet", "-c", "feat/x")
    git(work, "push", "--quiet", "origin", "main:release/next")  # a stale one is overwritten
    land_on_origin = work.parent / "other"
    git(work.parent, "clone", "--quiet", str(work.parent / "origin.git"), str(land_on_origin))
    land(land_on_origin, {frag("a.added.md"): "Thing.\n"}, "feat: a (#5)")

    lock = "git tag lock-ran"
    assert dk(work, "release", "pr", "--lock", lock) == 0

    assert git(work, "branch", "--show-current").strip() == "feat/x"
    assert "lock-ran" in git(work, "tag", "--list")
    shown = git(work, "show", "--stat", "--format=%s", "origin/release/next")
    assert shown.startswith("chore: release v0.5.0")
    assert "python/changelog.d/a.added.md" in shown
    assert (
        git(work, "rev-parse", "origin/release/next^").strip()
        == git(work, "rev-parse", "origin/main").strip()
    )
    create = calls[-1]
    assert create[:2] == ("pr", "create")
    assert "chore: release v0.5.0" in create
    assert any("- Thing. (#5)" in arg for arg in create)
    assert "release PR: https://github.com/o/r/pull/7" in capsys.readouterr().out


def test_pr_updates_the_open_pr(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = stub_gh(monkeypatch, [ours(7)])
    land(work, {frag("a.notes.md"): "Words.\n", frag("a.fixed.md"): "x\n"}, "fix: a (#5)")
    assert dk(work, "release", "pr") == 0
    assert "isCrossRepository" in calls[0][-1]
    edit = calls[-1]
    assert edit[:3] == ("pr", "edit", "7")
    assert any("Release notes:\n\n## 0.4.1" in arg for arg in edit)


def test_pr_never_edits_a_forks_release_next(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = stub_gh(monkeypatch, [ours(9, fork=True), ours(9, "f" * 40, fork=True)])
    land(work, {frag("a.fixed.md"): "x\n"}, "fix: a (#5)")
    assert dk(work, "release", "pr") == 0
    assert calls[-1][:2] == ("pr", "create")
    assert not any(call[:2] == ("pr", "edit") for call in calls)


def test_pr_refuses_its_pr_at_another_commit(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_gh(monkeypatch, [ours(7, "a" * 40)])
    land(work, {frag("a.fixed.md"): "x\n"}, "fix: a (#5)")
    assert dk(work, "release", "pr") == 1
    err = capsys.readouterr().err
    assert f"the open release/next PR #7 is at {'a' * 12}, not " in err
    assert "Rerun `make release-pr`" in err
    lists = [call for call in calls if call[:2] == ("pr", "list")]
    assert len(lists) == changelog.SETTLE_TRIES
    assert not any(call[:2] == ("pr", "edit") for call in calls)
    assert git(work, "branch", "--show-current").strip() == "main"


def test_pr_dry_run_reads_origin_main(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_gh(monkeypatch, [])
    land(work, {frag("a.fixed.md"): "x\n"}, "fix: a (#5)")
    git(work, "reset", "--quiet", "--hard", "HEAD^")  # the checkout is behind; origin is not
    assert dk(work, "release", "pr", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "v0.4.1 from 1 fragment(s)" in out
    assert "- x (#5)" in out
    assert calls == []
    assert git(work, "branch", "--list", "release/next") == ""


def test_pr_restores_the_checkout_when_it_fails(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub_gh(monkeypatch, [])
    land(work, {frag("a.fixed.md"): "x\n"}, "fix: a (#5)")
    assert dk(work, "release", "pr", "--lock", "git no-such-command") == 1
    assert "the lock refresh `git no-such-command` failed" in capsys.readouterr().err
    assert git(work, "branch", "--show-current").strip() == "main"
    assert git(work, "status", "--porcelain") == ""
    assert (work / frag("a.fixed.md")).is_file()


def test_pr_refuses_a_dirty_tree(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(work / "stray.txt", "x\n")
    assert dk(work, "release", "pr") == 1
    assert "the tree is not clean" in capsys.readouterr().err


# --- the gate ------------------------------------------------------------------------------------


@pytest.fixture
def branch(work: Path) -> Path:
    git(work, "switch", "--quiet", "-c", "feat/y")
    return work


def gate(work: Path, *argv: str) -> int:
    return dk(work, "release", "check-fragments", *argv)


def test_gate_passes_a_shipped_change_with_a_fragment(
    branch: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(branch / "python" / "src" / "demo_proj" / "a.py", "x = 2\n")
    write(branch / frag("y.fixed.md"), "Fixed y.\n")  # untracked still counts
    assert gate(branch) == 0
    assert "changelog fragments: ok against" in capsys.readouterr().out


def test_gate_fails_a_shipped_change_without_one(
    branch: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("a", "b", "c", "d"):
        write(branch / "python" / "src" / "demo_proj" / f"{name}.py", "x = 3\n")
    write(branch / frag("y.notes.md"), "Notes alone are not enough.\n")
    commit(branch, "change")
    assert gate(branch) == 1
    err = capsys.readouterr().err
    assert "shipped paths changed (python/src/demo_proj/a.py" in err
    assert "and 1 more) without a fragment in python/changelog.d/" in err
    assert "label the PR no-changelog" in err
    assert gate(branch, "--no-changelog") == 0


def test_gate_ignores_unshipped_changes(branch: Path) -> None:
    write(branch / "python" / "pyproject.toml", pyproject("0.4.0", dev='["pytest"]'))
    write(branch / "README.md", "docs\n")
    assert gate(branch) == 0
    write(branch / "python" / "pyproject.toml", pyproject("0.4.0", deps='["httpx"]'))
    assert gate(branch) == 1


def test_gate_fails_a_version_or_changelog_edit(
    branch: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(branch / "python" / "pyproject.toml", pyproject("0.5.0"))
    released = CHANGELOG.replace("## [0.4.0]", "## [0.5.0]\n\n- x\n\n## [0.4.0]")
    write(branch / "python" / "CHANGELOG.md", released)
    assert gate(branch, "--no-changelog") == 1
    err = capsys.readouterr().err
    assert "python/pyproject.toml: [project].version changed (0.4.0 -> 0.5.0)" in err
    assert "`make release-pr` bumps it" in err
    assert "python/CHANGELOG.md: new section(s) 0.5.0 outside a release/* branch" in err


def test_gate_allows_an_unreleased_heading(branch: Path) -> None:
    unreleased = CHANGELOG.replace("## [0.4.0]", "## [Unreleased]\n\n## [0.4.0]")
    write(branch / "python" / "CHANGELOG.md", unreleased)
    assert gate(branch) == 0


def test_gate_lets_a_release_branch_through(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(work, "switch", "--quiet", "-c", "release/next")
    write(work / "python" / "pyproject.toml", pyproject("0.5.0"))
    assert gate(work) == 0
    assert "release/next: a release branch may set the version" in capsys.readouterr().out


def test_gate_is_off_without_a_fragments_dir(
    branch: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (branch / frag("README.md")).unlink()
    write(branch / "python" / "pyproject.toml", pyproject("0.5.0"))
    assert gate(branch) == 0
    out = capsys.readouterr().out
    assert "no python/changelog.d/: changelog fragments are not in use here" in out


def test_gate_checks_fragment_names(branch: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(branch / frag("y.bugfix.md"), "x\n")
    assert gate(branch) == 1
    assert "python/changelog.d/y.bugfix.md: a fragment is named <slug>.<type>.md" in (
        capsys.readouterr().err
    )


def test_gate_flags_a_symlinked_fragment(
    branch: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(branch / "python" / "src" / "demo_proj" / "a.py", "x = 2\n")
    (branch / frag("y.fixed.md")).symlink_to(host_secret(tmp_path))
    assert gate(branch) == 1
    assert "python/changelog.d/y.fixed.md is a symlink (or under one)" in (capsys.readouterr().err)


def test_gate_uses_the_release_rules(branch: Path) -> None:
    rules = {
        "template_owned": ["python/src/demo_proj/owned.py"],
        "shipped": ["python/src/**", "action.yml"],
        "pin_files": [],
        "pin_line": "^$",
    }
    write(branch / ".github" / "release-rules.json", json.dumps(rules))
    commit(branch, "rules")
    git(branch, "switch", "--quiet", "-c", "feat/z")
    write(branch / "python" / "src" / "demo_proj" / "owned.py", "x\n")
    assert gate(branch, "--base", "feat/y") == 0
    write(branch / "action.yml", "x\n")
    assert gate(branch, "--base", "feat/y") == 1


def test_gate_needs_a_base(branch: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert gate(branch, "--base", "nope") == 1
    assert "no nope to compare with: `git fetch origin main`, or pass --base REF" in (
        capsys.readouterr().err
    )


def ci_event(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, payload: object) -> None:
    path = write(tmp_path / "event.json", json.dumps(payload))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))


def pull_request(
    work: Path, head: str, labels: list[str], base_ref: str = "origin/main"
) -> dict[str, object]:
    base = git(work, "rev-parse", base_ref).strip()
    return {"pull_request": api_pull(1, head, "", labels, base)}


def api_pull(  # ruff: ignore[too-many-arguments] a pull request's fields, as GitHub's API spells them
    number: int,
    ref: str,
    sha: str,
    labels: list[str],
    base: str,
    *,
    state: str = "open",
    head_repo: str | None = "o/r",
) -> dict[str, object]:
    return {
        "number": number,
        "state": state,
        "labels": [{"name": name} for name in labels],
        "head": {"ref": ref, "sha": sha, "repo": {"full_name": head_repo}},
        "base": {"sha": base, "repo": {"full_name": "o/r"}},
    }


def test_gate_in_ci_reads_the_pull_request(
    work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(work, "switch", "--quiet", "--detach")  # Actions checks out the merge commit
    write(work / "python" / "src" / "demo_proj" / "a.py", "x = 2\n")
    commit(work, "change")
    ci_event(monkeypatch, tmp_path, pull_request(work, "feat/y", []))
    assert gate(work) == 1
    ci_event(monkeypatch, tmp_path, pull_request(work, "feat/y", ["no-changelog"]))
    assert gate(work) == 0
    ci_event(monkeypatch, tmp_path, pull_request(work, "release/next", []))
    assert gate(work) == 0


def test_gate_in_ci_fetches_a_missing_base(
    work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    land(work, {"python/src/demo_proj/a.py": "x = 2\n", frag("a.fixed.md"): "x\n"}, "fix (#2)")
    shallow = tmp_path / "shallow"
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "--quiet", "--depth=1", f"file://{origin}", str(shallow))
    base = git(work, "rev-parse", "v0.4.0").strip()
    ci_event(monkeypatch, tmp_path, pull_request(work, "feat/y", [], base))
    assert gate(shallow) == 0
    assert git(shallow, "cat-file", "-t", base).strip() == "commit"  # fetched at depth 1
    assert changelog.Tree(shallow, base).read("python/changelog.d/a.fixed.md") is None


def test_gate_skips_a_push(work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ci_event(monkeypatch, tmp_path, {"ref": "refs/heads/main"})
    assert gate(work) == 0


def test_gate_reports_a_broken_event(
    work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(write(tmp_path / "e.json", "{")))
    assert gate(work) == 1
    assert "GITHUB_EVENT_PATH:" in capsys.readouterr().err


def test_gate_in_ci_gives_a_forks_release_branch_no_exemption(
    work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(work, "switch", "--quiet", "--detach")
    write(work / "python" / "pyproject.toml", pyproject("0.5.0"))
    commit(work, "bump")
    base = git(work, "rev-parse", "origin/main").strip()
    fork = api_pull(1, "release/x", "", [], base, head_repo="fork/r")
    ci_event(monkeypatch, tmp_path, {"pull_request": fork})
    assert gate(work) == 1
    ci_event(monkeypatch, tmp_path, pull_request(work, "release/x", []))
    assert gate(work) == 0


def github(
    work: Path, monkeypatch: pytest.MonkeyPatch, pulls: dict[str, list[dict[str, object]]]
) -> list[str]:
    """origin on GitHub; `gh api --paginate .../commits/<sha>/pulls` answers ``pulls[sha]``, one
    pull request per line as its --jq writes them. Returns the SHAs asked about."""
    git(work, "remote", "set-url", "origin", "https://github.com/o/r.git")
    asked: list[str] = []

    def gh(root: Path, *args: str) -> str:
        assert args[:2] == ("api", "--paginate"), args  # GitHub answers 30 a page without it
        assert args[-2] == "--jq", args
        sha = args[2].split("/")[-2]
        asked.append(sha)
        return "".join(json.dumps(pull) + "\n" for pull in pulls.get(sha, []))

    monkeypatch.setattr(release, "gh", gh)
    return asked


def merge_checkout(work: Path) -> tuple[str, str]:
    """Actions' checkout of a pull request: its merge with main, detached. (head, main)."""
    git(work, "switch", "--quiet", "-c", "feat/y")
    write(work / "python" / "src" / "demo_proj" / "a.py", "x = 2\n")
    commit(work, "change")
    head = git(work, "rev-parse", "HEAD").strip()
    git(work, "switch", "--quiet", "--detach", "origin/main")
    git(work, "merge", "--quiet", "--no-ff", "--no-edit", head)
    return head, git(work, "rev-parse", "HEAD^1").strip()


@pytest.fixture
def in_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI", "true")  # what a devcontainer job forwards; no GITHUB_EVENT_PATH


@pytest.mark.usefixtures("in_ci")
def test_gate_detached_without_an_event_asks_github(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    head, main_sha = merge_checkout(work)
    merge = git(work, "rev-parse", "HEAD").strip()
    closed = api_pull(9, "release/old", head, [], main_sha, state="closed")
    asked = github(work, monkeypatch, {head: [closed, api_pull(2, "feat/y", head, [], main_sha)]})
    assert gate(work) == 1
    assert asked == [merge, head]  # HEAD first, then the merge's second parent
    assert "without a fragment" in capsys.readouterr().err
    github(work, monkeypatch, {head: [api_pull(2, "feat/y", head, ["no-changelog"], main_sha)]})
    assert gate(work) == 0
    github(work, monkeypatch, {head: [api_pull(2, "release/next", head, [], main_sha)]})
    write(work / "python" / "pyproject.toml", pyproject("0.5.0"))
    assert gate(work) == 0
    assert "release/next: a release branch" in capsys.readouterr().out


@pytest.mark.usefixtures("in_ci")
def test_gate_detached_reads_every_page(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head, main_sha = merge_checkout(work)
    others = [api_pull(n, f"b{n}", "0" * 40, [], main_sha) for n in range(40)]
    pr = api_pull(41, "feat/y", head, ["no-changelog"], main_sha)
    github(work, monkeypatch, {head: [*others, pr]})  # past GitHub's 30 a page: --paginate
    assert gate(work) == 0


@pytest.mark.usefixtures("in_ci")
def test_gate_detached_at_a_pr_head_that_is_itself_a_merge(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """main merged into the branch: HEAD heads the pull request; its second parent is main's."""
    head, main_sha = merge_checkout(work)
    merge = git(work, "rev-parse", "HEAD").strip()
    asked = github(
        work,
        monkeypatch,
        {
            merge: [api_pull(3, "feat/y", merge, ["no-changelog"], main_sha)],
            head: [api_pull(4, "release/next", head, [], main_sha)],
        },
    )
    assert gate(work) == 0
    assert asked == [merge]


@pytest.mark.usefixtures("in_ci")
def test_gate_detached_at_a_plain_commit_finds_its_pr(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git(work, "switch", "--quiet", "--detach")
    write(work / "python" / "src" / "demo_proj" / "a.py", "x = 2\n")
    commit(work, "change")
    sha = git(work, "rev-parse", "HEAD").strip()
    main_sha = git(work, "rev-parse", "origin/main").strip()
    github(work, monkeypatch, {sha: [api_pull(5, "feat/y", sha, [], main_sha)]})
    assert gate(work) == 1
    assert "without a fragment" in capsys.readouterr().err


@pytest.mark.usefixtures("in_ci")
def test_gate_detached_tells_two_prs_apart_by_the_merge_base(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    head, main_sha = merge_checkout(work)
    ours = api_pull(6, "feat/y", head, ["no-changelog"], main_sha)
    other = api_pull(7, "release/z", head, [], "1" * 40)
    github(work, monkeypatch, {head: [other, ours]})
    assert gate(work) == 0
    stale = api_pull(6, "feat/y", head, [], "2" * 40)
    github(work, monkeypatch, {head: [other, stale]})
    assert gate(work) == 1
    assert "pull requests #7, #6 share this head" in capsys.readouterr().err


@pytest.mark.usefixtures("in_ci")
def test_gate_detached_merge_with_no_pr_fails_closed(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    head, main_sha = merge_checkout(work)
    github(work, monkeypatch, {head: [api_pull(8, "feat/y", head, [], main_sha, state="closed")]})
    assert gate(work) == 1
    assert "no open pull request heads it" in capsys.readouterr().err


@pytest.mark.usefixtures("in_ci")
def test_gate_detached_push_is_not_a_pr(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git(work, "switch", "--quiet", "--detach")  # a push to main: its pull request is merged
    sha = git(work, "rev-parse", "HEAD").strip()
    github(work, monkeypatch, {sha: [api_pull(1, "feat/x", sha, [], sha, state="closed")]})
    assert gate(work) == 0
    assert "not a pull request" in capsys.readouterr().out


@pytest.mark.usefixtures("in_ci")
def test_gate_detached_gives_a_forks_release_branch_no_exemption(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    head, main_sha = merge_checkout(work)
    fork = api_pull(10, "release/x", head, [], main_sha, head_repo="fork/r")
    github(work, monkeypatch, {head: [fork]})
    assert gate(work) == 1


@pytest.mark.usefixtures("in_ci")
def test_gate_detached_reports_gh_failing(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    merge_checkout(work)
    git(work, "remote", "set-url", "origin", "https://github.com/o/r.git")

    def gh(root: Path, *args: str) -> str:
        msg = f"gh {' '.join(args)}: not logged in"
        raise DkError(msg)

    monkeypatch.setattr(release, "gh", gh)
    assert gate(work) == 1
    assert "not logged in" in capsys.readouterr().err


@pytest.mark.parametrize("on_github", [True, False])
def test_gate_detached_outside_ci_keeps_the_local_rules(
    work: Path, monkeypatch: pytest.MonkeyPatch, *, on_github: bool
) -> None:
    merge_checkout(work)
    if on_github:
        github(work, monkeypatch, {})  # no pull request found, and not CI: no failure for that
    else:
        monkeypatch.setattr(release, "gh", lambda *args: pytest.fail(str(args)))
    assert gate(work) == 1  # the merge-base rules: a shipped change with no fragment


@pytest.mark.usefixtures("in_ci")
def test_gate_in_ci_refuses_a_shallow_checkout(
    work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """actions/checkout's default depth 1: the merge commit shows no parents, so it would pass."""
    merge_checkout(work)
    git(work, "push", "--quiet", "origin", "HEAD:refs/pull/1/merge")
    shallow = tmp_path / "shallow"
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "--quiet", "--depth=1", f"file://{origin}", str(shallow))
    git(shallow, "fetch", "--quiet", "--depth=1", "origin", "refs/pull/1/merge")
    git(shallow, "switch", "--quiet", "--detach", "FETCH_HEAD")
    github(shallow, monkeypatch, {})
    assert gate(shallow) == 1
    assert "fetch-depth: 0" in capsys.readouterr().err


@pytest.mark.usefixtures("in_ci")
def test_gate_in_ci_passes_a_pushed_merge_commit(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A merge commit on a branch (a push, not a pull request's checkout) is not a pull request."""
    merge_checkout(work)
    git(work, "push", "--quiet", "origin", "HEAD:main")
    git(work, "fetch", "--quiet", "origin")
    github(work, monkeypatch, {})
    assert gate(work) == 0
    assert "not a pull request" in capsys.readouterr().out


# --- a repo with no answers file (template-core itself, --layout flat) -------------------------


@pytest.fixture
def template_core(tmp_path: Path) -> Path:
    """template-core's shape: Python at the root, shipped `template/**`, no .copier-answers.yml."""
    origin = tmp_path / "tc.git"
    git(tmp_path, "init", "--quiet", "--bare", "--initial-branch=main", str(origin))
    clone = tmp_path / "tc"
    git(tmp_path, "clone", "--quiet", str(origin), str(clone))
    git(clone, "symbolic-ref", "HEAD", "refs/heads/main")
    rules = {"template_owned": [], "shipped": ["template/**", "copier.yml"], "pin_files": []}
    write(clone / ".github" / "release-rules.json", json.dumps(rules | {"pin_line": "^$"}))
    write(clone / "pyproject.toml", pyproject("2.1.0"))
    write(clone / "CHANGELOG.md", CHANGELOG.replace("0.4.0", "2.1.0"))
    write(clone / "changelog.d" / "README.md", "Fragments.\n")
    write(clone / "template" / "a.txt", "1\n")
    commit(clone, "init (#1)")
    git(clone, "tag", "v2.1.0")
    git(clone, "push", "--quiet", "origin", "main", "v2.1.0")
    git(clone, "switch", "--quiet", "-c", "feat/z")
    return clone


def test_fragments_work_without_an_answers_file(
    template_core: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(template_core / "template" / "a.txt", "2\n")
    assert dk(template_core, "release", "check-fragments", "--layout", "flat") == 1
    assert "template/a.txt" in capsys.readouterr().err
    flat = ("--layout", "flat")
    assert dk(template_core, "release", "fragment", *flat, "fixed", "A is 2.") == 0
    assert (template_core / "changelog.d" / "z.fixed.md").read_text() == "A is 2.\n"
    assert dk(template_core, "release", "check-fragments", *flat) == 0
    commit(template_core, "fix: a (#2)")
    assert dk(template_core, "release", "prepare", *flat) == 0
    assert 'version = "2.1.1"' in (template_core / "pyproject.toml").read_text()
    changelog_md = (template_core / "CHANGELOG.md").read_text()
    assert "## [2.1.1] - " in changelog_md
    assert "- A is 2. (#2)" in changelog_md


def test_a_wrong_answers_file_still_fails(
    template_core: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(template_core / ".copier-answers.yml", "kind: library\n")  # no project_name
    assert dk(template_core, "release", "check-fragments", "--layout", "flat") == 1
    assert "project_name" in capsys.readouterr().err


def test_the_stack_layout_without_python_is_refused(
    template_core: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No answers file and the default layout: no stray python/ is created."""
    assert dk(template_core, "release", "fragment", "fixed", "A.") == 1
    assert "no python/ here: use --layout flat" in capsys.readouterr().err
    assert not (template_core / "python").exists()
    assert dk(template_core, "release", "check-fragments") == 0  # no python/changelog.d/: off
    assert "not in use here" in capsys.readouterr().out


def test_an_answers_file_that_does_not_parse_fails(
    template_core: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(template_core / ".copier-answers.yml", "{{ not: [yaml\n")
    assert dk(template_core, "release", "fragment", "--layout", "flat", "fixed", "A.") == 1
    assert ".copier-answers.yml" in capsys.readouterr().err


def test_a_generated_repo_still_reads_its_answers(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(work, "switch", "--quiet", "-c", "feat/q")
    assert dk(work, "release", "fragment", "fixed", "Q.") == 0
    assert (work / "python" / "changelog.d" / "q.fixed.md").read_text() == "Q.\n"
    write(work / ".copier-answers.yml", "kind: library\n")  # the answers are read: no project_name
    assert dk(work, "release", "fragment", "--slug", "r", "fixed", "R.") == 1
    assert "project_name" in capsys.readouterr().err
