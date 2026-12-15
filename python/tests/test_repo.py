"""`dk repo`: GitHub settings as code, against a fake `gh api`."""

import json
import subprocess
from pathlib import Path

import pytest

from devkit_core import repo
from devkit_core.cli import main
from devkit_core.repo import GitHub, Repo, RepoError
from tests.conftest import Writer

type Api = dict[tuple[str, str], object]

MAIN = {
    "name": "main",
    "target": "branch",
    "enforcement": "active",
    "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
    "bypass_actors": [],
    "rules": [
        {"type": "deletion"},
        {"type": "pull_request", "parameters": {"required_approving_review_count": 0}},
    ],
}
CI_PYTHON = {
    "name": "ci-python",
    "target": "branch",
    "enforcement": "active",
    "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
    "bypass_actors": [],
    "rules": [
        {
            "type": "required_status_checks",
            "parameters": {"required_status_checks": [{"context": "python / make check"}]},
        }
    ],
}
SETTINGS = {
    "settings": {"allow_merge_commit": False, "delete_branch_on_merge": True},
    "environments": {"pypi": {"branches": ["main"]}},
    "pages": {"branch": "gh-pages", "path": "/"},
}


class FakeGitHub(GitHub):
    """GETs answer from the table (else 404); writes are recorded."""

    def __init__(self, root: Path, table: Api) -> None:
        super().__init__(root)
        self.table = table
        self.writes: list[tuple[str, str]] = []

    def call(self, method: str, path: str, body: object = None) -> object:
        if method != "GET":
            self.writes.append((method, path))
            return None
        if (method, path) not in self.table:
            msg = f"404 {path}"
            raise RepoError(msg)
        return json.loads(json.dumps(self.table[method, path]))

    def name(self) -> str:
        return "o/r"


@pytest.fixture
def declared(repo: Path, put: Writer) -> Path:
    put(".github/rulesets/main.json", json.dumps(MAIN))
    put(".github/rulesets/ci-python.json", json.dumps(CI_PYTHON))
    put(".github/repo-settings.json", json.dumps(SETTINGS))
    return repo


def matching_api(root: Path) -> Api:
    """What GitHub returns when it matches the files exactly."""
    local = Repo(root, FakeGitHub(root, {}))
    rulesets = local.rulesets()
    table: Api = {
        ("GET", "repos/o/r/rulesets"): [{"name": n, "id": i} for i, n in enumerate(rulesets)]
    }
    for i, ruleset in enumerate(rulesets.values()):
        rules = [
            {**rule, "parameters": {**rule["parameters"], "github_default": True}}
            if "parameters" in rule
            else rule
            for rule in ruleset["rules"]  # pyrefly: ignore[not-iterable] fixture data is a list
        ]
        table["GET", f"repos/o/r/rulesets/{i}"] = {**ruleset, "id": i, "rules": rules}
    table["GET", "repos/o/r"] = {**SETTINGS["settings"], "full_name": "o/r"}
    table["GET", "repos/o/r/environments/pypi"] = {}
    table["GET", "repos/o/r/environments/pypi/deployment-branch-policies"] = {
        "branch_policies": [{"name": "main"}]
    }
    table["GET", "repos/o/r/pages"] = {"source": SETTINGS["pages"]}
    table["GET", "repos/o/r/branches/gh-pages"] = {}
    return table


def test_every_ruleset_file_is_declared(declared: Path) -> None:
    assert list(Repo(declared, FakeGitHub(declared, {})).rulesets()) == ["ci-python", "main"]


def test_a_matching_repository_has_no_differences(declared: Path) -> None:
    assert Repo(declared, FakeGitHub(declared, matching_api(declared))).differences("o/r") == []


def test_every_kind_of_drift_is_reported(declared: Path) -> None:
    table = matching_api(declared)
    ids = table["GET", "repos/o/r/rulesets"]
    assert isinstance(ids, list)
    table["GET", "repos/o/r/rulesets"] = ids[1:]  # ci-python was deleted
    table["GET", "repos/o/r"] = {**SETTINGS["settings"], "allow_merge_commit": True}
    table["GET", "repos/o/r/environments/pypi/deployment-branch-policies"] = {"branch_policies": []}
    table["GET", "repos/o/r/pages"] = {"source": {"branch": "main", "path": "/"}}
    main_rules = table["GET", "repos/o/r/rulesets/1"]
    assert isinstance(main_rules, dict)
    table["GET", "repos/o/r/rulesets/1"] = {**main_rules, "enforcement": "evaluate"}
    found = Repo(declared, FakeGitHub(declared, table)).differences("o/r")
    assert "ruleset 'ci-python': missing" in found
    assert "setting allow_merge_commit: want False, live True" in found
    assert "environment pypi: deploys from [], want ['main']" in found
    assert any(line.startswith("pages: want") for line in found)
    assert any(line.startswith("ruleset 'main' enforcement") for line in found)


