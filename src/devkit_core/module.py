"""`dk module new NAME [--description D] [--db]`: add a module (`make module NAME=notes`).

The module comes from copier: `<stack>/scaffold/module/` is a copier template, rendered one-shot
(no answers file: the module is the repo's code from then on), and its questions validate NAME and
DESCRIPTION. The app's `interfaces` answer is passed on, so the module serves what the app does.
dk adds only what copier cannot: the module's two lines in registry.py at its
`module:` markers, then Ruff, so the result passes `make check` as generated. It checks everything
it can before writing anything.
"""

import json
import re
import subprocess
from pathlib import Path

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


class ModuleError(DkError):
    """Something about the request or the repo prevents adding the module."""


class Scaffold:
    """Adding a module to the repo laid out as ``layout``."""

    def __init__(self, layout: Layout) -> None:
        self.layout = layout
        self.package = layout.facts.require_package()
        self.scaffold = layout.stack / "scaffold" / "module"
        self.registry = layout.package / "registry.py"
        self.main = layout.package / "main.py"

    def destinations(self, name: str) -> list[Path]:
        return [self.layout.modules / name, self.layout.tests / "modules" / name]

    def registered(self, name: str) -> str:
        """registry.py with the module added above each marker; raises unless each occurs once.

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
        for marker, template in MARKERS.items():
            at = [i for i, line in enumerate(lines) if line.strip().startswith(marker)]
            if len(at) != 1:
                msg = f"{rel(self.registry)} must contain {marker!r} exactly once"
                raise ModuleError(msg)
            indent = lines[at[0]][: len(lines[at[0]]) - len(lines[at[0]].lstrip())]
            lines.insert(at[0], f"{indent}{template.format(package=self.package, name=name)}\n")
        return "".join(lines)

    def copier(self, name: str, description: str, *, db: bool) -> None:
        """Render the module; copier's validators reject a bad NAME or DESCRIPTION before writing.

        Raises:
            ModuleError: copier failed; the message is its one line saying why.
        """
        data = {"name": name, "package_name": self.package}
        if description:
            data["description"] = description
        if db:
            data["db"] = "true"
        interfaces = self.layout.facts.answers.get("interfaces")
        if isinstance(interfaces, list):  # the app's, so a rest-only app gets no MCP adapter
            data["interfaces"] = json.dumps([str(item) for item in interfaces])
        flags = [arg for key, value in data.items() for arg in ("--data", f"{key}={value}")]
        flags += ["--answers-file", ANSWERS_FILE]
        argv = ["copier", "copy", "--defaults", "--quiet", *flags]
        try:
            result = subprocess.run(
                [*argv, str(self.scaffold), str(self.layout.stack)],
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

    def ruff(self, paths: list[Path]) -> None:
        """Sort the registry's imports and format what was written, as `make check` wants it."""
        names = [str(path) for path in paths]
        uv = ["uv", "run", "--directory", str(self.layout.stack), "ruff"]
        for args in (["check", "--fix", "--select", "I"], ["format"]):
            subprocess.run([*uv, *args, "--quiet", *names], check=True)

    def add(self, name: str, description: str, *, db: bool = False) -> list[Path]:
        """Add module ``name``; returns what was written.

        Raises:
            ModuleError: the module exists, or the scaffold or registry is not as expected.
        """
        if not name:
            msg = 'NAME is required: make module NAME=notes [DESCRIPTION="Search notes."]'
            raise ModuleError(msg)
        existing = [path for path in self.destinations(name) if path.exists()]
        if existing:
            msg = f"module {name!r} already exists ({self.layout.rel(existing[0])})"
            raise ModuleError(msg)
        if not (self.scaffold / "copier.yml").is_file():
            msg = f"no module scaffold at {self.layout.rel(self.scaffold)} (copier.yml)"
            raise ModuleError(msg)
        registry = self.registered(name)  # before writing anything: a bad marker changes nothing
        self.copier(name, description, db=db)
        self.registry.write_text(registry)
        written = [*self.destinations(name), self.registry]
        self.ruff(written)
        return written


def main(layout: Layout, name: str, description: str, *, db: bool) -> int:
    scaffold = Scaffold(layout)
    written = scaffold.add(name, description, db=db)
    for path in written:
        print(f"  {layout.rel(path)}")
    print(f"module {name}: added and registered; replace its placeholder, then `make check`")
    return 0
