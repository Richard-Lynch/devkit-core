"""`dk module new|kinds|remove`: add a module (`make module NAME=notes`), list kinds, remove one.

A module comes from copier: each **kind** is a copier template at `<stack>/scaffold/<kind>/`
(`feature` by default, `integration`...), rendered one-shot (no answers file: the module is the
repo's code from then on). dk finds the kinds by glob and passes every kind the same facts: the
module's NAME, DESCRIPTION and flags (`db`, `worker`) and the repo's `package_name`, `interfaces`,
`stacks` and `kind` answers. Each kind's own validators say what it needs (an app, the db stack...),
so dk keeps no table of kinds. A kind's copier.yml summarises itself in a `# summary: ...` line.
dk adds only what copier cannot: the module's two lines in registry.py at its `module:` markers
when the kind renders a `module.py` (an integration serves no interface: features use it through
`depends_on`), the MODULE.md `scaffold: <stack>/<kind>@<template version>` provenance, then Ruff,
so the result passes `make check` as generated. It checks everything it can before writing anything.

`remove` undoes it, and is idempotent: it deletes the module's code and tests (unless
`--keep-code`), drops the module's import and `build_NAME(),` call from registry.py, then rewrites
REPO.md's index. Whatever is already gone is skipped, so it also finishes a removal copier started
(the template turning its example off deletes `hello/` but leaves the registry, which is the
project's).
"""

import ast
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from devkit_core import deps, docs, frontmatter
from devkit_core.facts import DkError, Layout

# How copier reports a failed question under --defaults: keep the question and its answer to that.
INVALID = re.compile(r"Validation error for question '(?P<question>\w+)': (?P<why>.+)")
# registry.py marker -> the line added above it
MARKERS = {
    "# module:imports": "from {package}.modules.{name}.module import build_module as build_{name}",
    "# module:modules": "build_{name}(),",
}
# copier reads previous answers from --answers-file (default: the repo's own .copier-answers.yml,
# whose `description` would become the module's). This one never exists: no template file renders
# it, so the module starts from its own defaults and writes none.
ANSWERS_FILE = ".copier-answers.module.yml"
NAME = re.compile(r"^[a-z][a-z0-9_]*$")  # MODULE.md's name pattern: never a path
DEFAULT_KIND = "feature"
SUMMARY = re.compile(r"^# summary: (.+)$", re.MULTILINE)
# The stack whose modules dk can register (registry.py, Ruff); another stack's kinds are listed.
PYTHON = "python"


class ModuleError(DkError):
    """Something about the request or the repo prevents adding the module."""


@dataclass(frozen=True)
class Kind:
    """A module kind: the copier template at ``<stack>/scaffold/<name>/``."""

    stack: str
    name: str
    path: Path
    summary: str

    def __str__(self) -> str:
        return f"{self.stack}/{self.name}"


@dataclass(frozen=True)
class Options:
    """What `make module` asks for besides NAME and DESCRIPTION."""

    kind: str = DEFAULT_KIND
    stack: str | None = None  # None: the one stack that has the kind
    db: bool = False
    worker: bool = False


def kinds(layout: Layout) -> list[Kind]:
    """Every module kind of the repo's stacks (the flat layout's scaffold is python's)."""
    facts = layout.facts
    if layout.name == "flat":
        bases = [(PYTHON, layout.stack)]
    else:
        bases = [(stack, facts.root / stack) for stack in facts.stacks]
    found = []
    for stack, base in bases:
        for config in sorted((base / "scaffold").glob("*/copier.yml")):
            summary = SUMMARY.search(config.read_text())
            text = summary.group(1).strip() if summary else ""
            found.append(Kind(stack, config.parent.name, config.parent, text))
    return found


def resolve(layout: Layout, kind: str, stack: str | None) -> Kind:
    """The one kind ``make module KIND= STACK=`` names.

    Raises:
        ModuleError: no such kind, more than one (pass STACK=), or not a python kind.
    """
    every = kinds(layout)
    matches = [k for k in every if k.name == kind and stack in {None, k.stack}]
    if not matches:
        where = f"{stack}/{kind}" if stack else kind
        have = ", ".join(map(str, every)) or "none (no <stack>/scaffold/<kind>/copier.yml)"
        msg = f"no module kind {where!r}; this repo's kinds: {have}"
        raise ModuleError(msg)
    if len(matches) > 1:
        stacks = " and ".join(k.stack for k in matches)
        msg = f"kind {kind!r} is in {stacks}: pass STACK= (one stack at a time, for now)"
        raise ModuleError(msg)
    (found,) = matches
    if found.stack != PYTHON:
        msg = f"{found}: dk renders python module kinds only, so far"
        raise ModuleError(msg)
    return found


def provenance(layout: Layout, kind: Kind) -> str:
    """MODULE.md's `scaffold:` value: the kind and the template version it came from."""
    version = layout.facts.answers.get("_commit")
    return f"{kind}@{version}" if isinstance(version, str) and version else str(kind)