def test_missing_environment_and_pages(declared: Path) -> None:
    table = matching_api(declared)
    del table["GET", "repos/o/r/environments/pypi"]
    del table["GET", "repos/o/r/pages"]
    found = Repo(declared, FakeGitHub(declared, table)).differences("o/r")
    assert "environment pypi: missing" in found
    assert any(line.startswith("pages: not enabled") for line in found)


def test_environments_and_pages_are_optional(declared: Path, put: Writer) -> None:
    put(".github/repo-settings.json", json.dumps({"settings": SETTINGS["settings"]}))
    assert Repo(declared, FakeGitHub(declared, matching_api(declared))).differences("o/r") == []


def test_rule_order_does_not_count_as_drift() -> None:
    rules = [{"type": "deletion"}, {"type": "non_fast_forward"}]
    assert repo.normalise(rules) == repo.normalise(list(reversed(rules)))
    assert repo.normalise(None) == []


def test_fields_github_adds_are_not_drift_but_changed_or_extra_rules_are() -> None:
    want = [{"type": "pull_request", "parameters": {"required_approving_review_count": 0}}]
    defaults = {"required_reviewers": [], "require_extra_approval_for_unattributed_changes": True}
    live = [{"type": "pull_request", "parameters": {**want[0]["parameters"], **defaults}}]
    assert repo.declared_rules(want, live) == want
    changed = [{"type": "pull_request", "parameters": {"required_approving_review_count": 1}}]
    assert repo.declared_rules(want, changed) == changed
    extra = [*live, {"type": "creation"}]
    assert repo.declared_rules(want, extra) == [*want, {"type": "creation"}]


def test_two_files_declaring_one_ruleset_is_an_error(declared: Path, put: Writer) -> None:
    put(".github/rulesets/zz-copy.json", json.dumps(MAIN))
    with pytest.raises(RepoError, match=r"'main' is declared in both main\.json and zz-copy\.json"):
        Repo(declared, FakeGitHub(declared, {})).rulesets()


def test_a_ruleset_needs_a_name(declared: Path, put: Writer) -> None:
    put(".github/rulesets/anon.json", json.dumps({"target": "branch"}))
    with pytest.raises(RepoError, match=r"anon\.json: a ruleset needs a name"):
        Repo(declared, FakeGitHub(declared, {})).rulesets()


def test_apply_updates_in_place_and_creates_what_is_missing(declared: Path) -> None:
    table = matching_api(declared)
    ids = table["GET", "repos/o/r/rulesets"]
    assert isinstance(ids, list)
    table["GET", "repos/o/r/rulesets"] = ids[:1]
    table["GET", "repos/o/r/environments/pypi/deployment-branch-policies"] = {"branch_policies": []}
    github = FakeGitHub(declared, table)
    Repo(declared, github).apply("o/r")
    assert github.writes == [
        ("PUT", "repos/o/r/rulesets/0"),
        ("POST", "repos/o/r/rulesets"),
        ("PATCH", "repos/o/r"),
        ("PUT", "repos/o/r/environments/pypi"),
        ("POST", "repos/o/r/environments/pypi/deployment-branch-policies"),
        ("PUT", "repos/o/r/pages"),
    ]


def stale_ci_python(root: Path) -> Api:
    """GitHub after `make remove-stack STACK=python`: ci-python is live, its file is gone."""
    (root / ".github/rulesets/ci-python.json").unlink()
    table = matching_api(root)
    table["GET", "repos/o/r/rulesets"] = [
        {"name": "main", "id": 0, "source_type": "Repository"},
        {"name": "ci-python", "id": 7, "source_type": "Repository"},
        {"name": "org-wide", "id": 9, "source_type": "Organization"},
    ]
    return table


