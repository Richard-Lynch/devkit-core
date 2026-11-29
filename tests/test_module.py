"""`dk module new`: real copier over a scaffold shaped like template-core's, registry markers, ruff.

Ruff is stubbed (it runs through the project's `uv run`, which a throwaway repo has none of); copier
is real: the devcontainer has it on PATH, as generated repos' devcontainers do.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from devkit_core import facts, module
from devkit_core.cli import main
from devkit_core.facts import Layout
from devkit_core.module import ModuleError, Scaffold
from tests.conftest import PACKAGE, git, write

COPIER_YML = """\
_min_copier_version: "9.19"
_templates_suffix: .tmpl
_envops:
  block_start_string: "[%"
  block_end_string: "%]"
  variable_start_string: "[["
  variable_end_string: "]]"
  comment_start_string: "[#"
  comment_end_string: "#]"
  keep_trailing_newline: true

name:
  type: str
  validator: >-
    [% if not (name | regex_search('^[a-z][a-z0-9]*(_[a-z0-9]+)*$')) %]snake_case only, e.g. notes
    [%- elif name in ['class', 'module', 'modules'] %][[ name ]] is reserved[% endif %]
title:
  type: str
  default: "[[ name.split('_') | map('capitalize') | join(' ') ]]"
  when: false
description:
  type: str
  default: "[[ title ]] tools."
  validator: >-
    [% if not description or '"' in description %]one non-empty line without double quotes
    [%- endif %]
package_name:
  type: str
db:
  type: bool
  default: false
interfaces:
  type: yaml
  default: [rest, mcp]
"""
MODULE_DIR = "src/[[ package_name ]]/modules/[[ name ]]"
SCAFFOLD = {
    "copier.yml": COPIER_YML,
    "src/[[ package_name ]]/modules/[[ name ]]/__init__.py": "",
    f"{MODULE_DIR}/module.py.tmpl": 'DESCRIPTION = "[[ description ]]"\n',
    "src/[[ package_name ]]/modules/[[ name ]]/adapters/[% if db %]db.py[% endif %]": "",
    f"{MODULE_DIR}/adapters/[% if 'mcp' in interfaces %]mcp.py[% endif %]": "",
    f"{MODULE_DIR}/adapters/[% if 'rest' in interfaces %]rest.py[% endif %]": "",
    "tests/modules/[[ name ]]/test_mcp.py.tmpl": "def test_[[ name ]]() -> None: ...\n",
}
REGISTRY = """\
from demo_proj.modules.hello.module import build_module as build_hello
# module:imports


def build_modules() -> list[object]:
    return [
        build_hello(),
        # module:modules
    ]
"""


def needs_copier() -> None:
    if shutil.which("copier") is None:  # pragma: no cover - the devcontainer has it
        pytest.fail("copier must be on PATH (run the tests through `make`)")


@pytest.fixture
def app(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An app in the stack layout, committed, with ruff stubbed."""
    needs_copier()
    stack = repo / "python"
    for rel, text in SCAFFOLD.items():
        write(stack / "scaffold" / "module" / rel, text)
    write(stack / "src" / PACKAGE / "registry.py", REGISTRY)
    write(stack / "src" / PACKAGE / "main.py", "from demo_proj.registry import build_modules\n")
    write(stack / "src" / PACKAGE / "modules" / "hello" / "module.py", "")
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "app")
    formatted: list[list[Path]] = []
    monkeypatch.setattr(Scaffold, "ruff", lambda _self, paths: formatted.append(paths))
    return repo


def status(root: Path) -> str:
    return git(root, "status", "--porcelain", "--untracked-files=all")


def test_adds_a_registered_module(app: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        ["module", "new", "probe_notes", "--description", "It's $0: free.", "--root", str(app)]
    )
    assert code == 0, capsys.readouterr()
    package = app / "python" / "src" / PACKAGE
    assert (package / "modules" / "probe_notes" / "module.py").read_text() == (
        'DESCRIPTION = "It\'s $0: free."\n'
    )
    assert (app / "python" / "tests" / "modules" / "probe_notes" / "test_mcp.py").is_file()
    assert not (package / "modules" / "probe_notes" / "adapters" / "db.py").exists()
    registry = (package / "registry.py").read_text()
    assert (
        "from demo_proj.modules.probe_notes.module import build_module as build_probe_notes\n"
        "# module:imports\n"
    ) in registry
    assert "        build_probe_notes(),\n        # module:modules\n" in registry
    assert not (app / "python" / module.ANSWERS_FILE).exists()  # one-shot: no answers file
    assert "module probe_notes: added and registered" in capsys.readouterr().out


def test_without_a_description_the_module_gets_its_own_default(app: Path) -> None:
    """Not the repo's: copier must not read .copier-answers.yml as this template's answers."""
    Scaffold(Layout(facts.load(app))).add("probe_notes", "")
    module_py = app / "python" / "src" / PACKAGE / "modules" / "probe_notes" / "module.py"
    assert module_py.read_text() == 'DESCRIPTION = "Probe Notes tools."\n'


def test_db_renders_the_database_adapter(app: Path) -> None:
    Scaffold(Layout(facts.load(app))).add("notes", "", db=True)
    assert (app / "python" / "src" / PACKAGE / "modules" / "notes" / "adapters" / "db.py").is_file()


