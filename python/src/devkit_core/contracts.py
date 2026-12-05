"""Every outbound adapter runs its port's contract suite (part of `dk deps check`).

For each module M with a `ports/outbound.py`:

1. its ports are the top-level classes there with `Protocol` among their bases;
2. its implementations are the classes in `adapters/*.py` and `tests/modules/M/fakes.py` that
   subclass one of those ports, imported by name (`from <pkg>.modules.M.ports.outbound import P`).
   A structural implementation (one that does not subclass the port) is invisible to the check;
3. its suites are the classes in `tests/modules/M/contract.py` that subclass `ContractSuite`
   (`from tests.outbound import ContractSuite`, template-core's owned helper);
4. a test class in `tests/modules/M/test_*.py` runs implementation C when it subclasses one of
   those suites and its body says `implementation = C`, with C imported from the file that defines
   it. (`ContractSuite` asserts at run time that the `port` fixture is an `implementation`.)

An implementation no test runs, or a module with implementations but no suite, fails with the
file, the line and the fix. A module without declared implementations passes untouched.
"""

import ast
from dataclasses import dataclass
from pathlib import Path

from devkit_core.facts import Layout

SUITE_BASE = "tests.outbound.ContractSuite"
CONTRACT_TEST = "test_contract.py"


@dataclass(frozen=True)
class Implementation:
    path: Path
    line: int
    name: str
    port: str
    dotted: str  # where a test imports it from: `<module path>.<name>`


def bound(tree: ast.Module) -> dict[str, str]:
    """``{name: dotted path}`` for every `from X import Y [as Z]` at the top of a file."""
    found = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                found[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return found


def classes(tree: ast.Module) -> list[ast.ClassDef]:
    return [node for node in tree.body if isinstance(node, ast.ClassDef)]


def bases(node: ast.ClassDef, names: dict[str, str]) -> set[str]:
    """The dotted paths of a class's bases that are plain imported names."""
    return {names[b.id] for b in node.bases if isinstance(b, ast.Name) and b.id in names}


def is_protocol(node: ast.ClassDef) -> bool:
    return any(
        (isinstance(b, ast.Name) and b.id == "Protocol")
        or (isinstance(b, ast.Attribute) and b.attr == "Protocol")
        for b in node.bases
    )


def parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(), str(path))


def dotted(layout: Layout, path: Path) -> str:
    """The import path of a file under src/ or the stack (tests.modules...)."""
    base = layout.src if path.is_relative_to(layout.src) else layout.stack
    return ".".join(path.relative_to(base).with_suffix("").parts)


def implementations(layout: Layout, module: str, ports: set[str]) -> list[Implementation]:
    package = layout.modules / module
    files = sorted((package / "adapters").glob("*.py"))
    fakes = layout.tests / "modules" / module / "fakes.py"
    found = []
    for path in [*files, *([fakes] if fakes.is_file() else [])]:
        tree = parse(path)
        names = bound(tree)
        where = dotted(layout, path)
        found.extend(
            Implementation(
                path, node.lineno, node.name, port.rsplit(".", 1)[1], f"{where}.{node.name}"
            )
            for node in classes(tree)
            for port in sorted(bases(node, names) & ports)
        )
    return found


def suites(layout: Layout, module: str) -> set[str]:
    """The dotted paths of the module's ContractSuite subclasses."""
    contract = layout.tests / "modules" / module / "contract.py"
    if not contract.is_file():
        return set()
    tree = parse(contract)
    names = bound(tree)
    where = dotted(layout, contract)
    return {f"{where}.{node.name}" for node in classes(tree) if SUITE_BASE in bases(node, names)}


def runs(layout: Layout, module: str, known: set[str]) -> set[str]:
    """The implementations (dotted) that some test class runs through one of ``known`` suites."""
    found = set()
    for path in sorted((layout.tests / "modules" / module).glob("test_*.py")):
        tree = parse(path)
        names = bound(tree)
        for node in classes(tree):
            if not bases(node, names) & known:
                continue
            for statement in node.body:
                if (
                    isinstance(statement, ast.Assign)
                    and any(
                        isinstance(t, ast.Name) and t.id == "implementation"
                        for t in statement.targets
                    )
                    and isinstance(statement.value, ast.Name)
                    and statement.value.id in names
                ):
                    found.add(names[statement.value.id])
    return found


def check_module(layout: Layout, module: str) -> list[str]:
    outbound = layout.modules / module / "ports" / "outbound.py"
    if not outbound.is_file():
        return []
    where = dotted(layout, outbound)
    ports = {f"{where}.{node.name}" for node in classes(parse(outbound)) if is_protocol(node)}
    impls = implementations(layout, module, ports)
    if not impls:
        return []
    tests = f"tests/modules/{module}"
    known = suites(layout, module)
    if not known:
        return [
            f"{layout.rel(layout.tests / 'modules' / module / 'contract.py')}: no ContractSuite "
            f"subclass for {port}; {', '.join(sorted({i.name for i in impls if i.port == port}))} "
            "implement it"
            for port in sorted({i.port for i in impls})
        ]
    ran = runs(layout, module, known)
    return [
        f"{layout.rel(i.path)}:{i.line}: {i.name} implements {module}'s {i.port} but no test runs "
        f"its contract suite: add a class to {tests}/{CONTRACT_TEST} that subclasses the suite in "
        f"{tests}/contract.py, with implementation = {i.name} and a port fixture"
        for i in impls
        if i.dotted not in ran
    ]


def check(layout: Layout, modules: list[str]) -> list[str]:
    """Every problem in ``modules``: an implementation without a contract run, or no suite."""
    return [line for module in modules for line in check_module(layout, module)]
