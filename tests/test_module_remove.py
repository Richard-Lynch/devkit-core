"""`dk module remove`: code, tests and registry lines gone, idempotent, the index rewritten."""

from pathlib import Path

import pytest

from devkit_core import facts
from devkit_core.cli import main
from devkit_core.facts import Layout
from devkit_core.module import ModuleError, Scaffold
from tests.conftest import PACKAGE, git, write

# registry.py as template-core renders it with the example (Ruff wraps hello's import), plus a
# module `dk module new` added (its one-line import).
REGISTRY = f'''\
"""Every module the app serves, in the order clients list them. ``make module`` adds new ones.

Seeded by template-core: yours.
"""

from {PACKAGE}.module import Module
from {PACKAGE}.modules.hello.module import (
    build_module as build_hello,
)
from {PACKAGE}.modules.notes.module import build_module as build_notes

# module:imports (`make module` adds an import above this line)


def build_modules() -> tuple[Module, ...]:
    """Build every module with its real adapters."""
    return (
        build_hello(),
        build_notes(),
        # module:modules (`make module` adds a call above this line)
    )
'''
WITHOUT_HELLO = REGISTRY.replace(
    f"from {PACKAGE}.modules.hello.module import (\n    build_module as build_hello,\n)\n", ""
).replace("        build_hello(),\n", "")
REPO_MD = """\
---
name: demo-proj
summary: A demo.
owner: project
stacks: [python]
entrypoints: [make]
---
# demo-proj

<!-- dk:index:start -->
<!-- dk:index:end -->
"""


def purpose(name: str) -> str:
    return (
        f"---\nname: {name}\npurpose: {name}.\nowner: project\ncommitted: true\n"
        f"contents: [src]\n---\n# {name}\n"
    )


def module_md(name: str, depends_on: str = "[]") -> str:
    return (
        f"---\nname: {name}\nsummary: The {name} module.\nowner: project\nstatus: active\n"
        f"depends_on: {depends_on}\ninterfaces: [mcp]\n---\n# {name}\n"
    )


def build(root: Path, stack: str = "python") -> Path:
    """An app with modules common, hello and notes, its docs valid and the index written."""
    base = root / stack if stack else root
    package = base / "src" / PACKAGE
    write(package / "registry.py", REGISTRY)
    write(package / "main.py", f"from {PACKAGE}.registry import build_modules\n")
    for name in ("common", "hello", "notes"):
        write(package / "modules" / name / "MODULE.md", module_md(name))
        write(package / "modules" / name / "module.py", "def build_module() -> None: ...\n")
        write(base / "tests" / "modules" / name / "test_service.py", "")
    write(root / "REPO.md", REPO_MD)
    for top in ("python",) if stack else ("src", "tests"):
        write(root / top / "PURPOSE.md", purpose(top))
    git(root, "add", "-A")
    layout = Layout(facts.load(root), "stack" if stack else "flat")
    assert main(["docs", "index", "--root", str(root), "--layout", layout.name]) == 0
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "app")
    return package


@pytest.fixture
def package(repo: Path) -> Path:
    return build(repo)