def test_ruff_formats_what_was_written(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    formatted: list[list[Path]] = []
    monkeypatch.setattr(Scaffold, "ruff", lambda _self, paths: formatted.append(paths))
    Scaffold(Layout(facts.load(app))).add("notes", "")
    stack = app / "python"
    assert formatted == [
        [
            stack / "src" / PACKAGE / "modules" / "notes",
            stack / "tests" / "modules" / "notes",
            stack / "src" / PACKAGE / "registry.py",
        ]
    ]


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["Notes"], "name: snake_case only"),
        (["class"], "name: class is reserved"),
        (["hello"], "module 'hello' already exists (python/src/demo_proj/modules/hello)"),
        (["notes", "--description", 'Say "hi".'], "description: one non-empty line"),
        ([""], "NAME is required"),
    ],
    ids=["not-snake-case", "reserved", "exists", "quoted-description", "empty-name"],
)
def test_a_bad_request_says_why_and_writes_nothing(
    app: Path, capsys: pytest.CaptureFixture[str], argv: list[str], message: str
) -> None:
    assert main(["module", "new", *argv, "--root", str(app)]) == 1
    err = capsys.readouterr().err
    assert message in err
    assert len(err.strip().splitlines()) == 1  # one line saying why, not copier's stack
    assert status(app) == ""


def test_a_registry_without_its_markers_writes_nothing(
    app: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry = app / "python" / "src" / PACKAGE / "registry.py"
    registry.write_text(REGISTRY.replace("# module:modules", "# gone"))
    assert main(["module", "new", "notes", "--root", str(app)]) == 1
    assert "registry.py must contain '# module:modules' exactly once" in capsys.readouterr().err
    assert status(app) == " M python/src/demo_proj/registry.py\n"  # only our edit


@pytest.mark.parametrize("change", ["no-registry", "main-ignores-registry"])
def test_an_app_from_before_modules_is_told_so(
    app: Path, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    package = app / "python" / "src" / PACKAGE
    if change == "no-registry":
        (package / "registry.py").unlink()
    else:
        (package / "main.py").write_text('"""An app from before modules."""\n')
    assert main(["module", "new", "notes", "--root", str(app)]) == 1
    assert "predates modules" in capsys.readouterr().err
    assert len(status(app).splitlines()) == 1  # only our edit


def test_no_scaffold(app: Path) -> None:
    shutil.rmtree(app / "python" / "scaffold")
    with pytest.raises(ModuleError, match=r"no module scaffold at python/scaffold/module"):
        Scaffold(Layout(facts.load(app))).add("notes", "")


def test_flat_layout(app: Path) -> None:
    """The pre-v2 layout: package, tests and scaffold at the root."""
    for name in ("src", "scaffold"):
        (app / "python" / name).rename(app / name)
    Scaffold(Layout(facts.load(app), "flat")).add("notes", "")
    assert (app / "src" / PACKAGE / "modules" / "notes" / "module.py").is_file()
    assert (app / "tests" / "modules" / "notes" / "test_mcp.py").is_file()


def test_copier_missing(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(*_: object, **__: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(ModuleError, match="copier is not on PATH"):
        Scaffold(Layout(facts.load(app))).copier("notes", "", db=False)


@pytest.mark.parametrize(("stderr", "message"), [("", "copier failed"), ("boom\nlast", "last")])
def test_other_copier_failures_are_its_last_line(
    app: Path, monkeypatch: pytest.MonkeyPatch, stderr: str, message: str
) -> None:
    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, "", stderr)

    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(ModuleError, match=f"^{message}$"):
        Scaffold(Layout(facts.load(app))).copier("notes", "", db=False)


def test_ruff_runs_in_the_project_venv(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.undo()
    monkeypatch.setattr(module.subprocess, "run", run)
    Scaffold(Layout(facts.load(app))).ruff([app / "x.py"])
    uv = ["uv", "run", "--directory", str(app / "python"), "ruff"]
    assert calls == [
        [*uv, "check", "--fix", "--select", "I", "--quiet", str(app / "x.py")],
        [*uv, "format", "--quiet", str(app / "x.py")],
    ]


def adapters(root: Path, name: str) -> list[str]:
    base = root / "python" / "src" / PACKAGE / "modules" / name / "adapters"
    return sorted(path.name for path in base.iterdir())


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("interfaces:\n- rest\n", ["rest.py"]),
        ("interfaces:\n- mcp\n- rest\n", ["mcp.py", "rest.py"]),
        ("interfaces: []\n", []),
        ("", ["mcp.py", "rest.py"]),  # no answer: the scaffold's own default
    ],
    ids=["rest-only", "both", "none", "unanswered"],
)
def test_the_module_serves_the_apps_interfaces(app: Path, answer: str, expected: list[str]) -> None:
    answers = app / ".copier-answers.yml"
    answers.write_text(answers.read_text() + answer)
    Scaffold(Layout(facts.load(app))).add("notes", "")
    assert adapters(app, "notes") == expected


def test_interfaces_go_to_copier_as_a_yaml_list(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answers = app / ".copier-answers.yml"
    answers.write_text(answers.read_text() + "interfaces:\n- rest\n- cli\n")
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(module.subprocess, "run", run)
    Scaffold(Layout(facts.load(app))).copier("notes", "", db=False)
    assert 'interfaces=["rest", "cli"]' in calls[0]


def test_a_core_only_repo_cannot_add_a_module(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / ".copier-answers.yml").write_text("project_name: infra\nstacks: [db]\n")
    assert main(["module", "new", "notes", "--root", str(repo)]) == 1
    assert "has no package_name: this command works on the python stack" in capsys.readouterr().err
