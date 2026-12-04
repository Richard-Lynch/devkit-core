"""`dk release classify`: the diff since the last tag, in real git repos, with spike S3's rules."""

import json
from pathlib import Path

import pytest

from devkit_core import classify
from devkit_core.cli import main
from tests.conftest import Writer, git

TOOL_RULES = {
    "template_owned": [
        ".copier-answers.yml",
        ".github/workflows/ci.yml",
        "Makefile",
        ".devcontainer/**",
    ],
    "shipped": ["src/**", ".github/workflows/**", "pyproject.toml"],
    "pin_files": [],
    "pin_line": "^$",
}
CORE_RULES = {
    "template_owned": [],
    "shipped": ["template/**", "copier.yml"],
    "pin_files": ["template/Dockerfile.jinja", "copier.yml"],
    "pin_line": (
        r'^\s*(ARG [A-Z0-9_]+_VERSION=\S+|default: "?[\w.]+"? # renovate: '
        r"datasource=\S+ depName=\S+)\s*$"
    ),
}
ANSWERS, TAKEN = ".copier-answers.yml", "_commit: v1.1.0\n"
DOCKERFILE = "template/Dockerfile.jinja"
PIN = 'dk:\n  default: "v1.0.0" # renovate: datasource=github-tags depName=o/dk\n'
BASE = {
    ".copier-answers.yml": "_commit: v1.0.0\n",
    "Makefile": "check:\n",
    "README.md": "# x\n",
    "src/pkg/a b.py": "x = 1\n",
    ".github/workflows/ci.yml": "on: push\n",
    "template/Dockerfile.jinja": "FROM x\nARG DK_VERSION=1.0.0\n",
    "copier.yml": PIN,
    "template/README.md.jinja": "hi\n",
}


@pytest.fixture
def tagged(repo: Path, put: Writer) -> Path:
    """A repo with BASE committed and tagged v1.0.0."""
    for rel, text in BASE.items():
        put(rel, text)
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "base")
    git(repo, "tag", "v1.0.0")
    put(".github/release-rules.json", json.dumps(TOOL_RULES))
    put("core-rules.json", json.dumps(CORE_RULES))
    return repo


def change(repo: Path, put: Writer, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        if text is None:
            (repo / rel).unlink()
        else:
            put(rel, text)
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "change")


@pytest.mark.parametrize(
    ("rules", "files", "verdict"),
    [
        ("tool", {"src/pkg/a b.py": "x = 2\n"}, "shipped-surface"),
        ("tool", {ANSWERS: TAKEN, "Makefile": "x:\n"}, "template-update-only"),
        ("tool", {".github/workflows/ci.yml": "on: pull_request\n"}, "template-update-only"),
        ("tool", {".github/workflows/reusable.yml": "on: workflow_call\n"}, "shipped-surface"),
        ("tool", {"README.md": "# y\n"}, "none"),
        ("tool", {"src/pkg/a b.py": None}, "shipped-surface"),
        ("tool", {ANSWERS: TAKEN, "src/pkg/new.py": ""}, "shipped-surface"),
        ("core", {"template/Dockerfile.jinja": "FROM x\nARG DK_VERSION=1.1.0\n"}, "pin-bump-only"),
        (
            "core",
            {"copier.yml": PIN.replace("v1.0.0", "v1.1.0")},
            "pin-bump-only",
        ),
        ("core", {DOCKERFILE: "FROM y\nARG DK_VERSION=1.1.0\n"}, "shipped-surface"),
        (
            "core",
            {"template/Dockerfile.jinja": "FROM x\nARG DK_VERSION=1.1.0\n", "README.md": "# z\n"},
            "pin-bump-only",
        ),
        ("core", {"template/README.md.jinja": "bye\n"}, "shipped-surface"),
    ],
    ids=[
        "shipped-source", "template-update", "own-ci-is-template-owned", "shipped-workflow",
        "docs-only", "deleted-source", "template-plus-shipped", "pin-arg", "pin-copier",
        "pin-file-with-other-change", "pin-plus-docs", "template-source",
    ],
)  # fmt: skip
def test_verdicts(
    tagged: Path,
    put: Writer,
    capsys: pytest.CaptureFixture[str],
    rules: str,
    files: dict[str, str | None],
    verdict: str,
) -> None:
    change(tagged, put, files)
    argv = ["release", "classify", "--root", str(tagged)]
    if rules == "core":
        argv += ["--rules", str(tagged / "core-rules.json")]
    assert main(argv) == classify.EXIT[verdict]
    assert capsys.readouterr().out == f"{verdict}\n"


def test_exit_codes() -> None:
    assert classify.EXIT == {
        "pin-bump-only": 0,
        "shipped-surface": 1,
        "template-update-only": 2,
        "none": 2,
    }


def test_base_overrides_the_last_tag(
    tagged: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    change(tagged, put, {"src/pkg/a b.py": "x = 2\n"})
    git(tagged, "tag", "v1.1.0")
    change(tagged, put, {"README.md": "# y\n"})
    assert main(["release", "classify", "--root", str(tagged)]) == 2
    assert capsys.readouterr().out == "none\n"
    assert main(["release", "classify", "--root", str(tagged), "--base", "v1.0.0"]) == 1


def test_no_tag_refuses(repo: Path, put: Writer, capsys: pytest.CaptureFixture[str]) -> None:
    put(".github/release-rules.json", json.dumps(TOOL_RULES))
    change(repo, put, {"src/x.py": ""})
    assert main(["release", "classify", "--root", str(repo)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no v* tag to compare with; the first release is a manual one" in captured.err


@pytest.mark.parametrize(
    ("rules", "why"),
    [
        (None, "No such file"),
        ("not json", "Expecting value"),
        ("[]", "must be a JSON object"),
        ({**TOOL_RULES, "shipped": "src/**"}, "shipped must be a list of globs"),
        ({**TOOL_RULES, "pin_files": [1]}, "pin_files must be a list of globs"),
        ({k: v for k, v in TOOL_RULES.items() if k != "pin_line"}, "pin_line must be a regex"),
        ({**TOOL_RULES, "pin_line": "("}, "pin_line: missing )"),
    ],
    ids=[
        "missing",
        "not-json",
        "not-object",
        "glob-string",
        "glob-type",
        "no-pin-line",
        "bad-regex",
    ],
)
def test_bad_rules_refuse(
    tagged: Path,
    put: Writer,
    capsys: pytest.CaptureFixture[str],
    rules: object,
    why: str,
) -> None:
    path = tagged / ".github" / "release-rules.json"
    if rules is None:
        path.unlink()
    else:
        put(".github/release-rules.json", rules if isinstance(rules, str) else json.dumps(rules))
    assert main(["release", "classify", "--root", str(tagged)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("refusing to classify: ")
    assert why in err


def test_the_repos_own_rules_classify_its_source_as_shipped() -> None:
    root = Path(__file__).resolve().parents[2]
    rules = classify.load_rules(root / classify.RULES)
    assert classify.classify({"python/src/devkit_core/cli.py": ["x"]}, rules) == "shipped-surface"
    assert classify.classify({"python/pyproject.toml": ["x"]}, rules) == "shipped-surface"
    assert classify.classify({".copier-answers.yml": ["x"]}, rules) == "template-update-only"
    assert classify.classify({"python/stack.mk": ["x"]}, rules) == "template-update-only"
    assert classify.classify({"python/tests/test_cli.py": ["x"]}, rules) == "none"