def remove(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = main(["module", "remove", *args, "--root", str(root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_removes_code_tests_and_registration(
    repo: Path, package: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = remove(repo, capsys, "hello")
    assert code == 0, out
    assert not (package / "modules" / "hello").exists()
    assert not (repo / "python" / "tests" / "modules" / "hello").exists()
    assert (package / "registry.py").read_text() == WITHOUT_HELLO
    assert out == (
        "  python/src/demo_proj/modules/hello\n"
        "  python/tests/modules/hello\n"
        "  python/src/demo_proj/registry.py\n"
        "module hello: removed\n"
        "REPO.md: index rewritten\n"
    )
    assert "hello" not in (repo / "REPO.md").read_text()
    assert main(["docs", "check", "--root", str(repo)]) == 0  # lint is not left stale


def test_is_idempotent(repo: Path, package: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert remove(repo, capsys, "hello")[0] == 0
    assert remove(repo, capsys, "hello") == (
        0,
        "module hello: already removed (nothing to do)\nREPO.md: index up to date\n",
    )
    assert (package / "registry.py").read_text() == WITHOUT_HELLO


def test_finishes_what_copier_started(
    repo: Path, package: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The template turning its example off deletes hello/ but not the project's registry.py."""
    for path in (package / "modules" / "hello", repo / "python" / "tests" / "modules" / "hello"):
        for file in path.iterdir():
            file.unlink()
        path.rmdir()
    code, out = remove(repo, capsys, "hello")
    assert code == 0, out
    assert out == (
        "  python/src/demo_proj/registry.py\nmodule hello: removed\nREPO.md: index rewritten\n"
    )
    assert (package / "registry.py").read_text() == WITHOUT_HELLO


def test_keep_code_only_unregisters(
    repo: Path, package: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = remove(repo, capsys, "notes", "--keep-code")
    assert code == 0, out
    assert "module notes: removed; its code is kept\n" in out
    assert (package / "modules" / "notes" / "module.py").is_file()
    assert (repo / "python" / "tests" / "modules" / "notes").is_dir()
    registry = (package / "registry.py").read_text()
    assert "notes" not in registry
    assert "build_hello()," in registry


def test_flat_layout(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    package = build(repo, stack="")
    code = main(["module", "remove", "hello", "--root", str(repo), "--layout", "flat"])
    assert code == 0, capsys.readouterr()
    assert not (package / "modules" / "hello").exists()
    assert not (repo / "tests" / "modules" / "hello").exists()
    assert (package / "registry.py").read_text() == WITHOUT_HELLO


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("common", "dk: module 'common' is shared by every module and cannot be removed"),
        ("../hello", "dk: NAME must be a module name (snake_case)"),
        ("", "dk: NAME must be a module name (snake_case)"),
    ],
    ids=["common", "a-path", "empty"],
)
def test_refuses_in_one_line_and_changes_nothing(
    repo: Path, package: Path, capsys: pytest.CaptureFixture[str], name: str, message: str
) -> None:
    code, out = remove(repo, capsys, name)
    assert code == 1
    assert out.startswith(message)
    assert len(out.strip().splitlines()) == 1
    assert git(repo, "status", "--porcelain") == ""


def test_refuses_a_module_another_imports(
    repo: Path, package: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(package / "modules" / "notes" / "adapters" / "x.py", f"import {PACKAGE}.modules.hello\n")
    code, out = remove(repo, capsys, "hello")
    assert code == 1
    assert out == (
        "dk: module 'hello' is imported by notes (see `make deps`); remove those imports first\n"
    )
    assert (package / "modules" / "hello").is_dir()
    assert (package / "registry.py").read_text() == REGISTRY


def test_a_module_that_does_not_parse_is_named(
    repo: Path, package: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(package / "modules" / "notes" / "bad.py", "def (\n")
    code, out = remove(repo, capsys, "hello")
    assert code == 1
    assert out.startswith("dk: python/src/demo_proj/modules/notes/bad.py:1: ")
    assert out.endswith("; fix it before removing a module\n")


@pytest.mark.parametrize(
    ("registry", "message"),
    [
        (
            REGISTRY.replace("# module:modules", "# gone"),
            "registry.py must contain '# module:modules' exactly once",
        ),
        (
            REGISTRY.replace("build_hello(),", "build_hello(clock=None),"),
            (
                "python/src/demo_proj/registry.py:18: still uses build_hello after removing its "
                "`hello` lines; edit registry.py by hand"
            ),
        ),
        (REGISTRY + "def (\n", "python/src/demo_proj/registry.py:22: invalid syntax"),
    ],
    ids=["no-marker", "hand-edited-call", "syntax-error"],
)
def test_a_registry_dk_cannot_edit_changes_nothing(
    repo: Path, package: Path, capsys: pytest.CaptureFixture[str], registry: str, message: str
) -> None:
    (package / "registry.py").write_text(registry)
    git(repo, "commit", "--quiet", "-am", "edited")
    code, out = remove(repo, capsys, "hello")
    assert code == 1
    assert message in out
    assert (package / "modules" / "hello").is_dir()
    assert git(repo, "status", "--porcelain") == ""


def test_an_app_from_before_modules_is_told_so(repo: Path, package: Path) -> None:
    (package / "registry.py").unlink()
    with pytest.raises(ModuleError, match="predates modules"):
        Scaffold(Layout(facts.load(repo))).remove("hello")


def test_other_import_forms_are_removed_too(repo: Path, package: Path) -> None:
    registry = package / "registry.py"
    registry.write_text(
        REGISTRY.replace(
            "# module:imports",
            f"import {PACKAGE}.modules.hello.extra\nfrom {PACKAGE}.modules import hello\n"
            "# module:imports",
        )
    )
    Scaffold(Layout(facts.load(repo))).remove("hello", keep_code=True)
    assert registry.read_text() == WITHOUT_HELLO


def test_a_core_only_repo_has_no_modules(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / ".copier-answers.yml").write_text("project_name: infra\nstacks: [db]\n")
    code, out = remove(repo, capsys, "hello")
    assert code == 1
    assert "has no package_name: this command works on the python stack" in out
