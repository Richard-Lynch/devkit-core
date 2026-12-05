"""`dk release classify [--rules FILE] [--base REF]`: may the diff since the last tag be released?

Prints one verdict and exits with its code, so a release job can branch on it:

    pin-bump-only          0  only tool pins moved: auto-tag
    shipped-surface        1  what consumers receive changed: a manual release
    template-update-only   2  refuse: a template update alone never releases (no update cycles)
    none                   2  refuse: nothing a consumer receives changed

Rules (JSON, default `.github/release-rules.json`):

    {"template_owned": [globs],  files the template writes into this repo (+ .copier-answers.yml)
     "shipped":        [globs],  what consumers receive
     "pin_files":      [globs],  homes of pins
     "pin_line":       regex}    every +/- line in a pin file must match it

Order: template-owned paths are claimed first (a tool repo's own ci.yml is template-owned even when
`.github/workflows/**` is shipped), then pin-only changes, then shipped globs. Any error refuses
(exit 2): a broken rules file must never tag.
"""

import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import TypedDict

from devkit_core.facts import DkError

RULES = ".github/release-rules.json"
EXIT = {"pin-bump-only": 0, "shipped-surface": 1, "template-update-only": 2, "none": 2}
REFUSE = 2


class Rules(TypedDict):
    template_owned: list[str]
    shipped: list[str]
    pin_files: list[str]
    pin_line: str


def git(root: Path, *args: str) -> str:
    """Git's stdout.

    Raises:
        DkError: git failed.
    """
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        msg = f"git {' '.join(args)}: {result.stderr.strip()}"
        raise DkError(msg)
    return result.stdout


def load_rules(path: Path) -> Rules:
    """The rules file, checked for shape.

    Raises:
        DkError: missing, not JSON, or a key of the wrong type.
    """
    try:
        loaded = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        msg = f"{path}: {error}"
        raise DkError(msg) from None
    if not isinstance(loaded, dict):
        msg = f"{path}: must be a JSON object"
        raise DkError(msg)
    globs: dict[str, list[str]] = {}
    for key in ("template_owned", "shipped", "pin_files"):
        value = loaded.get(key)
        if not isinstance(value, list) or not all(isinstance(g, str) for g in value):
            msg = f"{path}: {key} must be a list of globs"
            raise DkError(msg)
        globs[key] = [str(g) for g in value]
    pin_line = loaded.get("pin_line")
    if not isinstance(pin_line, str):
        msg = f"{path}: pin_line must be a regex string"
        raise DkError(msg)
    try:
        re.compile(pin_line)
    except re.error as error:
        msg = f"{path}: pin_line: {error}"
        raise DkError(msg) from None
    return Rules(
        template_owned=globs["template_owned"],
        shipped=globs["shipped"],
        pin_files=globs["pin_files"],
        pin_line=pin_line,
    )


def matches(path: str, globs: list[str]) -> bool:
    return any(PurePosixPath(path).full_match(glob) for glob in globs)


def changed_lines(root: Path, base: str) -> dict[str, list[str]]:
    """Path -> its added and removed lines since ``base`` (a rename counts as both paths)."""
    paths = git(root, "diff", "--name-only", "-z", "--no-renames", f"{base}..HEAD").split("\0")
    out: dict[str, list[str]] = {}
    for path in filter(None, paths):
        diff = git(
            root, "diff", "--unified=0", "--no-color", "--no-renames", f"{base}..HEAD", "--", path
        )
        out[path] = [
            line[1:]
            for line in diff.splitlines()
            if line[:1] in {"+", "-"} and not line.startswith(("+++ ", "--- "))
        ]
    return out


def classify(diff: dict[str, list[str]], rules: Rules) -> str:
    pin_line = re.compile(rules["pin_line"])
    kinds: set[str] = set()
    for path, lines in diff.items():
        if matches(path, rules["template_owned"]):
            kinds.add("template")
        elif (
            matches(path, rules["pin_files"])
            and lines
            and all(pin_line.search(line) for line in lines)
        ):
            kinds.add("pin")
        elif matches(path, rules["shipped"]):
            kinds.add("shipped")
        else:
            kinds.add("other")  # docs, tests, repo-only files: never release on their own
    if "shipped" in kinds:
        return "shipped-surface"
    if "pin" in kinds:
        return "pin-bump-only"
    if "template" in kinds:
        return "template-update-only"
    return "none"


def last_tag(root: Path) -> str:
    """The newest `v*` tag reachable from HEAD.

    Raises:
        DkError: there is none.
    """
    try:
        return git(root, "describe", "--tags", "--abbrev=0", "--match", "v*").strip()
    except DkError:
        msg = "no v* tag to compare with; the first release is a manual one (or pass --base)"
        raise DkError(msg) from None


def main(root: Path, rules: Path | None, base: str | None) -> int:
    try:
        loaded = load_rules(rules or root / RULES)
        verdict = classify(changed_lines(root, base or last_tag(root)), loaded)
    except DkError as error:
        print(f"refusing to classify: {error}", file=sys.stderr)
        return REFUSE
    print(verdict)
    return EXIT[verdict]
