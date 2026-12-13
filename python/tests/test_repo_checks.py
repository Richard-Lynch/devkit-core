"""`dk repo checks` and the read-only parts of `dk repo check`, on agent-sessions' real rulesets."""

import json
import re
from pathlib import Path

import pytest

from devkit_core import repo
from devkit_core.cli import main
from devkit_core.repo import Check, Repo, RepoError
from tests.conftest import Writer
from tests.test_repo import Api, FakeGitHub

ACTIONS = 15368  # GitHub Actions' app id, the integration_id every generated ruleset names


def status_checks(*contexts: str) -> dict[str, object]:
    return {
        "type": "required_status_checks",
        "parameters": {
            "do_not_enforce_on_create": False,
            "strict_required_status_checks_policy": False,
            "required_status_checks": [{"context": c, "integration_id": ACTIONS} for c in contexts],
        },
    }


DEFAULT_BRANCH = {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}
# agent-sessions' .github/rulesets/ (2026-12-13), byte for byte in what dk reads.
CI_PYTHON = {
    "name": "ci-python",
    "target": "branch",
    "enforcement": "active",
    "conditions": DEFAULT_BRANCH,
    "bypass_actors": [],
    "rules": [
        status_checks(
            "python / make python-check (devcontainer)",
            "python / make python-audit (devcontainer)",
            "python / make test-on 3.13 (devcontainer)",
            "python / make test-on 3.14 (devcontainer)",
            "python / make test-on 3.15 (devcontainer)",
        )
    ],
}
MAIN = {
    "name": "main",
    "target": "branch",
    "enforcement": "active",
    "conditions": DEFAULT_BRANCH,
    "bypass_actors": [],
    "rules": [
        {"type": "deletion"},
        {"type": "non_fast_forward"},
        {"type": "required_linear_history"},
        {
            "type": "pull_request",
            "parameters": {
                "allowed_merge_methods": ["squash"],
                "required_approving_review_count": 0,
                "required_review_thread_resolution": True,
            },
        },
        status_checks("core / make check-core (devcontainer)"),
    ],
}
TAGS = {
    "name": "version-tags",
    "target": "tag",
    "enforcement": "active",
    "conditions": {"ref_name": {"include": ["refs/tags/v*"], "exclude": []}},
    "bypass_actors": [],
    "rules": [{"type": "update"}, {"type": "deletion"}, {"type": "non_fast_forward"}],
}
CALLER = """\
# managed by template-core: the {job}'s gate
name: {job}
on:
  pull_request:
jobs:
  {job}:
    uses: Richard-Lynch/workflows-python/.github/workflows/python.yml@v3.2.1
    with:
      target: {target}
"""
DOCS = """\
name: docs
on: push
jobs:
  build: # the site
    runs-on: ubuntu-latest
    steps: []
  'deploy':
    name: "Publish pages"
    runs-on: ubuntu-latest
"""
CONTEXTS = [
    "python / make python-check (devcontainer)",
    "python / make python-audit (devcontainer)",
    "python / make test-on 3.13 (devcontainer)",
    "python / make test-on 3.14 (devcontainer)",
    "python / make test-on 3.15 (devcontainer)",
    "core / make check-core (devcontainer)",
]


def agent_sessions(put: Writer) -> None:
    """agent-sessions' rulesets and its workflows' callers."""
    put(".github/rulesets/ci-python.json", json.dumps(CI_PYTHON))
    put(".github/rulesets/main.json", json.dumps(MAIN))
    put(".github/rulesets/tags.json", json.dumps(TAGS))
    put(".github/workflows/core.yml", CALLER.format(job="core", target="check-core"))
    put(".github/workflows/python.yml", CALLER.format(job="python", target="python-check"))
    put(".github/workflows/docs.yml", DOCS)


@pytest.fixture
def sessions(repo: Path, put: Writer) -> Path:
    agent_sessions(put)
    return repo


def test_agent_sessions_six_required_checks(sessions: Path) -> None:
    found = repo.required_checks(sessions)
    assert [check.context for check in found] == CONTEXTS
    assert found[2] == Check(
        context="python / make test-on 3.13 (devcontainer)",
        ruleset="ci-python",
        workflow=".github/workflows/python.yml",
        local="make test-on PYTHON=3.13",
        integration_id=ACTIONS,
    )
    assert found[5] == Check(
        context="core / make check-core (devcontainer)",
        ruleset="main",
        workflow=".github/workflows/core.yml",
        local="make check-core",
        integration_id=ACTIONS,
    )


