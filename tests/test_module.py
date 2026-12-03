"""`dk module new|kinds`: real copier over kinds shaped like template-core's, registry, ruff.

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
from devkit_core.module import Kind, ModuleError, Options, Scaffold
from tests.conftest import PACKAGE, git, write

COPIER_YML = """\
# summary: a module serving the app's interfaces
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
worker:
  type: bool
  default: false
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
    f"{MODULE_DIR}/adapters/[% if worker %]tasks.py[% endif %]": "",
    f"{MODULE_DIR}/MODULE.md.tmpl": "---\nname: [[ name ]]\nowner: project\n---\n# [[ title ]]\n",
}
# A second kind with no inbound interface: no module.py, so nothing to register. It needs an app
# with the db stack, which its own validator says (dk keeps no table of kinds).
INTEGRATION = {
    "copier.yml": """\
# summary: a client for an external API, behind an outbound port
_templates_suffix: .tmpl
name:
  type: str
package_name:
  type: str
kind:
  type: str
  validator: "{% if kind != 'app' %}an integration belongs to an app{% endif %}"
stacks:
  type: yaml
  validator: "{% if 'db' not in stacks %}needs the db stack{% endif %}"
""",
    "src/{{ package_name }}/modules/{{ name }}/ports/outbound.py.tmpl": "STACKS = {{ stacks }}\n",
    "src/{{ package_name }}/modules/{{ name }}/MODULE.md.tmpl": "---\nname: {{ name }}\n---\n",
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
        write(stack / "scaffold" / "feature" / rel, text)
    for rel, text in INTEGRATION.items():
        write(stack / "scaffold" / "integration" / rel, text)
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
    Scaffold(Layout(facts.load(app))).add("notes", "", Options(db=True))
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
    with pytest.raises(
        ModuleError, match=r"no module kind 'feature'; this repo's kinds: none \(no <stack>/"
    ):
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
        Scaffold(Layout(facts.load(app))).copier(feature(app), "notes", "", {})


@pytest.mark.parametrize(("stderr", "message"), [("", "copier failed"), ("boom\nlast", "last")])
def test_other_copier_failures_are_its_last_line(
    app: Path, monkeypatch: pytest.MonkeyPatch, stderr: str, message: str
) -> None:
    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, "", stderr)

    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(ModuleError, match=f"^{message}$"):
        Scaffold(Layout(facts.load(app))).copier(feature(app), "notes", "", {})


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
    Scaffold(Layout(facts.load(app))).copier(feature(app), "notes", "", {})
    assert 'interfaces=["rest", "cli"]' in calls[0]


def test_a_core_only_repo_cannot_add_a_module(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / ".copier-answers.yml").write_text("project_name: infra\nstacks: [db]\n")
    assert main(["module", "new", "notes", "--root", str(repo)]) == 1
    assert "no module kind 'feature'; this repo's kinds: none" in capsys.readouterr().err


def feature(app: Path) -> Kind:
    (found,) = module.resolve(Layout(facts.load(app)), "feature", None)
    return found


def with_stacks(app: Path, *stacks: str) -> None:
    answers = app / ".copier-answers.yml"
    text = answers.read_text().replace("stacks:\n- python\n", "")
    answers.write_text(text + "stacks:\n" + "".join(f"- {s}\n" for s in stacks))


