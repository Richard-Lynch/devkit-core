"""`dk stack add|remove NAME`: switch a stack on or off (`make add-stack STACK=db`).

A stack is a directory switched on by the `stacks` answer, so both are a `copier update` with that
answer changed, at the template version the repo is already on (`--vcs-ref=:current:`): the diff is
the stack and nothing else. Adding also passes `-d reseed=[NAME]`: seeded files are written on copy
only, and this is how the new stack's seeds arrive (template-core S9), so `make add-stack` is the
only way to add a stack. Removing also deletes what copier never rendered in the stack's directory
(its lock, say), edits included: it was committed, so git has it. Both refuse a dirty tree, so the
change is one reviewable diff. Which stacks exist, and which need which, is the template's to say:
copier's validators refuse the rest.

dk then does what copier cannot: REPO.md is the project's (seeded), so dk sets its `stacks` and
rewrites its index, and `make check` passes as left. The dev container's config changes with the
stacks, so the next `make` on the host rebuilds it.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

from devkit_core import docs, facts, frontmatter
from devkit_core.facts import DkError, Layout

NAME = re.compile(r"^[a-z][a-z0-9-]*$")  # a stack is a top-level directory: never a path
CORE = "core"  # the always-on layer; `reseed=[core]` is the core's seeds, not a stack's


class StackError(DkError):
    """The stack change can't be carried out."""


def check_name(name: str) -> None:
    """Refuse a NAME that can't be a stack, before anything runs.

    Raises:
        StackError: it is empty, not a plain directory name, or the core.
    """
    if not name:
        msg = "STACK is required, e.g. make add-stack STACK=db"
        raise StackError(msg)
    if not NAME.fullmatch(name):
        msg = f"{name!r} is not a stack name: a lowercase directory name, e.g. db"
        raise StackError(msg)
    if name == CORE:
        msg = "core is not a stack: it is always there"
        raise StackError(msg)


def require_clean(root: Path) -> None:
    """Refuse a working tree with changes, untracked files included.

    Raises:
        StackError: `git status` lists something.
    """
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, check=True
    ).stdout
    if status.strip():
        msg = "the working tree has changes: commit or stash them first, so the stack is one diff"
        raise StackError(msg)


def update(root: Path, stacks: list[str], *extra: str) -> None:
    """`copier update` at the current template version with ``stacks`` as the answer.

    Raises:
        StackError: copier is missing or failed (its own output says why).
    """
    argv = [
        "copier", "update", "--defaults", "--vcs-ref=:current:",
        "--data", f"stacks={json.dumps(stacks)}", *extra,
    ]  # fmt: skip
    try:
        result = subprocess.run(argv, cwd=root, check=False)
    except FileNotFoundError:
        msg = "copier is not on PATH (the devcontainer has it; run this through `make`)"
        raise StackError(msg) from None
    if result.returncode != 0:
        msg = "copier update failed (see above)"
        raise StackError(msg)


def finish(root: Path, name: str, done: str) -> int:
    """REPO.md's `stacks` and index after the change, then say what happened."""
    layout = Layout(facts.load(root))
    repo_md = root / "REPO.md"
    if repo_md.is_file():
        text = repo_md.read_text()
        try:
            fresh = frontmatter.set_field(text, "stacks", list(layout.facts.stacks), "REPO.md")
        except frontmatter.FrontmatterError:
            fresh = text  # left as it is: the index below reports the broken frontmatter
        if fresh != text:
            repo_md.write_text(fresh)
            print("REPO.md: stacks updated")
    code = docs.write_index(layout)
    print(f"stack {name}: {done}. The next `make` on the host rebuilds the devcontainer.")
    return code


def add(root: Path, name: str) -> int:
    """Switch stack ``name`` on, with its seeds.

    Raises:
        StackError: a bad name, already a stack, a dirty tree, or copier failed.
    """
    check_name(name)
    have = facts.load(root).stacks
    if name in have:
        msg = f"{name} is already a stack here ([{', '.join(have)}])"
        raise StackError(msg)
    require_clean(root)
    update(root, [*have, name], "--data", f"reseed={json.dumps([name])}")
    return finish(root, name, "added")


def remove(root: Path, name: str) -> int:
    """Switch stack ``name`` off and delete its directory.

    Raises:
        StackError: a bad name, not a stack, a dirty tree, or copier failed.
    """
    check_name(name)
    have = facts.load(root).stacks
    if name not in have:
        msg = f"{name} is not a stack here ([{', '.join(have)}])"
        raise StackError(msg)
    require_clean(root)
    update(root, [stack for stack in have if stack != name])
    shutil.rmtree(root / name, ignore_errors=True)
    return finish(root, name, "removed")
