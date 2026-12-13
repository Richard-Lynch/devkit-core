"""`dk` itself: the command tree, --root discovery, errors in one line, `python -m`."""

import subprocess
import sys
from pathlib import Path

import pytest

from devkit_core import __version__
from devkit_core import repo as repo_module
from devkit_core.cli import HANDLERS, main, parser
from devkit_core.facts import DkError


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--version"])
    assert raised.value.code == 0
    assert capsys.readouterr().out == f"dk {__version__}\n"


def test_no_command_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main([])
    assert raised.value.code == 2
    assert "usage: dk" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["help", "Makefile"],
        ["repo", "check"],
        ["repo", "check", "--rulesets-only", "--contexts"],
        ["repo", "checks", "--json"],
        ["docs", "check"],
        ["docs", "index"],
        ["docs", "schema", "module"],
        ["deps", "show"],
        ["deps", "check", "--module", "m"],
        ["deps", "sync"],
        ["module", "new", "notes", "--db", "--description", "d"],
        ["module", "new", "gh", "--kind", "integration", "--stack", "python", "--worker"],
        ["module", "kinds"],
        ["module", "remove", "hello", "--keep-code"],
        ["stack", "add", "db"],
        ["stack", "remove", "db"],
        ["python", "smoke"],
        ["python", "api-check", "--layout", "flat"],
        ["python", "api-check", "pkg.cli", "pkg.api"],
        ["python", "release", "status"],
        ["release", "classify", "--rules", "r.json", "--base", "v1.0.0"],
        ["release", "tag", "v1.0.0", "--dry-run"],
        ["release", "fragment", "fixed", "text", "--slug", "s"],
        ["release", "prepare", "--notes", "n.md", "--dry-run"],
        ["release", "pr", "--lock", "uv lock", "--dry-run"],
        ["release", "check-fragments", "--base", "main", "--no-changelog"],
        ["template-why", "Makefile", "README.md"],
        ["friction", "draft.md", "--dry-run", "--no-search"],
    ],
)
def test_every_command_parses_to_a_handler(argv: list[str]) -> None:
    args = parser().parse_args([*argv, "--root", "."])
    assert args.handler in HANDLERS


def test_every_handler_has_a_command() -> None:
    assert len(HANDLERS) == 24


def test_root_defaults_to_the_git_checkout(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sub = repo / "python" / "src"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    assert main(["deps", "check"]) == 0
    assert "0 module(s)" in capsys.readouterr().out


def test_errors_are_one_line_on_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["docs", "check"]) == 1
    assert capsys.readouterr().err == f"dk: {tmp_path} is not inside a git checkout; pass --root\n"


def test_python_dash_m(repo: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "devkit_core", "docs", "schema", "repo"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert '"title": "REPO.md frontmatter"' in result.stdout


def test_package_commands_refuse_a_core_only_repo_when_invoked(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / ".copier-answers.yml").write_text("project_name: infra\nstacks: [db]\n")
    for argv in (["deps", "check"], ["python", "api-check"]):
        assert main([*argv, "--root", str(repo)]) == 1
        assert "has no package_name" in capsys.readouterr().err


def test_help_and_repo_need_no_package(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / ".copier-answers.yml").write_text("project_name: infra\nstacks: []\n")
    (repo / "Makefile").write_text("up: ## start\n")
    assert main(["help", str(repo / "Makefile"), "--root", str(repo)]) == 0
    capsys.readouterr()

    def name(_self: repo_module.GitHub) -> str:
        msg = "reached gh"
        raise DkError(msg)

    monkeypatch.setattr(repo_module.GitHub, "name", name)
    assert main(["repo", "check", "--root", str(repo)]) == 1
    assert capsys.readouterr().err == "dk: reached gh\n"