def test_an_undeclared_ruleset_is_a_difference(declared: Path) -> None:
    found = Repo(declared, FakeGitHub(declared, stale_ci_python(declared))).differences("o/r")
    assert found == [
        "ruleset 'ci-python': not declared in .github/rulesets/ (`make repo-apply` deletes it)"
    ]


def test_apply_deletes_an_undeclared_ruleset_but_not_the_organisations(declared: Path) -> None:
    github = FakeGitHub(declared, stale_ci_python(declared))
    Repo(declared, github).apply("o/r")
    assert ("DELETE", "repos/o/r/rulesets/7") in github.writes
    assert [write for write in github.writes if write[0] == "DELETE"] == [
        ("DELETE", "repos/o/r/rulesets/7")
    ]


class OrgGitHub(FakeGitHub):
    """The same fake, for a repo in an organisation: every path under that owner's name."""

    NAME = "code-is-magic/r"

    def __init__(self, root: Path, table: Api) -> None:
        moved = {
            (m, p.replace("repos/o/r", f"repos/{self.NAME}", 1)): v for (m, p), v in table.items()
        }
        super().__init__(root, moved)

    def name(self) -> str:
        return self.NAME


def with_org_rulesets(table: Api) -> Api:
    """GitHub for a repo in an organisation: its own rulesets plus the org's, one named like a
    declared one (the org root's default-branch ruleset)."""
    own = table["GET", "repos/o/r/rulesets"]
    assert isinstance(own, list)
    table["GET", "repos/o/r/rulesets"] = [
        *({**r, "source_type": "Repository"} for r in own),
        {"name": "org-default-branch", "id": 90, "source_type": "Organization"},
        {"name": "main", "id": 91, "source_type": "Organization"},
    ]
    return table


