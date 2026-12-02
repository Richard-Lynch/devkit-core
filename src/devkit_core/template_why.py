"""`dk template-why FILE...`: who owns a file, which layer it is in, and what an update does to it.

Runs in the devcontainer, offline. For each path it prints its **owner** (template-core plan §3):

- `example`: the `hello` module's code and tests (`make example-off` removes them);
- `owned` or `seeded`: the file's header says so (`managed by template-core` /
  `Seeded by template-core`, in its first lines; the earlier wins);
- `owned`: a headerless file (json, a lock) that the template renders: dk renders the template at
  the answers' `_commit` with the repo's answers into a temporary directory (`copier copy`) and
  looks for it there;
- `project`: anything else.

Then its **layer** (the top directory when it is one of the answers' `stacks`, else `core`), the
template version (`_commit`), and for an owned file whether the local copy differs from the render
(an update will conflict there). When the render can't run (no copier, offline), the markers still
answer, and dk says the render was skipped. `dk friction` attaches these blocks to its reports.
"""

import json
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from devkit_core import facts
from devkit_core.facts import ANSWERS, DkError, Facts

type Owner = Literal["owned", "seeded", "example", "project"]

MARKERS: dict[str, Owner] = {
    "managed by template-core": "owned",
    "seeded by template-core": "seeded",
}
HEADER_LINES = 5  # a marker below these is prose about markers, not a header
EXAMPLES = ("python/src/*/modules/hello/**", "python/tests/modules/hello/**")
CORE = "core"


@dataclass(frozen=True)
class Render:
    """The template rendered at the repo's `_commit`, or why it could not be."""

    root: Path | None
    skipped: str = ""

    def text(self, rel: str) -> str | None:
        path = self.root / rel if self.root is not None else None
        return read(path) if path is not None and path.is_file() else None


@dataclass(frozen=True)
class Why:
    """One file's answer."""

    path: str
    owner: Owner
    reason: str
    layer: str
    local: str  # owned files only: how the local copy compares with the render


def read(path: Path) -> str:
    return path.read_text(errors="replace")


def marker(text: str) -> Owner | None:
    """The owner the header names: the earliest marker in the first lines, any case."""
    header = "\n".join(text.splitlines()[:HEADER_LINES]).lower()
    found = [(header.find(mark), owner) for mark, owner in MARKERS.items() if mark in header]
    return min(found)[1] if found else None


def is_example(rel: str) -> bool:
    return any(PurePosixPath(rel).full_match(glob) for glob in EXAMPLES)


def layer(known: Facts, rel: str) -> str:
    top = PurePosixPath(rel).parts[0] if PurePosixPath(rel).parts else ""
    return top if top in known.stacks else CORE


def data(known: Facts) -> str:
    """The repo's answers as copier data (JSON is YAML); copier's own `_` keys left out."""
    return json.dumps({k: v for k, v in known.answers.items() if not k.startswith("_")})


# A URL's credentials (`https://user:token@host/...`): copier's git errors can echo the source URL,
# and `dk friction` files this report on a public repo.
CREDENTIALS = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/@\s]+@", re.IGNORECASE)


def redact(text: str) -> str:
    """``text`` with any URL's ``user:password@`` removed."""
    return CREDENTIALS.sub(r"\1", text)


def render(known: Facts, dest: Path) -> Render:
    """``copier copy`` the template at ``_commit`` with the repo's answers into ``dest``."""
    commit, source = known.answers.get("_commit"), known.answers.get("_src_path")
    if not isinstance(commit, str) or not isinstance(source, str):
        return Render(None, f"{ANSWERS} has no _commit or _src_path")
    answers = dest.parent / "answers.json"
    answers.write_text(data(known))
    argv = [
        "copier", "copy", "--defaults", "--quiet", "--overwrite", "--vcs-ref", commit,
        "--data-file", str(answers), source, str(dest),
    ]  # fmt: skip
    try:
        result = subprocess.run(argv, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return Render(None, "copier is not on PATH (the devcontainer has it)")
    if result.returncode != 0:
        lines = (result.stderr or result.stdout).strip().splitlines()
        return Render(None, f"copier failed: {redact(lines[-1]) if lines else 'no output'}")
    return Render(dest)


def owner_of(known: Facts, rel: str, rendered: Render) -> tuple[Owner, str]:
    """The owner of ``rel`` and why: the example paths, then the header, then the render."""
    if is_example(rel):
        return "example", "the hello example; `make example-off` removes it"
    local = known.root / rel
    text = read(local) if local.is_file() else rendered.text(rel)
    found = marker(text) if text is not None else None
    if found == "owned":
        return "owned", "its header says managed by template-core"
    if found == "seeded":
        return "seeded", "its header says Seeded by template-core: yours, updates never touch it"
    if rendered.root is None:
        return "project", "no header marker; the render was skipped"
    if rendered.text(rel) is None:
        return "project", "not in the template"
    return "owned", "the template renders it; no seeded marker"


def compare(local: Path, rendered: Render, rel: str) -> str:
    """How an owned file's local copy compares with the template's."""
    template = rendered.text(rel)
    if rendered.root is None:
        return "not compared (render skipped)"
    if not local.is_file():
        return "deleted locally: an update brings it back"
    if template is None:
        return "not rendered at this template version"
    if read(local) != template:
        return "edited locally: an update will conflict"
    return "matches the template"


def explain(known: Facts, rel: str, rendered: Render) -> Why:
    owner, reason = owner_of(known, rel, rendered)
    local = compare(known.root / rel, rendered, rel) if owner == "owned" else ""
    return Why(rel, owner, reason, layer(known, rel), local)


def block(why: Why, version: str) -> str:
    """One file's answer, as `dk template-why` prints it."""
    lines = [
        why.path,
        f"  owner: {why.owner} ({why.reason})",
        f"  layer: {why.layer}",
        f"  template version: {version}",
    ]
    if why.local:
        lines.append(f"  local copy: {why.local}")
    return "\n".join(lines)


def repo_relative(root: Path, file: str) -> str:
    """``file`` (relative to the cwd, or absolute) relative to the repo root.

    Raises:
        DkError: it is outside the repo.
    """
    path = (Path.cwd() / file).resolve()
    try:
        return path.relative_to(root.resolve()).as_posix()
    except ValueError:
        msg = f"{file}: outside the repo {root}"
        raise DkError(msg) from None


def report(root: Path, rels: list[str]) -> str:
    """Every file's block (``rels`` repo-relative), and a note when the render was skipped."""
    known = facts.load(root)
    version = str(known.answers.get("_commit") or "unknown")
    with tempfile.TemporaryDirectory(prefix="dk-why-") as tmp:
        rendered = render(known, Path(tmp) / "render")
        blocks = [block(explain(known, rel, rendered), version) for rel in rels]
    if rendered.skipped:
        blocks.append(f"render skipped ({rendered.skipped}): owners from header markers only")
    return "\n\n".join(blocks)


def main(root: Path, files: list[str]) -> int:
    print(report(root, [repo_relative(root, file) for file in files]))
    return 0
