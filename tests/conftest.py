"""Shared fixtures, test doubles and the hypothesis profile."""

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import settings

from devkit_core import facts

# No deadline: CI runners are slow and noisy; pick another with --hypothesis-profile.
settings.register_profile("standard", max_examples=100, deadline=None)
settings.load_profile("standard")

PACKAGE = "demo_proj"
ANSWERS = f"""\
# Changes here will be overwritten by Copier; NEVER EDIT MANUALLY
_commit: v2.0.0
_src_path: gh:Richard-Lynch/template-core
description: 'A demo: it''s fine'
kind: app
package_name: {PACKAGE}
project_name: demo-proj
stacks:
- python
"""


def git(cwd: Path, *args: str) -> str:
    """Run git in ``cwd`` with a throwaway identity."""
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


type Writer = Callable[[str, str], Path]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """An empty git repo with template-core answers (python stack, app)."""
    root = tmp_path / "demo-proj"
    root.mkdir()
    git(root, "init", "--quiet", "-b", "main")
    write(root / ".copier-answers.yml", ANSWERS)
    return root


@pytest.fixture
def put(repo: Path) -> Writer:
    """Write a file under the repo: ``put("docs/PURPOSE.md", text)``."""
    return lambda rel, text: write(repo / rel, text)


@pytest.fixture
def layout(repo: Path) -> facts.Layout:
    return facts.Layout(facts.load(repo))
