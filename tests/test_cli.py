"""`dk` itself: the command tree, --root discovery, errors in one line, `python -m`."""

import subprocess
import sys
from pathlib import Path

import pytest

from devkit_core import __version__
from devkit_core.cli import HANDLERS, main, parser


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
        ["docs", "check"],
        ["docs", "index"],
        ["docs", "schema", "module"],
        ["deps", "show"],
        ["deps", "check", "--module", "m"],
        ["deps", "sync"],
        ["module", "new", "notes", "--db", "--description", "d"],
        ["python", "smoke"],
        ["python", "api-check", "--layout", "flat"],
        ["python", "release", "status"],
        ["release", "classify", "--rules", "r.json", "--base", "v1.0.0"],
    ],
)
def test_every_command_parses_to_a_handler(argv: list[str]) -> None:
    args = parser().parse_args([*argv, "--root", "."])
    assert args.handler in HANDLERS


def test_every_handler_has_a_command() -> None:
    assert len(HANDLERS) == 13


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
