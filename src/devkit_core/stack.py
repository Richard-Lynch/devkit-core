"""`dk stack add|remove NAME`: switch a stack on or off (`make add-stack STACK=db`).

A stack is a directory switched on by the `stacks` answer, so both are a `copier update` with that
answer changed, at the template version the repo is already on (`--vcs-ref=:current:`): the diff is
the stack and nothing else. Adding also passes `-d reseed=[NAME]`: seeded files are written on copy
only, and this is how the new stack's seeds arrive (template-core S9), so `make add-stack` is the
only way to add a stack. Removing also deletes what copier never rendered in the stack's directory
(its lock, say), edits included: it was committed, so git has it, and the files the stack seeded
outside its directory (the db stack's seeds in python's `common`, say). Copier leaves those, since
seeds are excluded on update; dk finds them by rendering the template at the repo's version twice,
with and without the stack, and deletes what only the first render has, if it is still exactly as
rendered (an edited file is left, with a warning, for a person to delete). Both refuse a dirty
tree, so the change is one reviewable diff. Which stacks exist, and which need which, is the
template's to say: copier's validators refuse the rest.

dk then does what copier cannot: REPO.md is the project's (seeded), so dk sets its `stacks` and
rewrites its index, and `make check` passes as left. The dev container's config changes with the
stacks, so the next `make` on the host rebuilds it; dk ends by saying the steps left (`NEXT`).
"""

import json
import re
import shutil
import subprocess
import tempfile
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


def rendered(root: Path, stacks: list[str]) -> dict[str, bytes]:
    """Every file a fresh copy of the repo's template version renders with ``stacks``, by path.

    Raises:
        StackError: the answers lack the template's source or version, or copier failed.
    """
    answers = facts.load(root).answers
    source, version = answers.get("_src_path"), answers.get("_commit")
    if not isinstance(source, str) or not isinstance(version, str):
        msg = f"{facts.ANSWERS} has no _src_path/_commit: copier cannot render this repo's template"
        raise StackError(msg)
    data: dict[str, facts.Answer] = {k: v for k, v in answers.items() if not k.startswith("_")}
    data["stacks"] = list[facts.Scalar](stacks)
    with tempfile.TemporaryDirectory() as tmp:
        answers_json = Path(tmp) / "answers.json"  # JSON is YAML: copier's --data-file reads it
        answers_json.write_text(json.dumps(data))
        out = Path(tmp) / "render"
        argv = [
            "copier", "copy", "--defaults", "--quiet", "--vcs-ref", version,
            "--data-file", str(answers_json), source, str(out),
        ]  # fmt: skip
        try:
            result = subprocess.run(argv, cwd=root, capture_output=True, text=True, check=False)
        except FileNotFoundError:
            msg = "copier is not on PATH (the devcontainer has it; run this through `make`)"
            raise StackError(msg) from None
        if result.returncode != 0:
            lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
            msg = f"copier copy failed: {lines[-1] if lines else 'no output'}"
            raise StackError(msg)
        return {
            path.relative_to(out).as_posix(): path.read_bytes()
            for path in out.rglob("*")
            if path.is_file()
        }


def delete(root: Path, files: dict[str, bytes]) -> None:
    """Delete each file still exactly as rendered, then any directory that leaves empty.

    A file the project edited is left, with a warning: it may hold work, so a person decides.
    """
    for rel, text in sorted(files.items()):
        path = root / rel
        if not path.is_file():
            continue
        if path.read_bytes() != text:
            print(f"  {rel}: edited, left; delete it by hand")
            continue
        path.unlink()
        print(f"  deleted {rel}")
        parent = path.parent
        while parent != root and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent


# What a person still has to do, said where they look (template-core#36's live run missed both):
# the stack's first setup writes its lockfile, and the rulesets follow only after `repo-apply`.
NEXT = {
    "added": (
        "`make check` (the host rebuilds the devcontainer), commit with any lockfile it writes, "
        "and after merging, `make repo-apply`"
    ),
    "removed": (
        "`make check`, commit, open the PR, then `make repo-apply` from its branch so its "
        "ruleset goes"
    ),
}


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
    print(f"stack {name}: {done}. Next: {NEXT[done]}")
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
    rest = [stack for stack in have if stack != name]
    with_stack, without = rendered(root, list(have)), rendered(root, rest)
    elsewhere = {  # the stack's own files outside its directory (seeds copier leaves)
        rel: text
        for rel, text in with_stack.items()
        if rel not in without and not rel.startswith(f"{name}/")
    }
    update(root, rest)
    shutil.rmtree(root / name, ignore_errors=True)
    delete(root, elsewhere)
    return finish(root, name, "removed")
