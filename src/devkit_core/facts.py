"""Repo facts: where the repo is, what `.copier-answers.yml` says, and where its Python lives.

Every command reads the repo from its answers file rather than from flags, so `dk` behaves the same
for every generated repo. The answers file is the flat YAML copier writes: `key: scalar` lines and
block lists (`key:` then `- item` lines). Only that subset is read; nested values are skipped.
"""

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ANSWERS = ".copier-answers.yml"
DEFAULT_STACKS = ("python",)
KEY = re.compile(r"^([A-Za-z_][\w-]*):(?:[ \t]+(.*))?$")
ITEM = re.compile(r"^[ \t]*- (.*)$")

type Scalar = str | bool | int | None
type Answer = Scalar | list[Scalar]
type LayoutName = Literal["stack", "flat"]


class DkError(Exception):
    """A request dk cannot carry out; the message says why and what to do."""


def git_root(cwd: Path) -> Path:
    """The top level of the git checkout holding ``cwd``.

    Raises:
        DkError: ``cwd`` is not inside a git checkout.
    """
    found = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if found.returncode != 0:
        msg = f"{cwd} is not inside a git checkout; pass --root"
        raise DkError(msg)
    return Path(found.stdout.strip())


def scalar(text: str) -> Scalar:
    """One YAML scalar as copier writes it: quoted, a bool, an int, null or a plain string."""
    text = text.strip()
    if len(text) > 1 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) > 1 and text[0] == text[-1] == '"':
        decoded = json.loads(text)
        return decoded if isinstance(decoded, str) else text
    if text in {"true", "false"}:
        return text == "true"
    if text in {"", "null", "~"}:
        return None
    if re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    return text


def parse_answers(text: str) -> dict[str, Answer]:
    """The top-level scalars and lists of a copier answers file; nested mappings are skipped."""
    found: dict[str, Answer] = {}
    key: str | None = None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if (item := ITEM.match(line)) and key is not None:
            listed = found.setdefault(key, [])
            if isinstance(listed, list):
                listed.append(scalar(item.group(1)))
            continue
        match = KEY.match(line)
        key = None
        if match is None:
            continue  # inside a nested value: not part of the subset dk reads
        value = (match.group(2) or "").strip()
        if not value:
            key = match.group(1)  # a block list (or a nested mapping) follows
        elif value == "[]":
            found[match.group(1)] = []
        elif value.startswith("[") and value.endswith("]"):
            found[match.group(1)] = [scalar(v) for v in value[1:-1].split(",") if v.strip()]
        else:
            found[match.group(1)] = scalar(value)
    return found


@dataclass(frozen=True)
class Facts:
    """What dk needs to know about a generated repo."""

    root: Path
    project_name: str
    package_name: str
    kind: str
    stacks: tuple[str, ...]
    answers: dict[str, Answer]

    def strings(self, key: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
        """An answer that is a list of strings (``default`` when absent)."""
        return strings(self.answers, key, default)


def strings(answers: dict[str, Answer], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    """``answers[key]`` as a tuple of strings, ``default`` when absent.

    Raises:
        DkError: the answer is not a list.
    """
    value = answers.get(key)
    if value is None:
        return default
    if not isinstance(value, list):
        msg = f"{ANSWERS}: {key} must be a list, got {value!r}"
        raise DkError(msg)
    return tuple(str(item) for item in value)


def load(root: Path) -> Facts:
    """Read the repo facts from ``root/.copier-answers.yml``.

    Raises:
        DkError: there is no answers file, or it lacks a fact every command needs.
    """
    path = root / ANSWERS
    if not path.is_file():
        msg = f"{path}: not found; dk works in a repo generated from template-core"
        raise DkError(msg)
    answers = parse_answers(path.read_text())
    required = {}
    for key in ("project_name", "package_name"):
        value = answers.get(key)
        if not isinstance(value, str) or not value:
            msg = f"{path}: {key} is missing or not a string"
            raise DkError(msg)
        required[key] = value
    return Facts(
        root=root,
        project_name=required["project_name"],
        package_name=required["package_name"],
        kind=str(answers.get("kind") or "app"),
        stacks=strings(answers, "stacks", DEFAULT_STACKS),
        answers=answers,
    )


@dataclass(frozen=True)
class Layout:
    """Where a repo's Python lives: ``python/`` (stack, template-core v2) or the root (flat)."""

    facts: Facts
    name: LayoutName = "stack"

    @property
    def stack(self) -> Path:
        """The Python project directory: it holds pyproject.toml, src/ and tests/."""
        return self.facts.root / "python" if self.name == "stack" else self.facts.root

    @property
    def src(self) -> Path:
        return self.stack / "src"

    @property
    def package(self) -> Path:
        return self.src / self.facts.package_name

    @property
    def modules(self) -> Path:
        return self.package / "modules"

    @property
    def tests(self) -> Path:
        return self.stack / "tests"

    def rel(self, path: Path) -> str:
        """``path`` relative to the repo root, for messages."""
        return path.relative_to(self.facts.root).as_posix()
