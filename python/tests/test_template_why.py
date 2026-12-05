"""`dk template-why`: real copier over a tiny template shaped like template-core's markers.

The template (tagged v2.0.0) has an owned Makefile, seeded README.md and project.mk (the two
marker spellings), a headerless owned lock file, the python stack's hello example and a headerless
module file; a project is copied from it and committed.
"""

import subprocess
from pathlib import Path

import pytest

from devkit_core import template_why
from devkit_core.cli import main
from devkit_core.facts import DkError
from tests.conftest import git, write

COPIER_YML = """\
_subdirectory: template
project_name:
  type: str
  default: demo-proj
package_name:
  type: str
  default: demo_proj
kind:
  type: str
  default: app
stacks:
  type: str
  multiselect: true
  choices: [python, db]
  default: [python]
"""
PKG = "python/src/demo_proj"
FILES = {
    "copier.yml": COPIER_YML,
    "template/{{_copier_conf.answers_file}}.jinja": "{{ _copier_answers|to_nice_yaml }}",
    "template/Makefile": "# managed by template-core: `make` lists targets.\nall:\n",
    "template/README.md.jinja": "<!-- Seeded by template-core: this file is yours. -->\n# x\n",
    "template/project.mk": "# This project's targets (seeded by template-core; yours).\n",
    "template/.devcontainer/devcontainer-lock.json": '{"features": {}}\n',
    "template/python/src/{{ package_name }}/modules/hello/module.py": "HELLO = 1\n",
    "template/python/src/{{ package_name }}/modules/common/clock.py": "CLOCK = 1\n",
    "template/python/tests/modules/hello/test_x.py": "X = 1\n",
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    template = tmp_path / "template"
    for rel, text in FILES.items():
        write(template / rel, text)
    git(template, "init", "--quiet", "-b", "main")
    git(template, "add", "-A")
    git(template, "commit", "--quiet", "-m", "v2")
    git(template, "tag", "v2.0.0")
    root = tmp_path / "demo-proj"
    copy = ["copier", "copy", "--defaults", "--quiet", "--vcs-ref", "v2.0.0"]
    template_why.subprocess.run([*copy, str(template), str(root)], check=True)
    git(root, "init", "--quiet", "-b", "main")
    return root


def why(root: Path, capsys: pytest.CaptureFixture[str], *files: str) -> str:
    assert main(["template-why", "--root", str(root), *(str(root / f) for f in files)]) == 0
    return capsys.readouterr().out


def test_owned_by_its_header_in_the_core(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert why(project, capsys, "Makefile") == (
        "Makefile\n"
        "  owner: owned (its header says managed by template-core)\n"
        "  layer: core\n"
        "  template version: v2.0.0\n"
        "  local copy: matches the template\n"
    )


def test_seeded_by_either_spelling(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = why(project, capsys, "README.md", "project.mk")
    assert out.count("  owner: seeded (its header says Seeded by template-core") == 2
    assert "local copy" not in out


def test_the_hello_module_is_an_example_in_its_stack(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = why(
        project,
        capsys,
        f"{PKG}/modules/hello/module.py",
        "python/tests/modules/hello/test_x.py",
    )
    assert out.count("  owner: example (the hello example") == 2
    assert out.count("  layer: python\n") == 2


def test_a_new_file_is_the_projects(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(project / PKG / "modules/notes/x.py", "X = 1\n")
    out = why(project, capsys, f"{PKG}/modules/notes/x.py")
    assert "  owner: project (not in the template)\n  layer: python\n" in out


def test_a_headerless_file_the_template_renders_is_owned(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = why(
        project, capsys, ".devcontainer/devcontainer-lock.json", f"{PKG}/modules/common/clock.py"
    )
    assert out.count("  owner: owned (the template renders it; no seeded marker)") == 2
    assert "  layer: core\n" in out
    assert "  layer: python\n" in out


def test_an_edited_owned_file_will_conflict(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / ".devcontainer/devcontainer-lock.json").write_text("{}\n")
    (project / "Makefile").unlink()
    out = why(project, capsys, ".devcontainer/devcontainer-lock.json", "Makefile")
    assert "  local copy: edited locally: an update will conflict\n" in out
    assert "  local copy: deleted locally: an update brings it back\n" in out


def test_without_copier_the_markers_still_answer(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", str(project / "nothing-here"))
    out = why(project, capsys, "Makefile", ".devcontainer/devcontainer-lock.json")
    assert "Makefile\n  owner: owned (its header" in out
    assert "  local copy: not compared (render skipped)\n" in out
    assert "  owner: project (no header marker; the render was skipped)" in out
    assert out.endswith(
        "render skipped (copier is not on PATH (the devcontainer has it)): "
        "owners from header markers only\n"
    )


def test_a_failed_render_is_skipped_with_its_exit_code(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answers = project / ".copier-answers.yml"
    answers.write_text(answers.read_text().replace("_commit: v2.0.0", "_commit: v9.9.9"))
    out = why(project, capsys, "README.md")
    assert "  owner: seeded" in out
    assert "  template version: v9.9.9\n" in out
    assert "render skipped (copier failed (exit " in out


def test_answers_without_a_commit_skip_the_render(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answers = project / ".copier-answers.yml"
    answers.write_text(answers.read_text().replace("_commit: v2.0.0\n", ""))
    out = why(project, capsys, "Makefile")
    assert "  template version: unknown\n" in out
    assert "render skipped (.copier-answers.yml has no _commit or _src_path)" in out


def test_a_marker_below_the_header_is_prose(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "docs/notes.md", "# notes\n\n\n\n\nFiles managed by template-core are...\n")
    out = why(project, capsys, "docs/notes.md")
    assert "  owner: project (not in the template)\n" in out


def test_the_earlier_marker_wins() -> None:
    assert template_why.marker("# seeded by template-core; managed by template-core\n") == "seeded"
    assert template_why.marker("# managed by template-core (seeded by template-core)\n") == "owned"
    assert template_why.marker("x\n" * 5 + "# managed by template-core\n") is None


def test_paths_are_relative_to_the_cwd(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(project / ".devcontainer")
    assert main(["template-why", "--root", str(project), "../Makefile"]) == 0
    assert capsys.readouterr().out.startswith("Makefile\n  owner: owned")


def test_a_path_outside_the_repo_is_refused(project: Path, tmp_path: Path) -> None:
    with pytest.raises(DkError, match=r"^/\S+/elsewhere: outside the repo "):
        template_why.main(project, [str(tmp_path / "elsewhere")])


def test_copier_is_given_the_answers_without_its_own_keys(project: Path) -> None:
    known = template_why.facts.load(project)
    assert "_commit" not in template_why.data(known)
    assert '"package_name": "demo_proj"' in template_why.data(known)


def test_a_failed_render_never_shows_copiers_output(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Copier's error can name the template URL with its credentials; the reason must not."""

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        stderr = "fatal: https://user:p@ss@s3cr3t@github.com/o/t.git: 403"
        return subprocess.CompletedProcess(argv, 128, "", stderr)

    monkeypatch.setattr(template_why.subprocess, "run", run)
    answers = repo / ".copier-answers.yml"
    answers.write_text(
        answers.read_text() + "_src_path: https://user:p@ss@s3cr3t@github.com/o/t.git\n"
    )
    found = template_why.render(template_why.facts.load(repo), repo / "out")
    assert found.root is None
    assert found.skipped == "copier failed (exit 128)"
