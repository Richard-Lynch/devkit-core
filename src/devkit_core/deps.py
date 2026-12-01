"""`dk deps show|check|sync`: module dependencies, derived from the code's imports.

`depends_on` in each MODULE.md is derived, never hand-edited: `sync` (`make deps-sync`) is its only
writer, so a new module-to-module edge shows up as a reviewed MODULE.md diff. `check` fails when a
record is stale, and on imports no sync can fix, each with file:line and the fix:

- module X imports another module only through that module's `ports` (or its package root);
- `common` imports no module (every module may import `common`; it is never listed);
- no cycles between modules;
- within a module, a layer imports only those below it: `domain` < `ports` < `application` <
  `adapters` (`application` is optional: a module without one has three layers);
- `domain` and `application` import no framework;
- every outbound adapter runs its port's contract suite (`contracts.py`).

import-linter's static base contracts cover layers and acyclicity too; these add what wildcards
cannot express (spike S11).
"""

import ast
import sys
from dataclasses import dataclass, field
from pathlib import Path

from devkit_core import contracts, frontmatter
from devkit_core.facts import DkError, Layout
from devkit_core.frontmatter import FrontmatterError

COMMON = "common"
LAYERS = {"domain": 0, "ports": 1, "application": 2, "adapters": 3}
UNLAYERED = 9  # files at a module's root (module.py, __init__.py) may import any of its layers
FRAMEWORKS = frozenset({"fastapi", "fastmcp", "sqlalchemy", "procrastinate", "starlette"})
FRAMEWORK_FREE = ("domain", "application")  # plain Python: frameworks live in adapters


