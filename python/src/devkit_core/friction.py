"""`dk friction DRAFT.md [--dry-run] [--no-search]`: report where template-core got in the way.

Runs on the host, like `dk repo`: it needs `gh`. The draft is markdown:

    # a short title
    ## What happened
    ## Expected
    ## Workaround
    ## Paths
    python/pyproject.toml          (one repo-relative path per line)

dk appends the facts (the repo's git remote, the template `_commit`, `stacks` and `kind`, the dk
version) and the `dk template-why` block of each listed path, then files it in the template-core its
`_src_path` names (`template_core`) under the `friction` label: it searches the open friction issues
for the title's words and comments on the first match, else creates the issue. It prints the URL.
`--dry-run` prints the action and the whole body and writes nothing (the search still asks gh,
unless `--no-search`, which also makes a real run create without looking for a duplicate).

`dk release tag` closes the loop: releasing template-core comments "fixed in vX.Y.Z" on every
friction issue closed since the previous tag.
"""

import json
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from devkit_core import __version__, facts, template_why
from devkit_core.facts import DkError

# The template's repo name. Its owner is whichever account the repo was rendered from (its
# answers' `_src_path`), never a literal: the fleet may move to an organisation.
TEMPLATE = "template-core"
LABEL = "friction"
SECTIONS = ("What happened", "Expected", "Workaround", "Paths")
REQUIRED = ("What happened", "Expected")  # the others may be empty
TITLE = re.compile(r"^# (\S.*)$")
HEADING = re.compile(r"^## (\S.*?)\s*$")
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


@dataclass(frozen=True)
class Draft:
    title: str
    sections: dict[str, str]
    paths: list[str]


