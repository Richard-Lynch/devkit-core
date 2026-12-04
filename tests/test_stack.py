"""`dk stack add|remove`: real copier over a template shaped like template-core's stacks.

The template has the core and two stacks, each a directory with an owned file and a seed (written
on copy, or on update only for a stack in `reseed`), plus REPO.md, the project's seed.
"""

import shutil
from pathlib import Path

import pytest

from devkit_core import stack
from devkit_core.cli import main
from devkit_core.stack import StackError
from tests.conftest import git, write

COPIER_YML = """\
_subdirectory: template
_exclude:
  - "{% for s in ['python', 'db'] if s not in stacks %}/{{ s }}{% endfor %}"
  - "{% if _copier_operation == 'update' and 'core' not in reseed %}/REPO.md{% endif %}"
  - "{% if _copier_operation == 'update' and 'db' not in reseed %}/db/seed.txt{% endif %}"
  - "{% if _copier_operation == 'update' and 'python' not in reseed %}/python/seed.txt{% endif %}"
  # db seeds a file inside python/, as template-core's db stack seeds python's `common`
  - "{% if 'db' not in stacks or (_copier_operation == 'update' and 'db' not in reseed) %}\
/python/common/db/seed.txt{% endif %}"
_skip_if_exists: [/REPO.md, /db/seed.txt, /python/seed.txt, /python/common/db/seed.txt]

project_name:
  type: str
  default: demo-proj
stacks:
  type: str
  multiselect: true
  choices: [python, db]
  default: [python]
reseed:
  type: yaml
  default: []
  when: false
"""
PURPOSE = """\
---
name: {0}
purpose: The {0} stack.
owner: template
committed: true
contents: [PURPOSE.md, owned.txt, seed.txt]
---
# {0}
"""
REPO_MD = """\
---
name: demo-proj
summary: A demo.
owner: '@me'
stacks: [{{ stacks | join(', ') }}]
entrypoints: [make]
---
# demo-proj

<!-- dk:index:start -->
<!-- dk:index:end -->
"""


