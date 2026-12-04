"""Shared fixtures, test doubles, hypothesis profiles and this project's pytest settings.

Seeded by template-core: yours. pytest's base config is the template's pytest.toml; add markers and
warning filters in ``pytest_configure`` below.
"""

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import settings

from devkit_core import facts

# Profiles: `standard` by default. Pick another on the command line: `make test
# ARGS="--hypothesis-profile=thorough"` (more examples, before a release, say) or `quick` (a fast
# local loop).
# No deadline in any: CI runners are slow and noisy. Tests can't read os.environ (banned), so the
# profile is chosen on the command line, never from an environment variable.
settings.register_profile("standard", max_examples=100, deadline=None)
settings.register_profile("quick", max_examples=10, deadline=None)
settings.register_profile("thorough", max_examples=1000, deadline=None)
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