def gh(root: Path, *args: str) -> str:
    """Gh's stdout.

    Raises:
        DkError: gh is missing or failed.
    """
    try:
        result = subprocess.run(
            ["gh", *args], cwd=root, capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        msg = "gh is not installed; dk friction runs on the host, where gh is"
        raise DkError(msg) from None
    if result.returncode != 0:
        msg = f"gh {' '.join(args[:3])}: {result.stderr.strip()}"
        raise DkError(msg)
    return result.stdout


def split(path: Path, lines: list[str], start: int) -> dict[str, str]:
    """The `## ` sections after line ``start``, by heading.

    Raises:
        DkError: an unknown heading, or text before the first one.
    """
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for number, line in enumerate(lines[start:], start + 1):
        if (heading := HEADING.match(line)) is not None:
            if (name := heading.group(1)) not in SECTIONS:
                msg = f"{path}:{number}: unknown section {name!r}; use {', '.join(SECTIONS)}"
                raise DkError(msg)
            current = sections.setdefault(name, [])
        elif current is not None:
            current.append(line)
        elif line.strip():
            msg = f"{path}:{number}: text before the first `## ` section"
            raise DkError(msg)
    return {name: "\n".join(found).strip() for name, found in sections.items()}


def parse(path: Path) -> Draft:
    """The draft's title, its sections and its paths.

    Raises:
        DkError: no such file, no `# title` first, an unknown or missing section, or an empty
            required one.
    """
    if not path.is_file():
        msg = f"{path}: not found; write the draft: # title, then ## {', ## '.join(SECTIONS)}"
        raise DkError(msg)
    lines = path.read_text().splitlines()
    first = next((n for n, line in enumerate(lines) if line.strip()), 0)
    title = TITLE.match(lines[first]) if lines else None
    if title is None:
        msg = f"{path}:{first + 1}: the draft starts with a `# title` line"
        raise DkError(msg)
    text = split(path, lines, first + 1)
    if missing := [name for name in SECTIONS if name not in text]:
        msg = f"{path}: no `## {missing[0]}` section (the sections are {', '.join(SECTIONS)})"
        raise DkError(msg)
    if empty := [name for name in REQUIRED if not text[name]]:
        msg = f"{path}: `## {empty[0]}` is empty: say what you saw and what you expected"
        raise DkError(msg)
    paths = [line.strip().removeprefix("- ").strip("`") for line in text["Paths"].splitlines()]
    return Draft(title.group(1).strip(), text, [p for p in paths if p])


# owner/repo as GitHub spells them; anything else is not reported.
SLUG = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SCP = re.compile(r"git@github\.com:(?P<path>[^\s:@]+)")


def slug(url: str) -> str:
    """``owner/repo`` of a GitHub remote URL, else ``unknown``; never any other part of the URL.

    A scheme URL (``https://``, ``ssh://``) must have the host github.com; its userinfo (where a
    token would be) is never read. The scp form must be exactly ``git@github.com:owner/repo``.
    """
    url = url.strip()
    if "://" in url:
        try:
            parts = urlsplit(url)
            host = parts.hostname
        except ValueError:
            return "unknown"
        path = parts.path if host == "github.com" else ""
    elif found := SCP.fullmatch(url):
        path = found["path"]
    else:
        path = ""
    path = path.strip("/").removesuffix(".git")
    return path if SLUG.fullmatch(path) else "unknown"


def remote(root: Path) -> str:
    """Origin as ``owner/repo``, never its URL.

    A remote URL can carry credentials, and the issue is public.
    """
    found = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return slug(found.stdout) if found.returncode == 0 else "none (no origin remote)"


def body(root: Path, draft: Draft) -> str:
    """The issue body: the draft's sections, then the facts dk knows."""
    known = facts.load(root)
    sections = [f"## {name}\n\n{draft.sections[name] or '(none)'}" for name in SECTIONS[:3]]
    listed = "\n".join(f"- `{path}`" for path in draft.paths) or "(none)"
    why = template_why.report(root, draft.paths) if draft.paths else "(no paths)"
    found = [
        f"- repo: {remote(root)}",
        f"- template: {known.answers.get('_commit') or 'unknown'}",
        f"- stacks: {', '.join(known.stacks) or '(none)'}",
        f"- kind: {known.kind}",
        f"- dk: {__version__}",
    ]
    return (
        "\n\n".join(
            [
                *sections,
                f"## Paths\n\n{listed}",
                "## Facts (dk friction)\n\n" + "\n".join(found),
                f"### dk template-why\n\n```text\n{why}\n```",
            ]
        )
        + "\n"
    )


def template_core(root: Path) -> str:
    """``owner/template-core``: the template this repo was rendered from (`_src_path`).

    `gh:owner/repo` or any GitHub remote URL `slug` reads; the source itself is never echoed (a
    URL may carry a token).

    Raises:
        DkError: no answers file, or its `_src_path` is not template-core on GitHub.
    """
    source = str(facts.load(root).answers.get("_src_path") or "").strip()
    name = source.removeprefix("gh:") if source.startswith("gh:") else slug(source)
    owner, _, repo = name.removesuffix(".git").partition("/")
    if repo != TEMPLATE or not SLUG.fullmatch(name):
        msg = (
            f"{facts.ANSWERS}: _src_path is not template-core on GitHub (gh:<owner>/template-core);"
            " file the issue there by hand"
        )
        raise DkError(msg)
    return f"{owner}/{TEMPLATE}"


def search(root: Path, title: str) -> tuple[int, str] | None:
    """The first open friction issue whose title has the title's words: (number, url)."""
    words = " ".join(WORD.findall(title))
    out = gh(
        root, "issue", "list", "-R", template_core(root), "--label", LABEL, "--state", "open",
        "--search", f"{words} in:title", "--json", "number,title,url",
    )  # fmt: skip
    found = json.loads(out or "[]")
    if not isinstance(found, list) or not found or not isinstance(found[0], dict):
        return None
    first = found[0]
    return int(first["number"]), str(first["url"])


def main(root: Path, draft_path: Path, *, dry_run: bool, no_search: bool) -> int:
    draft = parse(draft_path)
    text = body(root, draft)
    template = template_core(root)
    match = None if no_search else search(root, draft.title)
    if dry_run:
        action = (
            f"comment on #{match[0]} ({match[1]})"
            if match is not None
            else f"create {draft.title!r} in {template} with the label {LABEL}"
        )
        print(f"dry run: would {action}; nothing written\n\n{text}", end="")
        return 0
    with tempfile.NamedTemporaryFile("w", suffix=".md") as file:
        file.write(text)
        file.flush()
        if match is not None:
            url = gh(
                root,
                "issue",
                "comment",
                str(match[0]),
                "-R",
                template,
                "--body-file",
                file.name,
            )
        else:
            url = gh(
                root, "issue", "create", "-R", template, "--title", draft.title,
                "--label", LABEL, "--body-file", file.name,
            )  # fmt: skip
    print(url.strip())
    return 0
