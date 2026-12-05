"""`dk deps`: depends_on derived from imports; stale records and forbidden imports."""

import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from devkit_core import deps, facts, frontmatter
from devkit_core.cli import main
from devkit_core.facts import DkError, Layout
from tests.conftest import ANSWERS, PACKAGE, Writer, write

MODULES = f"python/src/{PACKAGE}/modules"
BODY = "# notes\n\nDesign notes stay byte for byte.\n"


def record(name: str, depends_on: str = "[]") -> str:
    return (
        f"---\nname: {name}\nsummary: The {name} module.  # keep\nowner: project\n"
        f"status: active\ndepends_on: {depends_on}\ninterfaces: [rest]\n---\n{BODY}"
    )


def add_module(put: Writer, name: str, files: dict[str, str], depends_on: str = "[]") -> None:
    put(f"{MODULES}/{name}/MODULE.md", record(name, depends_on))
    put(f"{MODULES}/{name}/__init__.py", "")
    for rel, text in files.items():
        put(f"{MODULES}/{name}/{rel}", text)


def run(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = main(["deps", *args, "--root", str(root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.fixture
def app(repo: Path, put: Writer) -> Path:
    """common, engine, and games importing engine through its ports and common freely."""
    add_module(put, "common", {"domain/clock.py": "import datetime\n"})
    add_module(put, "engine", {"ports/inbound.py": "class Run: ...\n"})
    add_module(
        put,
        "games",
        {
            "adapters/rest.py": (
                f"from {PACKAGE}.modules.engine.ports.inbound import Run\n"
                f"from {PACKAGE}.modules.common.domain import clock\n"
                f"from {PACKAGE}.modules.games.domain import model\n"
            ),
            "domain/model.py": "def later() -> None:\n    from pydantic import BaseModel\n",
        },
        depends_on="[engine]",
    )
    return repo


def test_a_synced_repo_checks_clean(app: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(app, capsys, "check") == (
        0,
        "deps: 3 module(s), every depends_on matches the imports\n",
    )


def test_show_lists_declared_and_actual(app: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (app / MODULES / "games" / "MODULE.md").write_text(record("games"))
    code, out = run(app, capsys, "show")
    assert code == 0
    assert "common: declares [], imports []\n" in out
    assert "games: declares [], imports [engine]  (differs: engine; run `make deps-sync`)" in out
    code, out = run(app, capsys, "show", "--module", "engine")
    assert out == "engine: declares [], imports []\n"


def test_an_undeclared_import_is_stale_and_sync_fixes_it(
    app: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    add_module(put, "scores", {"adapters/db.py": f"import {PACKAGE}.modules.games.ports\n"})
    code, out = run(app, capsys, "check")
    assert code == 1
    assert (
        f"{MODULES}/scores/MODULE.md: MODULE.md is stale for `scores` (imports ['games'] not "
        "declared; declares - not imported): run `make deps-sync`"
    ) in out
    code, out = run(app, capsys, "sync")
    assert code == 0
    assert out == f"{MODULES}/scores/MODULE.md: depends_on [] -> [games]\n"
    text = (app / MODULES / "scores" / "MODULE.md").read_text()
    assert text == record("scores", "[games]")  # comment, body and other keys untouched
    assert run(app, capsys, "sync") == (0, "deps: every depends_on already matches the imports\n")
    assert run(app, capsys, "check")[0] == 0


def test_a_declared_dependency_no_longer_imported_is_stale(
    app: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (app / MODULES / "engine" / "MODULE.md").write_text(record("engine", "[games]"))
    code, out = run(app, capsys, "check")
    assert code == 1
    assert "stale for `engine` (imports - not declared; declares ['games'] not imported)" in out


def test_sync_one_module_leaves_the_others(
    app: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    add_module(put, "a", {"x.py": f"from {PACKAGE}.modules.engine import ports\n"})
    add_module(put, "b", {"x.py": f"from {PACKAGE}.modules.engine import ports\n"})
    assert run(app, capsys, "sync", "--module", "a")[0] == 0
    assert "depends_on: [engine]" in (app / MODULES / "a" / "MODULE.md").read_text()
    assert "depends_on: []" in (app / MODULES / "b" / "MODULE.md").read_text()
    assert run(app, capsys, "check", "--module", "a")[0] == 0


def test_an_unknown_module(app: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(app, capsys, "sync", "--module", "nope")
    assert code == 1
    assert "dk: no module 'nope' with a MODULE.md under" in out
    assert "(common, engine, games)" in out


@pytest.mark.parametrize(
    ("rel", "code", "why"),
    [
        (
            "games/adapters/x.py",
            f"from {PACKAGE}.modules.engine.domain import model\n",
            "games reaches into engine.domain; go through engine.ports",
        ),
        (
            "common/adapters/x.py",
            f"import {PACKAGE}.modules.games.ports\n",
            "common imports module games; common stays generic",
        ),
        (
            "games/domain/x.py",
            f"from {PACKAGE}.modules.games.adapters import rest\n",
            "games.domain imports games.adapters; define a port in games/ports",
        ),
        (
            "games/ports/x.py",
            "from ..adapters import rest\n",
            "games.ports imports games.adapters",
        ),
        (
            "games/domain/x.py",
            "def f() -> None:\n    import sqlalchemy.orm\n",
            "games.domain imports sqlalchemy; domain is framework-free, move it to games/adapters",
        ),
        (
            "games/application/service.py",
            f"from {PACKAGE}.modules.games.adapters import rest\n",
            "games.application imports games.adapters; define a port in games/ports",
        ),
        (
            "games/ports/x.py",
            f"from {PACKAGE}.modules.games.application import service\n",
            "games.ports imports games.application",
        ),
        (
            "games/domain/x.py",
            "from ..application import service\n",
            "games.domain imports games.application",
        ),
        (
            "games/application/service.py",
            "from fastapi import APIRouter\n",
            (
                "games.application imports fastapi; application is framework-free, move it to "
                "games/adapters"
            ),
        ),
        (
            "games/adapters/x.py",
            f"from {PACKAGE}.modules.engine.application import service\n",
            "games reaches into engine.application; go through engine.ports",
        ),
    ],
    ids=[
        "internals",
        "common",
        "domain-adapters",
        "relative-ports-adapters",
        "framework",
        "application-adapters",
        "ports-application",
        "domain-application",
        "framework-in-application",
        "other-application",
    ],
)
def test_forbidden_imports_say_file_line_and_fix(
    app: Path,
    put: Writer,
    capsys: pytest.CaptureFixture[str],
    rel: str,
    code: str,
    why: str,
) -> None:
    put(f"{MODULES}/{rel}", code)
    result, out = run(app, capsys, "check")
    assert result == 1
    line = code.count("\n")
    assert f"{MODULES}/{rel}:{line}: {why}" in out


def test_the_application_layer_sits_between_ports_and_adapters(
    app: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    """application may import domain and ports; adapters and module.py may import application."""
    games = f"{PACKAGE}.modules.games"
    put(
        f"{MODULES}/games/application/service.py",
        f"from {games}.domain import model\nfrom {games}.ports import inbound\n"
        f"from {PACKAGE}.modules.engine.ports.inbound import Run\n",
    )
    put(f"{MODULES}/games/adapters/mcp.py", f"from {games}.application import service\n")
    put(f"{MODULES}/games/module.py", f"from {games}.application.service import Service\n")
    assert deps.LAYERS == {"domain": 0, "ports": 1, "application": 2, "adapters": 3}
    assert run(app, capsys, "check") == (
        0,
        "deps: 3 module(s), every depends_on matches the imports\n",
    )


def test_sync_cannot_fix_forbidden_imports(
    app: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put(f"{MODULES}/common/x.py", f"import {PACKAGE}.modules.games.ports\n")
    code, out = run(app, capsys, "sync")
    assert code == 1
    assert "common imports module games" in out


def test_cycles_are_reported(app: Path, put: Writer, capsys: pytest.CaptureFixture[str]) -> None:
    put(f"{MODULES}/engine/adapters/x.py", f"from {PACKAGE}.modules.games import ports\n")
    assert run(app, capsys, "sync")[0] == 1
    code, out = run(app, capsys, "check")
    assert code == 1
    assert "cycle between modules: engine -> games -> engine; break it with a port" in out


def test_relative_imports_resolve_from_init(app: Path, put: Writer) -> None:
    path = put(
        f"{MODULES}/games/ports/__init__.py", "from ..domain import model\nfrom . import x\n"
    )
    layout = Layout(facts.load(app))
    assert deps.imports(path, layout.src) == [
        (f"{PACKAGE}.modules.games.domain.model", 1),
        (f"{PACKAGE}.modules.games.ports.x", 2),
    ]


def test_a_module_outside_the_subset_is_an_error(
    app: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put(f"{MODULES}/engine/MODULE.md", "---\ndepends_on:\n- games\n---\n")
    code, out = run(app, capsys, "check")
    assert code == 1
    assert f"dk: {MODULES}/engine/MODULE.md:2: depends_on has no value" in out


def test_flat_layout(repo: Path, put: Writer) -> None:
    put(f"src/{PACKAGE}/modules/a/MODULE.md", record("a"))
    put(f"src/{PACKAGE}/modules/a/x.py", f"from {PACKAGE}.modules.b import ports\n")
    put(f"src/{PACKAGE}/modules/b/MODULE.md", record("b"))
    layout = Layout(facts.load(repo), "flat")
    assert deps.sync(layout, None) == 0
    assert deps.check(layout, None) == 0
    assert "depends_on: [b]" in (repo / "src" / PACKAGE / "modules" / "a" / "MODULE.md").read_text()


def test_where_in() -> None:
    assert deps.where_in("p.modules.a.domain.x", "p.modules") == ("a", "domain")
    assert deps.where_in("p.modules.a", "p.modules") == ("a", "")
    assert deps.where_in("p.modulesx.a", "p.modules") is None


def test_cycles_finds_each_loop() -> None:
    assert deps.cycles({"a": {"b"}, "b": {"a"}, "c": {"c"}, "d": set()}) == [
        "a -> b -> a",
        "c -> c",
    ]


names = st.sampled_from(["alpha", "beta", "gamma", "delta"])
graphs = st.dictionaries(names, st.sets(names), min_size=1)


@given(graphs, st.dictionaries(names, st.lists(names, unique=True)))
def test_sync_is_idempotent_and_leaves_check_clean(
    graph: dict[str, set[str]], declared: dict[str, list[str]]
) -> None:
    """Any import graph, any stale records: one sync makes them match, a second changes nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root / ".copier-answers.yml", ANSWERS)
        base = root / MODULES
        for name, targets in graph.items():
            listed = frontmatter.render_field([*declared.get(name, [])])
            write(base / name / "MODULE.md", record(name, listed))
            lines = [f"from {PACKAGE}.modules.{t} import ports\n" for t in sorted(targets)]
            write(base / name / "adapters" / "x.py", "".join(lines))
        layout = Layout(facts.load(root))
        deps.sync(layout, None)
        first = {name: (base / name / "MODULE.md").read_text() for name in graph}
        deps.sync(layout, None)
        assert {name: (base / name / "MODULE.md").read_text() for name in graph} == first
        graph_out = deps.scan(layout)
        for name in graph:
            text = first[name]
            assert text.endswith(BODY)
            fields = frontmatter.parse(text, name).fields
            assert fields["depends_on"] == sorted(graph_out.actual[name])
            assert fields["summary"] == f"The {name} module."
        # A module importing its own ports is no edge, so only real cycles fail the check.
        assert (deps.check(layout, None) == 0) is not bool(deps.cycles(graph_out.actual))


def test_a_missing_package_means_no_modules(layout: Layout) -> None:
    assert deps.modules(layout) == []
    with pytest.raises(DkError, match=r"\(none\)"):
        deps.analyse(layout, "x")