def stack_files(name: str) -> dict[str, str]:
    return {
        f"template/{name}/PURPOSE.md": PURPOSE.format(name),
        f"template/{name}/owned.txt": f"{name}, version 1\n",
        f"template/{name}/seed.txt": f"{name} seed\n",
    }


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project rendered from a v1.0.0 template with the python stack, committed.

    The template has a newer v2.0.0 too: a stack change must not take it.
    """
    template = tmp_path / "template"
    files = {
        "copier.yml": COPIER_YML,
        "template/{{_copier_conf.answers_file}}.jinja": "{{ _copier_answers|to_nice_yaml }}",
        "template/REPO.md.jinja": REPO_MD,
        **stack_files("python"),
        **stack_files("db"),
        "template/python/common/db/seed.txt": "python's db adapter\n",
    }
    for rel, text in files.items():
        write(template / rel, text)
    git(template, "init", "--quiet", "-b", "main")
    git(template, "add", "-A")
    git(template, "commit", "--quiet", "-m", "v1")
    git(template, "tag", "v1.0.0")
    write(template / "template/db/owned.txt", "db, version 2\n")
    git(template, "commit", "--quiet", "-am", "v2")
    git(template, "tag", "v2.0.0")
    root = tmp_path / "demo-proj"
    copy = ["copier", "copy", "--defaults", "--quiet", "--vcs-ref", "v1.0.0"]
    stack.subprocess.run([*copy, str(template), str(root)], check=True)
    git(root, "init", "--quiet", "-b", "main")
    assert stack.docs.write_index(stack.Layout(stack.facts.load(root))) == 0
    commit(root, "generated")
    return root


def commit(root: Path, message: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", message)


def run(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = main(["stack", *args, "--root", str(root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_add_brings_the_stack_and_its_seeds(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run(project, capsys, "add", "db")
    assert code == 0, out
    assert (project / "db/seed.txt").read_text() == "db seed\n"
    assert (project / "db/owned.txt").read_text() == "db, version 1\n"  # the repo's version
    answers = (project / ".copier-answers.yml").read_text()
    assert "stacks:\n- python\n- db\n" in answers
    assert "reseed" not in answers
    repo_md = (project / "REPO.md").read_text()
    assert "stacks: [python, db]\n" in repo_md
    assert "- [`db/`](db/PURPOSE.md): The db stack.\n" in repo_md
    assert out.endswith(
        "REPO.md: stacks updated\nREPO.md: index rewritten\n"
        "stack db: added. Next: `make check` (the host rebuilds the devcontainer), commit with any "
        "lockfile it writes, and after merging, `make repo-apply`\n"
    )
    assert main(["docs", "check", "--root", str(project)]) == 0


def test_add_leaves_the_other_stacks_seeds_alone(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "python/seed.txt").unlink()  # the project deleted a seed: it stays deleted
    commit(project, "drop the seed")
    assert run(project, capsys, "add", "db")[0] == 0
    assert not (project / "python/seed.txt").exists()


def test_remove_deletes_the_directory_and_what_copier_never_wrote(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "python/uv.lock", "a lock\n")
    commit(project, "lock")
    code, out = run(project, capsys, "remove", "python")
    assert code == 0, out
    assert not (project / "python").exists()
    assert "stacks: []\n" in (project / ".copier-answers.yml").read_text()
    repo_md = (project / "REPO.md").read_text()
    assert "stacks: []\n" in repo_md
    assert "python/" not in repo_md
    assert out.endswith(
        "stack python: removed. Next: `make check`, commit, open the PR, then `make repo-apply` "
        "from its branch so its ruleset goes\n"
    )


def test_add_then_remove_is_a_round_trip(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = git(project, "ls-files")
    assert run(project, capsys, "add", "db")[0] == 0
    commit(project, "add db")
    assert run(project, capsys, "remove", "db")[0] == 0
    commit(project, "remove db")
    assert git(project, "ls-files") == before
    assert git(project, "diff", "HEAD~2", "--stat") == ""


@pytest.mark.parametrize("action", ["add", "remove"])
def test_a_dirty_tree_is_refused(
    project: Path, capsys: pytest.CaptureFixture[str], action: str
) -> None:
    write(project / "notes.txt", "uncommitted\n")
    code, out = run(project, capsys, action, "db" if action == "add" else "python")
    assert code == 1
    assert out == (
        "dk: the working tree has changes: commit or stash them first, so the stack is one diff\n"
    )
    assert git(project, "status", "--porcelain") == "?? notes.txt\n"


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (["add", "python"], "python is already a stack here ([python])"),
        (["remove", "db"], "db is not a stack here ([python])"),
        (["add"], "STACK is required, e.g. make add-stack STACK=db"),
        (["remove", "../x"], "'../x' is not a stack name: a lowercase directory name, e.g. db"),
        (["add", "core"], "core is not a stack: it is always there"),
    ],
)
def test_a_bad_request_changes_nothing(
    project: Path, capsys: pytest.CaptureFixture[str], args: list[str], why: str
) -> None:
    code, out = run(project, capsys, *args)
    assert (code, out) == (1, f"dk: {why}\n")
    assert git(project, "status", "--porcelain") == ""


def test_copier_refuses_a_stack_the_template_lacks(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run(project, capsys, "add", "web")
    assert code == 1
    assert out.endswith("dk: copier update failed (see above)\n")
    assert git(project, "status", "--porcelain") == ""


def test_copier_missing(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", str(Path(shutil.which("git") or "git").parent))
    with pytest.raises(StackError, match="copier is not on PATH"):
        stack.add(project, "db")


def test_a_broken_repo_md_is_reported_not_rewritten(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = "---\nname: demo-proj\nstacks:\n---\n# demo-proj\n"
    write(project / "REPO.md", broken)
    commit(project, "break REPO.md")
    code, out = run(project, capsys, "add", "db")
    assert code == 1  # the stack is added; the docs say what to fix
    assert (project / "db/owned.txt").is_file()
    assert (project / "REPO.md").read_text() == broken
    assert "docs index: not written; fix the docs above first" in out


def test_without_repo_md_only_the_index_complains(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "REPO.md").unlink()
    commit(project, "no REPO.md")
    code, out = run(project, capsys, "add", "db")
    assert code == 1
    assert (project / "db/owned.txt").is_file()
    assert not (project / "REPO.md").exists()
    assert "REPO.md: stacks updated" not in out


def test_remove_deletes_the_stacks_seeds_outside_its_directory(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(project, capsys, "add", "db")[0] == 0
    assert (project / "python/common/db/seed.txt").read_text() == "python's db adapter\n"
    commit(project, "add db")
    code, out = run(project, capsys, "remove", "db")
    assert code == 0, out
    assert "  deleted python/common/db/seed.txt\n" in out
    assert not (project / "python/common").exists()  # the directories it leaves empty go too
    assert (project / "python/seed.txt").is_file()  # python's own seeds stay


def test_remove_needs_the_template_source(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answers = project / ".copier-answers.yml"
    text = "".join(
        line
        for line in answers.read_text().splitlines(keepends=True)
        if not line.startswith("_src_path")
    )
    answers.write_text(text)
    commit(project, "no source")
    code, out = run(project, capsys, "remove", "python")
    assert (code, out) == (
        1,
        (
            "dk: .copier-answers.yml has no _src_path/_commit: copier cannot render this repo's "
            "template\n"
        ),
    )


def test_a_render_that_fails_says_why(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    answers = project / ".copier-answers.yml"
    answers.write_text(answers.read_text().replace("_commit: v1.0.0", "_commit: v9.9.9"))
    commit(project, "an unknown version")
    code, out = run(project, capsys, "remove", "python")
    assert code == 1
    assert out.splitlines()[-1].startswith("dk: copier copy failed: ")
    assert git(project, "status", "--porcelain") == ""


def test_copier_missing_on_remove(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(Path(shutil.which("git") or "git").parent))
    with pytest.raises(StackError, match="copier is not on PATH"):
        stack.remove(project, "python")


def test_a_seed_already_gone_is_skipped(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(project, capsys, "add", "db")[0] == 0
    (project / "python/common/db/seed.txt").unlink()
    commit(project, "add db, drop its python seed")
    code, out = run(project, capsys, "remove", "db")
    assert code == 0, out
    assert "deleted" not in out


def test_an_edited_seed_is_left_with_a_warning(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(project, capsys, "add", "db")[0] == 0
    seed = project / "python/common/db/seed.txt"
    seed.write_text("python's db adapter, with the project's change\n")
    commit(project, "add db, edit its python seed")
    code, out = run(project, capsys, "remove", "db")
    assert code == 0, out
    assert "  python/common/db/seed.txt: edited, left; delete it by hand\n" in out
    assert seed.read_text() == "python's db adapter, with the project's change\n"