def test_kinds_lists_every_stacks_kinds(app: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with_stacks(app, "python", "web")
    write(app / "web" / "scaffold" / "page" / "copier.yml", "name:\n  type: str\n")
    assert main(["module", "kinds", "--root", str(app)]) == 0
    assert capsys.readouterr().out == (
        "python/feature      a module serving the app's interfaces\n"
        "python/integration  a client for an external API, behind an outbound port\n"
        "web/page\n"
    )


def test_kinds_when_there_are_none(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["module", "kinds", "--root", str(repo)]) == 0
    assert capsys.readouterr().out == "no module kinds (no <stack>/scaffold/<kind>/copier.yml)\n"


def test_the_module_records_its_kind_and_template_version(app: Path) -> None:
    Scaffold(Layout(facts.load(app))).add("notes", "")
    record = app / "python" / "src" / PACKAGE / "modules" / "notes" / "MODULE.md"
    assert record.read_text() == (
        "---\nname: notes\nowner: project\nscaffold: python/feature@v2.0.0\n---\n# Notes\n"
    )


def test_without_a_template_version_the_record_names_the_kind(app: Path) -> None:
    answers = app / ".copier-answers.yml"
    answers.write_text(answers.read_text().replace("_commit: v2.0.0\n", ""))
    Scaffold(Layout(facts.load(app))).add("notes", "")
    record = app / "python" / "src" / PACKAGE / "modules" / "notes" / "MODULE.md"
    assert "scaffold: python/feature\n" in record.read_text()


def test_worker_renders_the_tasks_adapter(app: Path) -> None:
    Scaffold(Layout(facts.load(app))).add("notes", "", Options(worker=True))
    tasks = app / "python" / "src" / PACKAGE / "modules" / "notes" / "adapters" / "tasks.py"
    assert tasks.is_file()


def test_a_kind_without_module_py_is_not_registered(
    app: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with_stacks(app, "python", "db")
    code = main(["module", "new", "github", "--kind", "integration", "--root", str(app)])
    assert code == 0, capsys.readouterr()
    package = app / "python" / "src" / PACKAGE
    assert (package / "modules/github/ports/outbound.py").read_text() == (
        "STACKS = ['python', 'db']\n"  # the repo's answers reach every kind
    )
    assert (
        "scaffold: python/integration@v2.0.0\n"
        in (package / "modules/github/MODULE.md").read_text()
    )
    assert (package / "registry.py").read_text() == REGISTRY
    assert capsys.readouterr().out.endswith(
        "module github: added; replace its placeholder, then `make check`\n"
    )


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ("", "stacks: needs the db stack"),
        ("kind: library\n", "kind: an integration belongs to an app"),
    ],
)
def test_a_kinds_own_validators_say_what_it_needs(
    app: Path, capsys: pytest.CaptureFixture[str], answers: str, message: str
) -> None:
    path = app / ".copier-answers.yml"
    path.write_text(path.read_text().replace("kind: app\n", "") + (answers or "kind: app\n"))
    assert main(["module", "new", "github", "--kind", "integration", "--root", str(app)]) == 1
    assert capsys.readouterr().err == f"dk: {message}\n"
    assert status(app) == " M .copier-answers.yml\n"  # only our edit


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (
            ["--kind", "role"],
            (
                "no module kind 'role'; this repo's kinds: python/feature, python/integration, "
                "web/feature"
            ),
        ),
        (["--stack", "db"], "no module kind 'db/feature'; this repo's kinds:"),
    ],
    ids=["unknown", "not-in-that-stack"],
)
def test_the_kind_must_exist(
    web: Path, capsys: pytest.CaptureFixture[str], argv: list[str], message: str
) -> None:
    assert main(["module", "new", "notes", *argv, "--root", str(web)]) == 1
    assert message in capsys.readouterr().err
    assert status(web) == ""


# --- full-stack modules: a kind in python and web --------------------------------------------

# Shaped like template-core's web/scaffold/feature: its own snake_case validator, PascalCase made
# from NAME, a module under src/modules/<name>/, no MODULE.md.
WEB_KIND = {
    "copier.yml": """\
# summary: the module's web half: a page over its API
_templates_suffix: .tmpl
name:
  type: str
  validator: "{% if not (name | regex_search('^[a-z][a-z0-9_]*$')) %}snake_case only{% endif %}"
description:
  type: str
  default: "{{ name }} page."
""",
    "src/modules/{{ name }}/index.ts.tmpl": 'export const description = "{{ description }}";\n',
}
WEB_HALF = "web/src/modules/notes/index.ts"
PY_HALF = f"python/src/{PACKAGE}/modules/notes/module.py"


@pytest.fixture
def web(app: Path) -> Path:
    """The app with a web stack whose feature kind sits beside python's."""
    with_stacks(app, "python", "web")
    for rel, text in WEB_KIND.items():
        write(app / "web" / "scaffold" / "feature" / rel, text)
    git(app, "add", "-A")
    git(app, "commit", "--quiet", "-m", "web")
    return app


def test_a_full_stack_kind_renders_every_stacks_half(
    web: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["module", "new", "notes", "--description", "Notes.", "--root", str(web)])
    assert code == 0, capsys.readouterr()
    assert (web / PY_HALF).is_file()
    assert (web / WEB_HALF).read_text() == 'export const description = "Notes.";\n'
    assert not (web / "web/src/modules/notes/MODULE.md").exists()  # the module's is python's
    out = capsys.readouterr().out
    assert out.index("python/src") < out.index("web/src/modules/notes")  # python first
    assert "module notes: added and registered" in out


@pytest.mark.parametrize(
    ("stack", "half", "other"), [("web", WEB_HALF, PY_HALF), ("python", PY_HALF, WEB_HALF)]
)
def test_stack_limits_it_to_one_half(web: Path, stack: str, half: str, other: str) -> None:
    assert main(["module", "new", "notes", "--stack", stack, "--root", str(web)]) == 0
    assert (web / half).is_file()
    assert not (web / other).exists()


