"""Repo facts: the answers file as copier writes it, the git root, and the two layouts."""

from pathlib import Path

import pytest

from devkit_core import facts
from devkit_core.facts import DkError, Layout
from tests.conftest import ANSWERS, PACKAGE


def test_reads_what_copier_writes() -> None:
    answers = facts.parse_answers(ANSWERS)
    assert answers["description"] == "A demo: it's fine"
    assert answers["stacks"] == ["python"]
    assert answers["kind"] == "app"
    assert "_commit" in answers


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("a: true", True),
        ("a: false", False),
        ("a: 12", 12),
        ("a: -3", -3),
        ("a: null", None),
        ("a: ~", None),
        ("a: '1.0'", "1.0"),
        ('a: "x\\ty"', "x\ty"),
        ("a: plain words", "plain words"),
        ("a: []", []),
        ("a: [x, 'y']", ["x", "y"]),
        ("a:", None),
    ],
)
def test_scalars_and_lists(line: str, expected: object) -> None:
    assert facts.parse_answers(line).get("a") == expected


def test_nested_mappings_are_skipped_not_misread() -> None:
    text = "outer:\n  inner: 1\n  other: x\nafter: yes\n"
    assert facts.parse_answers(text) == {"after": "yes"}


def test_a_block_list_ends_at_the_next_key() -> None:
    text = "interfaces:\n- rest\n- mcp\nkind: app\n- stray\n"
    assert facts.parse_answers(text) == {"interfaces": ["rest", "mcp"], "kind": "app"}


def test_load_defaults_stacks_to_python(repo: Path) -> None:
    (repo / ".copier-answers.yml").write_text(f"project_name: p\npackage_name: {PACKAGE}\n")
    loaded = facts.load(repo)
    assert loaded.stacks == ("python",)
    assert loaded.kind == "app"


def test_load_needs_an_answers_file(tmp_path: Path) -> None:
    with pytest.raises(DkError, match="not found; dk works in a repo generated from template-core"):
        facts.load(tmp_path)


@pytest.mark.parametrize(
    "text", ["package_name: p\n", "project_name: p\npackage_name: 3\n", "project_name: ''\n"]
)
def test_load_needs_the_names(tmp_path: Path, text: str) -> None:
    (tmp_path / facts.ANSWERS).write_text(text)
    with pytest.raises(DkError, match="is missing or not a string"):
        facts.load(tmp_path)


def test_a_list_answer_that_is_not_a_list_fails(repo: Path) -> None:
    (repo / facts.ANSWERS).write_text("project_name: p\npackage_name: p\nstacks: python\n")
    with pytest.raises(DkError, match="stacks must be a list"):
        facts.load(repo)


def test_git_root_from_a_subdirectory(repo: Path) -> None:
    sub = repo / "a" / "b"
    sub.mkdir(parents=True)
    assert facts.git_root(sub).resolve() == repo.resolve()


def test_git_root_outside_git_says_pass_root(tmp_path: Path) -> None:
    with pytest.raises(DkError, match="not inside a git checkout; pass --root"):
        facts.git_root(tmp_path)


def test_layouts(repo: Path) -> None:
    loaded = facts.load(repo)
    stack, flat = Layout(loaded), Layout(loaded, "flat")
    assert stack.package == repo / "python" / "src" / PACKAGE
    assert stack.tests == repo / "python" / "tests"
    assert flat.modules == repo / "src" / PACKAGE / "modules"
    assert flat.rel(flat.tests / "x.py") == "tests/x.py"
