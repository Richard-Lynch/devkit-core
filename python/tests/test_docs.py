"""`dk docs`: REPO.md, PURPOSE.md and MODULE.md in a throwaway repo, and REPO.md's index."""

import json
from pathlib import Path

import pytest

from devkit_core import docs, facts
from devkit_core.cli import main
from devkit_core.facts import DkError, Layout
from tests.conftest import PACKAGE, Writer, git
from tests.test_repo_checks import CI_PYTHON, agent_sessions

MODULES = f"python/src/{PACKAGE}/modules"
REPO_MD = """\
---
name: demo-proj
summary: A demo.
owner: '@me'
stacks: [python]
entrypoints: [make]
---
# demo-proj

Prose before.

<!-- dk:index:start -->
<!-- dk:index:end -->

Prose after.
"""


def purpose(name: str, *, committed: bool = True, text: str = "") -> str:
    flag = "true" if committed else "false"
    return (
        f"---\nname: {name}\npurpose: {text or name.title() + ' things.'}\nowner: project\n"
        f"committed: {flag}\ncontents: [PURPOSE.md]\n---\n# {name}\n"
    )


def module(name: str, depends_on: str = "[]") -> str:
    return (
        f"---\nname: {name}\nsummary: The {name} module.\nowner: project\nstatus: active\n"
        f"depends_on: {depends_on}\ninterfaces: []\n---\n# {name}\n"
    )


@pytest.fixture
def documented(repo: Path, put: Writer) -> Path:
    """A repo whose docs are all valid, the index written."""
    put("REPO.md", REPO_MD)
    put("docs/PURPOSE.md", purpose("docs"))
    put("logs/PURPOSE.md", purpose("logs", committed=False))
    put(".gitignore", "/logs/*\n!/logs/PURPOSE.md\n/dist/\n")
    put("dist/junk.txt", "")
    put("python/PURPOSE.md", purpose("python"))
    put(f"{MODULES}/__init__.py", "")
    put(f"{MODULES}/common/MODULE.md", module("common"))
    put(f"{MODULES}/hello/MODULE.md", module("hello"))
    put(f"{MODULES}/games/MODULE.md", module("games", "[hello]"))
    put(f"{MODULES}/__pycache__/x.pyc", "")
    git(repo, "add", "-A")
    assert docs.write_index(Layout(facts.load(repo))) == 0
    return repo