def test_a_refusal_from_either_half_writes_nothing(
    web: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every kind renders into scratch first: web's validator refuses, so python writes nothing."""
    config = web / "web/scaffold/feature/copier.yml"
    config.write_text(config.read_text().replace("snake_case only", "web refuses"))
    config.write_text(config.read_text().replace("^[a-z][a-z0-9_]*$", "^zzz$"))
    git(web, "commit", "--quiet", "-am", "a strict web kind")
    assert main(["module", "new", "notes", "--root", str(web)]) == 1
    assert capsys.readouterr().err == "dk: name: web refuses\n"
    assert status(web) == ""


def test_an_existing_web_half_refuses_the_module(
    web: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(web / "web/src/modules/notes/old.ts", "")
    git(web, "add", "-A")
    git(web, "commit", "--quiet", "-m", "an old web module")
    assert main(["module", "new", "notes", "--root", str(web)]) == 1
    assert "module 'notes' already exists (web/src/modules/notes)" in capsys.readouterr().err
    assert status(web) == ""


def test_a_rendered_file_never_overwrites_one(
    web: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(web / "web/scaffold/feature/src/shared.ts.tmpl", "")
    write(web / "web/src/shared.ts", "// the project's\n")
    git(web, "add", "-A")
    git(web, "commit", "--quiet", "-m", "a kind that also writes a shared file")
    assert main(["module", "new", "notes", "--root", str(web)]) == 1
    assert "module 'notes' would overwrite web/src/shared.ts" in capsys.readouterr().err
    assert status(web) == ""


def test_the_web_half_is_formatted_by_its_prettier(
    web: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    formatted: list[tuple[str, str]] = []
    monkeypatch.setattr(
        module, "prettier", lambda _layout, stack, name: formatted.append((stack, name))
    )
    assert main(["module", "new", "notes", "--root", str(web)]) == 0
    assert formatted == [("web", "notes")]


def test_prettier_runs_only_when_the_stack_has_it(
    web: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(module.subprocess, "run", run)
    layout = Layout(facts.load(web))
    module.prettier(layout, "web", "notes")
    assert ran == []  # not installed: `make setup` has not run pnpm yet
    write(web / "web/node_modules/.bin/prettier", "")
    module.prettier(layout, "web", "notes")
    assert ran == [
        ["pnpm", "--dir", "web", "exec", "prettier", "--write", "--log-level", "warn",
         "src/modules/notes"],
    ]  # fmt: skip


def test_a_web_only_repo_adds_its_half(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """No python stack: no package_name, no registry; the web kind needs neither."""
    (repo / ".copier-answers.yml").write_text("project_name: site\nkind: app\nstacks:\n- web\n")
    for rel, text in WEB_KIND.items():
        write(repo / "web" / "scaffold" / "feature" / rel, text)
    code = main(["module", "new", "notes", "--root", str(repo)])
    assert code == 0, capsys.readouterr()
    assert (repo / WEB_HALF).is_file()
    assert capsys.readouterr().out.endswith(
        "module notes: added; replace its placeholder, then `make check`\n"
    )


def test_kinds_lists_the_web_kind(web: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["module", "kinds", "--root", str(web)]) == 0
    assert (
        "web/feature         the module's web half: a page over its API\n"
        in capsys.readouterr().out
    )


def test_remove_deletes_every_stacks_half(web: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["module", "new", "notes", "--root", str(web)]) == 0
    main(["module", "remove", "notes", "--root", str(web)])  # REPO.md's index: not this test's
    assert not (web / "web/src/modules/notes").exists()
    assert not (web / PY_HALF).exists()
    assert "  web/src/modules/notes\n" in capsys.readouterr().out


def test_remove_keep_code_keeps_the_web_half(web: Path) -> None:
    assert main(["module", "new", "notes", "--root", str(web)]) == 0
    main(["module", "remove", "notes", "--keep-code", "--root", str(web)])
    assert (web / WEB_HALF).is_file()


def test_remove_in_a_web_only_repo(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / ".copier-answers.yml").write_text("project_name: site\nkind: app\nstacks:\n- web\n")
    write(repo / WEB_HALF, "")
    main(["module", "remove", "notes", "--root", str(repo)])
    assert not (repo / "web/src/modules/notes").exists()
    main(["module", "remove", "notes", "--root", str(repo)])  # idempotent
    assert "module notes: already removed (nothing to do)" in capsys.readouterr().out
    assert main(["module", "remove", "No-Thing", "--root", str(repo)]) == 1