@pytest.mark.parametrize("action", ["check", "apply"])
def test_an_org_repo_is_checked_under_its_own_name_and_the_orgs_rulesets_are_left_alone(
    declared: Path, action: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """https://github.com/Richard-Lynch/IaaC/issues/934: the owner is the repo's own (gh), never
    a default; organisation-sourced rulesets are neither drift nor deleted."""
    github = OrgGitHub(declared, with_org_rulesets(matching_api(declared)))
    assert repo.main(declared, action, github) == 0
    assert capsys.readouterr().out == "code-is-magic/r: matches .github/\n"
    assert all(path.startswith("repos/code-is-magic/r") for _, path in github.writes)
    assert not [w for w in github.writes if w[0] == "DELETE"]
    assert not [w for w in github.writes if w[1].endswith(("/rulesets/90", "/rulesets/91"))]


def test_only_the_undeclared_ruleset_goes_beside_a_tag_ruleset(declared: Path, put: Writer) -> None:
    """Every repo also declares its version-tags ruleset (target tag): it stays."""
    tags = {"name": "version-tags", "target": "tag", "enforcement": "active", "rules": []}
    put(".github/rulesets/tags.json", json.dumps(tags))
    table = stale_ci_python(declared)
    table["GET", "repos/o/r/rulesets"] = [
        {"name": "main", "id": 0, "source_type": "Repository"},
        {"name": "version-tags", "id": 1, "source_type": "Repository"},
        {"name": "ci-python", "id": 7, "source_type": "Repository"},
    ]
    table["GET", "repos/o/r/rulesets/1"] = {**tags, "id": 1}
    github = FakeGitHub(declared, table)
    assert Repo(declared, github).differences("o/r") == [
        "ruleset 'ci-python': not declared in .github/rulesets/ (`make repo-apply` deletes it)"
    ]
    Repo(declared, github).apply("o/r")
    assert [write for write in github.writes if write[0] == "DELETE"] == [
        ("DELETE", "repos/o/r/rulesets/7")
    ]


def test_without_a_rulesets_directory_live_rulesets_are_left_alone(declared: Path) -> None:
    table = matching_api(declared)
    for path in (declared / ".github/rulesets").iterdir():
        path.unlink()
    (declared / ".github/rulesets").rmdir()
    github = FakeGitHub(declared, table)
    assert Repo(declared, github).differences("o/r") == []
    Repo(declared, github).apply("o/r")
    assert not any(method == "DELETE" for method, _ in github.writes)


def test_apply_waits_for_the_pages_branch(declared: Path) -> None:
    table = matching_api(declared)
    del table["GET", "repos/o/r/branches/gh-pages"]
    github = FakeGitHub(declared, table)
    Repo(declared, github).apply("o/r")
    assert not any(path.endswith("/pages") for _, path in github.writes)


def test_main_reports_and_exits(declared: Path, capsys: pytest.CaptureFixture[str]) -> None:
    github = FakeGitHub(declared, matching_api(declared))
    assert repo.main(declared, "check", github) == 0
    assert capsys.readouterr().out == "o/r: matches .github/\n"
    table = matching_api(declared)
    table["GET", "repos/o/r"] = {"allow_merge_commit": True}
    assert repo.main(declared, "apply", FakeGitHub(declared, table)) == 1
    assert "2 difference(s)" in capsys.readouterr().out


def gh_stub(
    monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: str, stderr: str = ""
) -> list[list[str]]:
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        if "--input" in argv:
            calls.append([Path(argv[argv.index("--input") + 1]).read_text()])
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    monkeypatch.setattr(repo.subprocess, "run", run)
    return calls


def test_gh_call_sends_the_body_and_decodes(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = gh_stub(monkeypatch, 0, '{"ok": true}')
    assert GitHub(repo).call("PATCH", "repos/o/r", {"a": 1}) == {"ok": True}
    assert calls[0][:5] == ["gh", "api", "--method", "PATCH", "repos/o/r"]
    assert json.loads(calls[1][0]) == {"a": 1}
    gh_stub(monkeypatch, 0, "")
    assert GitHub(repo).call("DELETE", "x") is None


def test_gh_failure_is_one_line(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gh_stub(monkeypatch, 1, "", "HTTP 403: Resource not accessible\n")
    with pytest.raises(RepoError, match=r"gh api GET x: HTTP 403: Resource not accessible$"):
        GitHub(repo).call("GET", "x")


def test_repo_name_from_gh(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gh_stub(monkeypatch, 0, "o/r\n")
    assert GitHub(repo).name() == "o/r"
    gh_stub(monkeypatch, 1, "", "not logged in")
    with pytest.raises(RepoError, match="gh repo view: not logged in"):
        GitHub(repo).name()


def test_the_cli_reports_gh_errors_in_one_line(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh_stub(monkeypatch, 1, "", "not logged in")
    assert main(["repo", "check", "--root", str(repo)]) == 1
    assert capsys.readouterr().err == "dk: gh repo view: not logged in\n"


@pytest.mark.parametrize("value", [[1], "x"])
def test_unexpected_shapes_are_errors(value: object) -> None:
    with pytest.raises(RepoError, match="expected a JSON"):
        repo.as_objects(value)


FRICTION = {"name": "friction", "color": "d93f0b", "description": "the template got in the way"}


def labelled(root: Path, put: Writer, live: object) -> tuple[Repo, FakeGitHub]:
    put(".github/repo-settings.json", json.dumps({**SETTINGS, "labels": [FRICTION]}))
    table = matching_api(root)
    table["GET", "repos/o/r/labels?per_page=100"] = live
    github = FakeGitHub(root, table)
    return Repo(root, github), github


def test_a_declared_label_that_matches_is_no_difference(declared: Path, put: Writer) -> None:
    live = [{**FRICTION, "name": "Friction", "id": 1}, {"name": "bug", "color": "ffffff"}]
    local, github = labelled(declared, put, live)
    assert local.differences("o/r") == []
    local.apply("o/r")
    assert not [write for write in github.writes if "labels" in write[1]]  # bug is not deleted


def test_a_missing_label_is_reported_and_created(declared: Path, put: Writer) -> None:
    local, github = labelled(declared, put, [{"name": "bug", "color": "ffffff"}])
    assert local.differences("o/r") == ["label 'friction': missing"]
    local.apply("o/r")
    assert ("POST", "repos/o/r/labels") in github.writes
    assert not [write for write in github.writes if write[0] == "DELETE"]


def test_a_differing_label_is_reported_and_updated(declared: Path, put: Writer) -> None:
    live = [{**FRICTION, "color": "ffffff"}, {"name": "x y", "color": "000000"}]
    local, github = labelled(declared, put, live)
    assert local.differences("o/r") == ["label 'friction' color: want 'd93f0b', live 'ffffff'"]
    local.apply("o/r")
    assert ("PATCH", "repos/o/r/labels/friction") in github.writes


def test_without_declared_labels_live_labels_are_not_read(declared: Path) -> None:
    table = matching_api(declared)  # no labels entry: reading it would 404
    assert Repo(declared, FakeGitHub(declared, table)).differences("o/r") == []