@dataclass
class Graph:
    """Each module's actual dependencies, and every forbidden import found on the way."""

    actual: dict[str, set[str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def imports(path: Path, src: Path) -> list[tuple[str, int]]:
    """Absolute dotted targets imported anywhere in ``path`` (function level too), with lines."""
    tree = ast.parse(path.read_bytes(), str(path))
    # The package a relative import starts from: the file's directory, for __init__.py too.
    package = path.relative_to(src).parent.parts
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(alias.name, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:  # relative (ruff bans them; resolved anyway)
                anchor = list(package[: len(package) - node.level + 1])
                base = ".".join([*anchor, base] if base else anchor)
            found += [(f"{base}.{alias.name}", node.lineno) for alias in node.names]
    return found


def where_in(dotted: str, prefix: str) -> tuple[str, str] | None:
    """``('a', 'domain')`` for ``pkg.modules.a.domain.x``; None outside the modules package."""
    if not dotted.startswith(prefix + "."):
        return None
    rest = dotted[len(prefix) + 1 :].split(".")
    return rest[0], (rest[1] if len(rest) > 1 else "")


def modules(layout: Layout) -> list[str]:
    """Every module with a MODULE.md (the docs check requires one in every module directory)."""
    return sorted(path.parent.name for path in layout.modules.glob("*/MODULE.md"))


def scan(layout: Layout) -> Graph:
    graph = Graph()
    prefix = f"{layout.facts.require_package()}.modules"
    for module in modules(layout):
        graph.actual[module] = set()
        base = layout.modules / module
        for path in sorted(base.rglob("*.py")):
            layer = path.relative_to(base).parts[0]
            for target, line in imports(path, layout.src):
                where = f"{layout.rel(path)}:{line}"
                top = target.split(".")[0]
                if layer in FRAMEWORK_FREE and top in FRAMEWORKS:
                    graph.errors.append(
                        f"{where}: {module}.{layer} imports {top}; {layer} is framework-free, "
                        f"move it to {module}/adapters"
                    )
                hit = where_in(target, prefix)
                if hit:
                    edge(graph, module, layer, hit, where)
    return graph


def edge(graph: Graph, module: str, layer: str, hit: tuple[str, str], where: str) -> None:
    """Record an import of ``hit`` (module, layer) from ``module``'s ``layer``."""
    other, other_layer = hit
    if other == module:
        if LAYERS.get(other_layer, -1) > LAYERS.get(layer, UNLAYERED):
            graph.errors.append(
                f"{where}: {module}.{layer} imports {module}.{other_layer}; define a port in "
                f"{module}/ports and implement it in {module}/adapters"
            )
    elif module == COMMON:
        graph.errors.append(
            f"{where}: common imports module {other}; common stays generic, so move the shared "
            f"code into common"
        )
    elif other != COMMON:
        graph.actual[module].add(other)
        if other_layer not in {"ports", ""}:
            graph.errors.append(
                f"{where}: {module} reaches into {other}.{other_layer}; go through {other}.ports"
            )


def cycles(graph: dict[str, set[str]]) -> list[str]:
    """Each dependency cycle as ``a -> b -> a``."""
    seen: set[str] = set()
    stack: list[str] = []
    found: list[str] = []

    def visit(node: str) -> None:
        if node in stack:
            found.append(" -> ".join([*stack[stack.index(node) :], node]))
            return
        if node in seen:
            return
        seen.add(node)
        stack.append(node)
        for dep in sorted(graph.get(node, ())):
            visit(dep)
        stack.pop()

    for node in sorted(graph):
        visit(node)
    return found


@dataclass(frozen=True)
class Record:
    """A module's MODULE.md: its path, text and declared ``depends_on``."""

    path: Path
    text: str
    declared: list[str]


def record(layout: Layout, module: str) -> Record:
    path = layout.modules / module / "MODULE.md"
    text = path.read_text()
    fields = frontmatter.parse(text, layout.rel(path)).fields
    declared = fields.get("depends_on")
    return Record(path, text, [str(d) for d in declared] if isinstance(declared, list) else [])


def analyse(layout: Layout, only: str | None) -> tuple[Graph, dict[str, Record]]:
    """The import graph and every module's record (``only``: that module must exist).

    Raises:
        DkError: no such module, or a MODULE.md outside the frontmatter subset.
    """
    graph = scan(layout)
    if only is not None and only not in graph.actual:
        known = ", ".join(graph.actual) or "none"
        msg = f"no module {only!r} with a MODULE.md under {layout.rel(layout.modules)} ({known})"
        raise DkError(msg)
    graph.errors += [
        f"cycle between modules: {cycle}; break it with a port or move the code to common"
        for cycle in cycles(graph.actual)
    ]
    try:
        records = {module: record(layout, module) for module in graph.actual}
    except FrontmatterError as error:
        raise DkError(str(error)) from error
    return graph, records


def stale(layout: Layout, module: str, rec: Record, actual: set[str]) -> str | None:
    declared = set(rec.declared)
    if declared == actual and len(rec.declared) == len(declared):
        return None
    missing = sorted(actual - declared) or "-"
    extra = sorted(declared - actual) or "-"
    return (
        f"{layout.rel(rec.path)}: MODULE.md is stale for `{module}` (imports {missing} not "
        f"declared; declares {extra} not imported): run `make deps-sync`"
    )


def report(lines: list[str]) -> None:
    for line in lines:
        print(line, file=sys.stderr)


def show(layout: Layout, only: str | None) -> int:
    graph, records = analyse(layout, only)
    for module, rec in records.items():
        if only not in {None, module}:
            continue
        actual = sorted(graph.actual[module])
        diff = set(actual) ^ set(rec.declared)
        note = f"  (differs: {', '.join(sorted(diff))}; run `make deps-sync`)" if diff else ""
        print(
            f"{module}: declares [{', '.join(rec.declared)}], imports [{', '.join(actual)}]{note}"
        )
    report(graph.errors)
    return 1 if graph.errors else 0


def check(layout: Layout, only: str | None) -> int:
    graph, records = analyse(layout, only)
    problems = [
        line
        for module, rec in records.items()
        if only in {None, module} and (line := stale(layout, module, rec, graph.actual[module]))
    ]
    problems += contracts.check(layout, [m for m in records if only in {None, m}])
    report([*problems, *graph.errors])
    if problems or graph.errors:
        return 1
    print(f"deps: {len(records)} module(s), every depends_on matches the imports")
    return 0


def sync(layout: Layout, only: str | None) -> int:
    graph, records = analyse(layout, only)
    changed = 0
    for module, rec in records.items():
        if only not in {None, module}:
            continue
        want = sorted(graph.actual[module])
        value: list[frontmatter.Value] = [*want]
        new = frontmatter.set_field(rec.text, "depends_on", value, layout.rel(rec.path))
        if new != rec.text:
            rec.path.write_text(new)
            changed += 1
            before, after = ", ".join(rec.declared), ", ".join(want)
            print(f"{layout.rel(rec.path)}: depends_on [{before}] -> [{after}]")
    if not changed:
        print("deps: every depends_on already matches the imports")
    report(graph.errors)
    return 1 if graph.errors else 0
