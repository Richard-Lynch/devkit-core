"""`dk help`: the documented make targets, in order, first definition wins."""

from pathlib import Path

import pytest

from devkit_core import make_help
from devkit_core.cli import main


def test_lists_documented_targets_in_order(tmp_path: Path) -> None:
    first = tmp_path / "Makefile"
    first.write_text(
        "check: lint test ## the gate\n"
        "undocumented:\n"
        "lint test: ## lint or test\n"
        "\t@echo '## not a target'\n"
        "Upper: ## not lower-case\n"
    )
    second = tmp_path / "project.mk"
    second.write_text("check: ## redefined: ignored\nseed: ## load data\n")
    assert make_help.targets([first, second]) == [
        ("check", "the gate"),
        ("lint", "lint or test"),
        ("test", "lint or test"),
        ("seed", "load data"),
    ]


def test_prints_aligned(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    makefile = tmp_path / "Makefile"
    makefile.write_text("up: ## start\nrepo-check: ## compare\n")
    assert main(["help", str(makefile)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("make <target>")
    assert out[2:] == ["  up          start", "  repo-check  compare"]


def test_no_documented_targets_prints_only_usage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    makefile = tmp_path / "Makefile"
    makefile.write_text("all:\n")
    assert make_help.main([makefile]) == 0
    assert capsys.readouterr().out == f"{make_help.USAGE}\n\n"