def test_checks_json_is_for_tools(sessions: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["repo", "checks", "--json", "--root", str(sessions)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [item["context"] for item in listed] == CONTEXTS
    assert listed[0] == {
        "context": "python / make python-check (devcontainer)",
        "ruleset": "ci-python",
        "workflow": ".github/workflows/python.yml",
        "local": "make python-check",
        "integration_id": ACTIONS,
    }


def test_checks_table(sessions: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["repo", "checks", "--root", str(sessions)]) == 0
    rows = [re.split(r"  +", line) for line in capsys.readouterr().out.splitlines()]
    assert rows[0] == ["CHECK", "RULESET", "WORKFLOW", "LOCAL"]
    assert rows[-1] == [
        "core / make check-core (devcontainer)",
        "main",
        ".github/workflows/core.yml",
        "make check-core",
    ]
    assert len(rows) == 7


def test_no_rulesets_means_no_required_checks(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["repo", "checks", "--root", str(repo)]) == 0
    assert capsys.readouterr().out == "no ruleset in .github/rulesets/ requires a status check\n"
    assert main(["repo", "checks", "--json", "--root", str(repo)]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_only_active_branch_rulesets_require_checks(sessions: Path, put: Writer) -> None:
    put(".github/rulesets/ci-python.json", json.dumps({**CI_PYTHON, "enforcement": "evaluate"}))
    put(
        ".github/rulesets/tags.json",
        json.dumps({**TAGS, "rules": [status_checks("tag / make sign")]}),
    )
    assert [c.context for c in repo.required_checks(sessions)] == [CONTEXTS[-1]]


@pytest.mark.parametrize(
    ("context", "local"),
    [
        ("core / make check-core (devcontainer)", "make check-core"),
        ("python / make test-on 3.13 (devcontainer)", "make test-on PYTHON=3.13"),
        ("web / make web-check", "make web-check"),
        ("lint / make lint ARGS=-x", "make lint ARGS=-x"),
        ("core / make ${{ inputs.audit }} (devcontainer)", ""),
        ("build", ""),
    ],
)
def test_the_local_target_comes_from_the_context(context: str, local: str) -> None:
    assert repo.local_target(context) == local


@pytest.mark.parametrize(
    ("context", "workflow"),
    [
        ("core / make check-core (devcontainer)", ".github/workflows/core.yml"),
        ("build", ".github/workflows/docs.yml"),  # a plain job's id
        ("Publish pages", ".github/workflows/docs.yml"),  # a plain job's name
        ("release / tag", ""),  # no workflow has a `release` job
        ("on", ""),  # a top-level key is not a job
    ],
)
def test_the_workflow_comes_from_the_callers_job(
    sessions: Path, context: str, workflow: str
) -> None:
    assert repo.workflow_of(sessions, context) == workflow


def live(root: Path, *, runs: list[str] | None = None) -> Api:
    """GitHub as a read-only token sees it: rulesets without bypass_actors, and main's runs."""
    table: Api = {}
    rulesets = repo.declared_rulesets(root)
    table["GET", "repos/o/r/rulesets"] = [
        {"name": n, "id": i, "source_type": "Repository"} for i, n in enumerate(rulesets)
    ]
    for i, ruleset in enumerate(rulesets.values()):
        seen = {key: value for key, value in ruleset.items() if key != "bypass_actors"}
        table["GET", f"repos/o/r/rulesets/{i}"] = {**seen, "id": i}
    table["GET", "repos/o/r"] = {"default_branch": "main"}
    table["GET", "repos/o/r/commits/main"] = {"sha": "abc1234def"}
    reported = [{"name": name, "app": {"id": ACTIONS}} for name in (runs or CONTEXTS)]
    table["GET", "repos/o/r/commits/abc1234def/check-runs?per_page=100&page=1"] = {
        "total_count": len(reported),
        "check_runs": reported,
    }
    return table


def check(
    root: Path, table: Api, capsys: pytest.CaptureFixture[str], *parts: str
) -> tuple[int, str]:
    code = repo.main(root, "check", FakeGitHub(root, table), parts=parts)
    return code, capsys.readouterr().out


def test_read_only_parts_pass_on_a_matching_repo(
    sessions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """bypass_actors, which GitHub hides from a non-admin token, is not compared."""
    assert check(sessions, live(sessions), capsys, *repo.PARTS) == (0, "o/r: matches .github/\n")


def test_a_hand_edited_ruleset_names_the_ruleset_and_field(
    sessions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    table = live(sessions)
    edited = table["GET", "repos/o/r/rulesets/0"]
    assert isinstance(edited, dict)
    table["GET", "repos/o/r/rulesets/0"] = {**edited, "rules": [], "enforcement": "disabled"}
    code, out = check(sessions, table, capsys, "rulesets")
    assert code == 1
    lines = out.splitlines()
    assert lines[0] == "ruleset 'ci-python' enforcement: want 'active', live 'disabled'"
    assert lines[1].startswith("ruleset 'ci-python' rules: want [")
    assert lines[-1] == "o/r: 2 difference(s); run `make repo-apply` on the host"


def test_rulesets_only_reads_nothing_but_rulesets(
    sessions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    table = {key: value for key, value in live(sessions).items() if "rulesets" in key[1]}
    assert check(sessions, table, capsys, "rulesets") == (0, "o/r: matches .github/\n")


def test_a_renamed_job_is_a_context_that_never_reported(
    sessions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    renamed = [*CONTEXTS[:2], "python / make test-on ${{ matrix.python }} (devcontainer)"]
    code, out = check(sessions, live(sessions, runs=[*renamed, CONTEXTS[5]]), capsys, "contexts")
    assert code == 1
    lines = out.splitlines()
    assert lines[0] == (
        "required check 'python / make test-on 3.13 (devcontainer)' (ruleset 'ci-python'): "
        "never reported on main abc1234; .github/workflows/python.yml no longer produces it: "
        "rename the job back, or change the ruleset's context and run `make repo-apply`"
    )
    assert len(lines) == 4
    assert lines[-1] == "o/r: 3 difference(s)"


def test_a_run_from_another_app_does_not_count(
    sessions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    table = live(sessions)
    page = table["GET", "repos/o/r/commits/abc1234def/check-runs?per_page=100&page=1"]
    assert isinstance(page, dict)
    runs = page["check_runs"]
    assert isinstance(runs, list)
    runs[5] = {"name": CONTEXTS[5], "app": {"id": 1}}
    code, out = check(sessions, table, capsys, "contexts")
    assert code == 1
    assert "'core / make check-core (devcontainer)' (ruleset 'main'): never reported" in out


def test_without_an_integration_id_any_app_counts(sessions: Path, put: Writer) -> None:
    contexts = [{"context": "lint"}, {"context": "docs"}]
    rule = {"type": "required_status_checks", "parameters": {"required_status_checks": contexts}}
    put(".github/rulesets/main.json", json.dumps({**MAIN, "rules": [rule]}))
    put(".github/rulesets/ci-python.json", json.dumps({**CI_PYTHON, "enforcement": "disabled"}))
    table = live(sessions)
    path = "repos/o/r/commits/abc1234def/check-runs?per_page=100&page=1"
    table["GET", path] = {"check_runs": [{"name": "lint", "app": {"id": 1}}, {"name": "x"}]}
    found = Repo(sessions, FakeGitHub(sessions, table)).context_differences("o/r")
    assert found == [
        (
            "required check 'docs' (ruleset 'main'): never reported on main abc1234; no workflow "
            "in .github/workflows/ produces it: rename the job back, or change the ruleset's "
            "context and run `make repo-apply`"
        )
    ]


def test_check_runs_are_read_page_by_page(sessions: Path) -> None:
    table = live(sessions)
    first = [{"name": f"other {i}", "app": {"id": ACTIONS}} for i in range(repo.PAGE)]
    path = "repos/o/r/commits/abc1234def/check-runs?per_page=100&page={}"
    rest = table["GET", path.format(1)]
    table["GET", path.format(1)] = {"total_count": 106, "check_runs": first}
    table["GET", path.format(2)] = rest
    assert Repo(sessions, FakeGitHub(sessions, table)).context_differences("o/r") == []


class Refusing(FakeGitHub):
    """GitHub answering every rulesets or check-runs read with ``error``."""

    def __init__(self, root: Path, table: Api, error: str) -> None:
        super().__init__(root, table)
        self.error = error

    def call(self, method: str, path: str, body: object = None) -> object:
        if "rulesets" in path or "check-runs" in path:
            msg = f"gh api {method} {path}: {self.error}"
            raise RepoError(msg)
        return super().call(method, path, body)


@pytest.mark.parametrize("part", repo.PARTS)
def test_a_refused_read_names_the_endpoint_and_the_token(sessions: Path, part: str) -> None:
    github = Refusing(sessions, live(sessions), "HTTP 403: Resource not accessible by integration")
    with pytest.raises(RepoError) as raised:
        repo.main(sessions, "check", github, parts=[part])
    message = str(raised.value)
    assert message.startswith("gh api GET repos/o/r/")
    assert "HTTP 403: Resource not accessible by integration: this token cannot read it" in message
    assert "it may need a GitHub App token, template-core#115" in message


def test_other_gh_failures_pass_through(sessions: Path) -> None:
    github = Refusing(sessions, live(sessions), "HTTP 502: Bad Gateway")
    with pytest.raises(RepoError, match=r"HTTP 502: Bad Gateway$"):
        repo.main(sessions, "check", github, parts=["rulesets"])


def test_contexts_need_no_api_call_without_required_checks(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert check(repo, {}, capsys, "contexts") == (0, "o/r: matches .github/\n")


@pytest.mark.parametrize(
    ("argv", "why"),
    [
        (["repo", "apply", "--contexts"], "--rulesets-only and --contexts go with `dk repo check`"),
        (["repo", "checks", "--rulesets-only"], "--rulesets-only and --contexts go with"),
        (["repo", "check", "--json"], "--json goes with `dk repo checks` only"),
    ],
)
def test_flags_belong_to_their_action(
    repo: Path, capsys: pytest.CaptureFixture[str], argv: list[str], why: str
) -> None:
    assert main([*argv, "--root", str(repo)]) == 1
    assert why in capsys.readouterr().err