def run(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = main(["docs", *args, "--root", str(root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_a_documented_repo_passes(documented: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(documented, capsys, "check")
    assert code == 0, out
    assert out == "docs: 7 checked, no problem(s)\n"


def test_the_index_lists_directories_and_modules(documented: Path) -> None:
    text = (documented / "REPO.md").read_text()
    assert text.startswith(REPO_MD.split("<!-- dk:index:start -->", maxsplit=1)[0])
    assert "<!-- dk:index:end -->\n\n## Required checks\n\n<!-- dk:checks -->" in text
    assert text.endswith("<!-- /dk:checks -->\n\nProse after.\n")
    assert "- [`docs/`](docs/PURPOSE.md): Docs things." in text
    assert "- [`logs/`](logs/PURPOSE.md): Logs things." in text
    assert "dist/" not in text  # ignored whole: not a directory the repo describes
    assert (
        f"- [`games`]({MODULES}/games/MODULE.md): The games module. (depends on: `hello`)" in text
    )
    assert f"- [`hello`]({MODULES}/hello/MODULE.md): The hello module. (depends on: none)" in text
    assert "__pycache__" not in text


def test_index_is_idempotent(documented: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = (documented / "REPO.md").read_text()
    assert run(documented, capsys, "index") == (0, "REPO.md: index up to date\n")
    assert (documented / "REPO.md").read_text() == before


def test_a_changed_summary_makes_the_index_stale(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put("docs/PURPOSE.md", purpose("docs", text="Guides."))
    code, out = run(documented, capsys, "check")
    assert code == 1
    assert "REPO.md: the index is stale: run `make docs-index`" in out
    assert run(documented, capsys, "index")[0] == 0
    assert run(documented, capsys, "check")[0] == 0


def test_a_new_directory_needs_a_purpose(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put("tools/dev.py", "")
    code, out = run(documented, capsys, "check")
    assert code == 1
    assert "tools/PURPOSE.md: missing; every PURPOSE.md location needs one" in out


def test_a_new_module_needs_a_module_md(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put(f"{MODULES}/notes/__init__.py", "")
    code, out = run(documented, capsys, "check")
    assert code == 1
    assert f"{MODULES}/notes/MODULE.md: missing" in out


@pytest.mark.parametrize(
    ("rel", "text", "why"),
    [
        ("docs/PURPOSE.md", purpose("documents"), "name is 'documents'; it must be the directory"),
        (f"{MODULES}/hello/MODULE.md", module("hi"), "name is 'hi'; it must be the directory's"),
        ("docs/PURPOSE.md", purpose("docs").replace("owner: project", "owner: me"), "owner:"),
        ("docs/PURPOSE.md", "# no frontmatter\n", "docs/PURPOSE.md:1: no frontmatter"),
        (
            f"{MODULES}/hello/MODULE.md",
            module("hello").replace("depends_on: []", "depends_on:\n- x"),
            f"{MODULES}/hello/MODULE.md:6: depends_on has no value",
        ),
        ("REPO.md", REPO_MD.replace("stacks: [python]", "stacks: [python, db]"), "says [python]"),
        ("REPO.md", REPO_MD.replace("stacks: [python]", "stacks: python"), "stacks: expected"),
        ("REPO.md", REPO_MD.replace("<!-- dk:index:end -->\n", ""), "needs one <!-- dk:index"),
    ],
    ids=["purpose-name", "module-name", "owner", "no-frontmatter", "block-list", "stacks",
         "stacks-type", "no-end-marker"],
)  # fmt: skip
def test_near_misses_say_file_and_why(
    documented: Path,
    put: Writer,
    capsys: pytest.CaptureFixture[str],
    rel: str,
    text: str,
    why: str,
) -> None:
    put(rel, text)
    code, out = run(documented, capsys, "check")
    assert code == 1
    assert why in out


def test_index_refuses_while_docs_are_invalid(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put("docs/PURPOSE.md", "# none\n")
    before = (documented / "REPO.md").read_text()
    code, out = run(documented, capsys, "index")
    assert code == 1
    assert "not written; fix the docs above first" in out
    assert (documented / "REPO.md").read_text() == before


def test_index_without_markers_says_where_they_go(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put(
        "REPO.md",
        REPO_MD.replace("<!-- dk:index:start -->\n", "").replace("<!-- dk:index:end -->\n", ""),
    )
    code, out = run(documented, capsys, "index")
    assert code == 1
    assert "dk: REPO.md: needs one <!-- dk:index:start --> line" in out


@pytest.mark.parametrize(
    ("ignore", "why"),
    [
        ("/dist/\n", "committed is false but logs/ is not ignored"),
        ("/dist/\n/logs/\n", "ignored itself, so it cannot be committed"),
    ],
)
def test_uncommitted_directories_must_be_ignored_but_their_purpose(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str], ignore: str, why: str
) -> None:
    put(".gitignore", ignore)
    code, out = run(documented, capsys, "check")
    assert code == 1
    assert why in out
    assert "gitignore it as `/logs/*` plus `!/logs/PURPOSE.md`" in out


def test_uncommitted_directories_track_nothing_else(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put("logs/session one.log", "x")
    git(documented, "add", "--force", "logs/session one.log")
    code, out = run(documented, capsys, "check")
    assert code == 1
    assert "committed is false but git tracks logs/session one.log; `git rm --cached` them" in out


def test_a_committed_directory_may_be_ignored_in_part(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put(".gitignore", "/logs/*\n!/logs/PURPOSE.md\n/dist/\n/docs/build/\n")
    assert run(documented, capsys, "check")[0] == 0


def test_flat_layout_finds_modules_at_the_root(repo: Path, put: Writer) -> None:
    put(f"src/{PACKAGE}/modules/hello/MODULE.md", module("hello"))
    layout = Layout(facts.load(repo), "flat")
    assert docs.module_dirs(layout) == [repo / "src" / PACKAGE / "modules" / "hello"]


def test_every_stack_is_searched_for_modules(repo: Path, put: Writer) -> None:
    put(".copier-answers.yml", f"project_name: p\npackage_name: {PACKAGE}\nstacks: [python, web]\n")
    put(f"web/src/{PACKAGE}/modules/ui/MODULE.md", module("ui"))
    put(f"{MODULES}/hello/MODULE.md", module("hello"))
    found = docs.module_dirs(Layout(facts.load(repo)))
    assert [p.name for p in found] == ["hello", "ui"]


def test_git_failure_is_reported(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    (repo / ".git").rename(repo / "not-git")
    with pytest.raises(DkError, match="git check-ignore failed"):
        docs.ignored(repo, ["x"])


@pytest.mark.parametrize("kind", ["repo", "purpose", "module"])
def test_schema_prints_json(capsys: pytest.CaptureFixture[str], kind: str) -> None:
    assert main(["docs", "schema", kind]) == 0
    assert json.loads(capsys.readouterr().out)["title"].startswith(kind.upper())


def test_a_core_only_repo_checks_and_indexes_its_docs(
    repo: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    """No package_name, no python stack: docs work, and there are simply no modules."""
    put(".copier-answers.yml", "project_name: infra\nstacks: []\n")
    put("REPO.md", REPO_MD.replace("stacks: [python]", "stacks: []"))
    put("docs/PURPOSE.md", purpose("docs"))
    assert run(repo, capsys, "index") == (0, "REPO.md: index rewritten\n")
    assert run(repo, capsys, "check") == (0, "docs: 2 checked, no problem(s)\n")
    assert "**Modules**" not in (repo / "REPO.md").read_text()


def row(context: str, ruleset: str, workflow: str, local: str) -> str:
    link = f"[`{workflow}`](.github/workflows/{workflow})"
    return f"| `{context} (devcontainer)` | `{ruleset}` | {link} | `{local}` |"


REQUIRED_CHECKS = "\n".join(
    [
        "<!-- dk:checks -->",
        "<!-- generated by `make docs-index` from .github/rulesets/*.json: do not edit -->",
        "",
        "| Required check | Ruleset | Workflow | Run locally |",
        "| --- | --- | --- | --- |",
        row("python / make python-check", "ci-python", "python.yml", "make python-check"),
        row("python / make python-audit", "ci-python", "python.yml", "make python-audit"),
        *(
            row(f"python / make test-on {v}", "ci-python", "python.yml", f"make test-on PYTHON={v}")
            for v in ("3.13", "3.14", "3.15")
        ),
        row("core / make check-core", "main", "core.yml", "make check-core"),
        "",
        docs.GATE,
        "Any other job is optional; a skipped optional job is not missing evidence.",
        "<!-- /dk:checks -->",
    ]
)


def test_the_required_checks_table(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    agent_sessions(put)
    code, out = run(documented, capsys, "check")
    assert code == 1
    assert "REPO.md: the required checks are stale: run `make docs-index`" in out
    assert run(documented, capsys, "index") == (0, "REPO.md: index rewritten\n")
    text = (documented / "REPO.md").read_text()
    assert f"## Required checks\n\n{REQUIRED_CHECKS}\n\nProse after.\n" in text
    assert run(documented, capsys, "check")[0] == 0


def test_a_ruleset_change_makes_the_checks_stale(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    agent_sessions(put)
    run(documented, capsys, "index")
    put(".github/rulesets/ci-python.json", json.dumps({**CI_PYTHON, "enforcement": "disabled"}))
    code, out = run(documented, capsys, "check")
    assert code == 1
    assert "REPO.md: the required checks are stale: run `make docs-index`" in out
    assert "python-check" in (documented / "REPO.md").read_text()  # check never writes
    run(documented, capsys, "index")
    assert "python-check" not in (documented / "REPO.md").read_text()


def test_a_repo_md_without_the_block_fails_until_indexed(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    """A REPO.md seeded before the block existed: check says so, and index adds it."""
    put("REPO.md", REPO_MD)
    run(documented, capsys, "index")
    text = (documented / "REPO.md").read_text()
    put("REPO.md", text[: text.index("\n\n## Required checks")] + "\n\nProse after.\n")
    code, out = run(documented, capsys, "check")
    assert code == 1
    assert "REPO.md: no required-checks block (<!-- dk:checks -->): run `make docs-index`" in out
    assert run(documented, capsys, "index") == (0, "REPO.md: index rewritten\n")
    assert (documented / "REPO.md").read_text() == text


def test_the_block_is_refreshed_where_it_is(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    """The template places the markers itself; index never moves them or adds a heading."""
    placed = REPO_MD.replace(
        "Prose before.\n", "Prose before.\n\n## Checks\n\n<!-- dk:checks -->\n<!-- /dk:checks -->\n"
    )
    put("REPO.md", placed)
    agent_sessions(put)
    assert run(documented, capsys, "index")[0] == 0
    text = (documented / "REPO.md").read_text()
    assert f"## Checks\n\n{REQUIRED_CHECKS}\n" in text
    assert "## Required checks" not in text
    assert text.endswith("<!-- dk:index:end -->\n\nProse after.\n")


def test_a_broken_checks_block_says_where_it_goes(
    documented: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (documented / "REPO.md").read_text()
    put("REPO.md", text.replace("<!-- /dk:checks -->", ""))
    for action in ("check", "index"):
        code, out = run(documented, capsys, action)
        assert code == 1
        assert "REPO.md: needs one <!-- dk:checks --> line and one <!-- /dk:checks -->" in out
        assert "where the generated required-checks table goes" in out