class Scaffold:
    """Adding a module to the repo laid out as ``layout``."""

    def __init__(self, layout: Layout) -> None:
        self.layout = layout
        self.package = layout.facts.require_package()
        self.registry = layout.package / "registry.py"
        self.main = layout.package / "main.py"

    def destinations(self, name: str) -> list[Path]:
        return [self.layout.modules / name, self.layout.tests / "modules" / name]

    def registry_lines(self) -> tuple[list[str], dict[str, int]]:
        """registry.py's lines and where each marker is; raises unless each occurs once.

        Raises:
            ModuleError: the app does not compose modules from registry.py, or a marker is off.
        """
        rel = self.layout.rel
        if not self.registry.is_file() or "build_modules" not in self.main.read_text():
            msg = (
                f"{rel(self.main)} does not compose modules from registry.py: this app's code "
                "predates modules; move it to the layout a fresh render has first"
            )
            raise ModuleError(msg)
        lines = self.registry.read_text().splitlines(keepends=True)
        markers: dict[str, int] = {}
        for marker in MARKERS:
            at = [i for i, line in enumerate(lines) if line.strip().startswith(marker)]
            if len(at) != 1:
                msg = f"{rel(self.registry)} must contain {marker!r} exactly once"
                raise ModuleError(msg)
            markers[marker] = at[0]
        return lines, markers

    def registered(self, name: str) -> str:
        """registry.py with the module added above each marker.

        Raises:
            ModuleError: as ``registry_lines``.
        """
        lines, markers = self.registry_lines()
        for marker, at in sorted(markers.items(), key=lambda item: -item[1]):  # bottom up
            indent = lines[at][: len(lines[at]) - len(lines[at].lstrip())]
            line = MARKERS[marker].format(package=self.package, name=name)
            lines.insert(at, f"{indent}{line}\n")
        return "".join(lines)

    def unregistered(self, name: str) -> str:
        """registry.py without the module's imports (however Ruff wrapped them) and calls.

        The calls are the names those imports bound (``build_NAME`` as ``dk module new`` writes
        it), each on its own line as ``build_NAME(),``.

        Raises:
            ModuleError: as ``registry_lines``, or registry.py uses the module in a way dk did not
                write (another line still names it), so it is left for a person to edit.
        """
        lines, _ = self.registry_lines()
        rel = self.layout.rel(self.registry)
        try:
            tree = ast.parse("".join(lines), rel)
        except SyntaxError as error:
            msg = f"{rel}:{error.lineno}: {error.msg}; fix registry.py first"
            raise ModuleError(msg) from None
        target = f"{self.package}.modules.{name}"
        drop: set[int] = set()
        bound: set[str] = set()
        for node in tree.body:
            names = imported(node)
            if names and any(path == target or path.startswith(f"{target}.") for path in names):
                drop.update(range(node.lineno - 1, (node.end_lineno or node.lineno)))
                bound.update(names.values())
        for i, line in enumerate(lines):
            if any(re.fullmatch(rf"\s*{re.escape(b)}\(\),\s*", line) for b in bound):
                drop.add(i)
        for i, line in enumerate(lines):
            used = sorted(b for b in bound if re.search(rf"\b{re.escape(b)}\b", line))
            if used and i not in drop:
                msg = (
                    f"{rel}:{i + 1}: still uses {used[0]} after removing its `{name}` lines; "
                    "edit registry.py by hand"
                )
                raise ModuleError(msg)
        return "".join(line for i, line in enumerate(lines) if i not in drop)

    def dependents(self, name: str) -> list[str]:
        """Other modules whose code imports module ``name``.

        Raises:
            ModuleError: a module's code does not parse.
        """
        try:
            graph = deps.scan(self.layout)
        except SyntaxError as error:
            where = self.layout.rel(Path(error.filename or self.layout.modules))
            msg = f"{where}:{error.lineno}: {error.msg}; fix it before removing a module"
            raise ModuleError(msg) from None
        return sorted(m for m, uses in graph.actual.items() if name in uses and m != name)

    def remove(self, name: str, *, keep_code: bool = False) -> list[Path]:
        """Remove module ``name``; returns what changed (nothing when it is already gone).

        Raises:
            ModuleError: NAME is not a module name, is `common`, another module imports it, or
                the registry is not as expected; nothing is changed then.
        """
        if not NAME.fullmatch(name):
            msg = "NAME must be a module name (snake_case), e.g. make module-remove NAME=notes"
            raise ModuleError(msg)
        if name == deps.COMMON:
            msg = "module 'common' is shared by every module and cannot be removed"
            raise ModuleError(msg)
        registry = self.unregistered(name)  # before changing anything, like `add`
        code = [] if keep_code else [p for p in self.destinations(name) if p.exists()]
        if code and (users := self.dependents(name)):
            msg = (
                f"module {name!r} is imported by {', '.join(users)} (see `make deps`); "
                "remove those imports first"
            )
            raise ModuleError(msg)
        for path in code:
            shutil.rmtree(path)
        changed = [*code]
        if registry != self.registry.read_text():
            self.registry.write_text(registry)
            changed.append(self.registry)
        return changed

    def copier(self, kind: Kind, name: str, description: str, flags: dict[str, bool]) -> None:
        """Render the module; the kind's validators reject a bad request before writing.

        Raises:
            ModuleError: copier failed; the message is its one line saying why.
        """
        facts = self.layout.facts
        data = {
            "name": name,
            "package_name": self.package,
            "stacks": json.dumps(list(facts.stacks)),
            "kind": facts.kind,
        }
        if description:
            data["description"] = description
        data.update({flag: "true" for flag, on in flags.items() if on})
        interfaces = facts.answers.get("interfaces")
        if isinstance(interfaces, list):  # the app's, so a rest-only app gets no MCP adapter
            data["interfaces"] = json.dumps([str(item) for item in interfaces])
        args = [arg for key, value in data.items() for arg in ("--data", f"{key}={value}")]
        args += ["--answers-file", ANSWERS_FILE]
        argv = ["copier", "copy", "--defaults", "--quiet", *args]
        try:
            result = subprocess.run(
                [*argv, str(kind.path), str(self.layout.stack)],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            msg = "copier is not on PATH (the devcontainer has it; run this through `make`)"
            raise ModuleError(msg) from None
        if result.returncode != 0:
            lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
            last = lines[-1] if lines else "copier failed"
            invalid = INVALID.search(last)
            raise ModuleError(f"{invalid['question']}: {invalid['why']}" if invalid else last)

    def record(self, name: str, kind: Kind) -> None:
        """Write the kind and template version into the module's MODULE.md (when it has one)."""
        path = self.layout.modules / name / "MODULE.md"
        if path.is_file():
            value = provenance(self.layout, kind)
            path.write_text(
                frontmatter.set_field(path.read_text(), "scaffold", value, self.layout.rel(path))
            )

    def ruff(self, paths: list[Path]) -> None:
        """Sort the registry's imports and format what was written, as `make check` wants it."""
        names = [str(path) for path in paths]
        uv = ["uv", "run", "--directory", str(self.layout.stack), "ruff"]
        for args in (["check", "--fix", "--select", "I"], ["format"]):
            subprocess.run([*uv, *args, "--quiet", *names], check=True)

    def add(self, name: str, description: str, options: Options | None = None) -> list[Path]:
        """Add module ``name`` of the kind ``options`` names; returns what was written.

        Raises:
            ModuleError: the module exists, the kind is unknown or ambiguous, or the registry is
                not as expected.
        """
        if not name:
            msg = 'NAME is required: make module NAME=notes [KIND=feature] [DESCRIPTION="..."]'
            raise ModuleError(msg)
        existing = [path for path in self.destinations(name) if path.exists()]
        if existing:
            msg = f"module {name!r} already exists ({self.layout.rel(existing[0])})"
            raise ModuleError(msg)
        options = options or Options()
        found = resolve(self.layout, options.kind, options.stack)
        registry = self.registered(name)  # before writing anything: a bad marker changes nothing
        self.copier(found, name, description, {"db": options.db, "worker": options.worker})
        self.record(name, found)
        written = [path for path in self.destinations(name) if path.exists()]
        if (self.layout.modules / name / "module.py").is_file():  # it serves an interface
            self.registry.write_text(registry)
            written.append(self.registry)
        self.ruff(written)
        return written


def imported(node: ast.stmt) -> dict[str, str]:
    """``{dotted path: name bound}`` for an import statement, empty for anything else."""
    if isinstance(node, ast.ImportFrom) and node.module and not node.level:
        return {f"{node.module}.{a.name}": a.asname or a.name for a in node.names}
    if isinstance(node, ast.Import):
        return {a.name: a.asname or a.name for a in node.names}  # used as the dotted name
    return {}


def remove(layout: Layout, name: str, *, keep_code: bool) -> int:
    changed = Scaffold(layout).remove(name, keep_code=keep_code)
    for path in changed:
        print(f"  {layout.rel(path)}")
    done = "removed" if changed else "already removed (nothing to do)"
    print(f"module {name}: {done}{'; its code is kept' if keep_code else ''}")
    return docs.write_index(layout)


def main(layout: Layout, name: str, description: str, options: Options) -> int:
    scaffold = Scaffold(layout)
    written = scaffold.add(name, description, options)
    for path in written:
        print(f"  {layout.rel(path)}")
    done = "added and registered" if scaffold.registry in written else "added"
    print(f"module {name}: {done}; replace its placeholder, then `make check`")
    return 0


def show_kinds(layout: Layout) -> int:
    """`dk module kinds`: each kind with its summary (`make module` with no NAME)."""
    found = kinds(layout)
    if not found:
        print("no module kinds (no <stack>/scaffold/<kind>/copier.yml)")
    width = max((len(str(k)) for k in found), default=0)
    for k in found:
        print(f"{k!s:<{width}}  {k.summary}".rstrip())
    return 0
