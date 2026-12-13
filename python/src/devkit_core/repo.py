"""`dk repo check|apply|checks`: the repository's GitHub settings as code.

    dk repo check   read-only: exit 1 listing every difference from the files
    dk repo apply   create/update what the files declare, delete undeclared rulesets, then check
    dk repo checks  offline: every required status check, its ruleset, workflow and make target

Declared in `.github/rulesets/*.json` (one ruleset per file, matched to GitHub's by name; GitHub
layers every ruleset that targets a ref, so a stack adds its own file) and
`.github/repo-settings.json` (merge settings, deployment environments with their branch policy,
GitHub Pages, issue labels). Only what the files set is compared; other live settings are left
alone (a label nobody declares is never deleted), except
rulesets: once `.github/rulesets/` exists it declares every ruleset of the repository, so a live
one no file declares (a removed stack's `ci-<stack>`, whose required check would never run again)
is a difference, and apply deletes it. Rulesets inherited from the organisation are not the
repo's. Runs on the host (`make repo-check`, `make repo-apply`): it needs `gh` logged in as a
repository admin, which CI's token is not.

Two parts of `check` need no admin, so CI's read-only `GITHUB_TOKEN` runs them (the weekly drift
job); given either flag, `check` runs only the parts named:

    --rulesets-only  the rulesets' enforcement, conditions and rules (bypass_actors is admin-only)
    --contexts       every required check declared here reported on the default branch's newest
                     commit (a job renamed in its workflow but not in the ruleset never reports,
                     and PRs wait on it forever)
"""

import json
import re
import subprocess
import tempfile
import urllib.parse
from collections.abc import Collection
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import NotRequired, TypedDict

from devkit_core.facts import DkError

RULESET_FIELDS = ("target", "enforcement", "conditions", "bypass_actors", "rules")
# What GitHub shows a token without admin rights: the read-only comparison (CI's GITHUB_TOKEN).
READ_ONLY_FIELDS = ("enforcement", "conditions", "rules")
PARTS = ("rulesets", "contexts")
APPLY = "run `make repo-apply` on the host"
PAGE = 100
# A context names its make target (`python / make python-check (devcontainer)`); a target whose
# argument the context carries positionally takes it as this variable (`make test-on PYTHON=3.13`).
MAKE = re.compile(r"\bmake ([\w.-]+)((?: [\w.=-]+)*)")
ARGUMENT = {"test-on": "PYTHON"}
# A workflow's job ids and names, read line by line (dk is stdlib-only: no YAML parser).
JOB_ID = re.compile(r"""["']?([\w-]+)["']?:\s*(?:#.*)?""")
JOB_NAME = re.compile(r"""name:\s*["']?(.+?)["']?\s*(?:#.*)?""")

type Object = dict[str, object]


class Environment(TypedDict):
    branches: list[str]


class Pages(TypedDict):
    branch: str
    path: str


class Label(TypedDict):
    name: str
    color: NotRequired[str]
    description: NotRequired[str]


class Declared(TypedDict):
    settings: Object
    environments: NotRequired[dict[str, Environment]]
    pages: NotRequired[Pages | None]
    labels: NotRequired[list[Label]]


LABEL_FIELDS = ("color", "description")


class RepoError(DkError):
    """A gh call failed, or GitHub answered with an unexpected shape."""


class GitHub:
    """`gh api` against one repository checkout."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def call(self, method: str, path: str, body: object = None) -> object:
        """Call the GitHub API through `gh api`; the decoded JSON (None when the body is empty).

        Raises:
            RepoError: gh failed.
        """
        argv = ["gh", "api", "--method", method, path]
        with tempfile.NamedTemporaryFile("w", suffix=".json") as payload:
            if body is not None:
                json.dump(body, payload)
                payload.flush()
                argv += ["--input", payload.name]
            result = subprocess.run(
                argv, capture_output=True, text=True, check=False, cwd=self.root
            )
        if result.returncode != 0:
            msg = f"gh api {method} {path}: {result.stderr.strip() or result.stdout.strip()}"
            raise RepoError(msg)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def name(self) -> str:
        """``owner/repo`` of the checkout, as gh sees it.

        Raises:
            RepoError: gh failed (not logged in, no GitHub remote).
        """
        view = subprocess.run(
            ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
            capture_output=True,
            text=True,
            check=False,
            cwd=self.root,
        )
        if view.returncode != 0:
            msg = f"gh repo view: {view.stderr.strip()}"
            raise RepoError(msg)
        return view.stdout.strip()


def as_object(value: object) -> Object:
    if not isinstance(value, dict):
        msg = f"expected a JSON object, got {value!r}"
        raise RepoError(msg)
    return {str(key): item for key, item in value.items()}


def as_objects(value: object) -> list[Object]:
    if not isinstance(value, list):
        msg = f"expected a JSON array, got {value!r}"
        raise RepoError(msg)
    return [as_object(item) for item in value]


def normalise(rules: object) -> list[object]:
    """Rules compared order-free."""
    return sorted(rules if isinstance(rules, list) else [], key=json.dumps)


def declared_part(want: object, have: object) -> object:
    """`have` cut to the keys `want` declares: fields GitHub adds with defaults are not drift."""
    if isinstance(want, dict) and isinstance(have, dict):
        return {key: declared_part(value, have.get(key)) for key, value in want.items()}
    return have


def declared_rules(want: object, have: object) -> list[object]:
    """Live rules matched to the declared ones by type; a live rule nobody declared stays whole."""
    by_type = {rule.get("type"): rule for rule in as_objects(have)}
    declared = {rule.get("type") for rule in as_objects(want)}
    return [
        *(declared_part(rule, by_type.get(rule.get("type"))) for rule in as_objects(want)),
        *(rule for kind, rule in by_type.items() if kind not in declared),
    ]


def declared_rulesets(root: Path) -> dict[str, Object]:
    """Every declared ruleset by name, from all of `.github/rulesets/*.json`.

    Raises:
        RepoError: two files declare the same name (one would silently win).
    """
    found: dict[str, Object] = {}
    origin: dict[str, str] = {}
    for path in sorted((root / ".github" / "rulesets").glob("*.json")):
        ruleset = as_object(json.loads(path.read_text()))
        title = str(ruleset.get("name", ""))
        if not title:
            msg = f"{path.name}: a ruleset needs a name"
            raise RepoError(msg)
        if title in found:
            msg = f"ruleset {title!r} is declared in both {origin[title]} and {path.name}"
            raise RepoError(msg)
        found[title], origin[title] = ruleset, path.name
    return found


@dataclass(frozen=True)
class Check:
    """A required status check: who requires it, which workflow produces it, how to run it here."""

    context: str
    ruleset: str
    workflow: str  # `.github/workflows/<file>`; "" when no workflow has the context's job
    local: str  # the make target the context names; "" when it names none
    integration_id: int | None  # the app that must report it (GitHub Actions: 15368)


def job_keys(text: str) -> set[str]:
    """A workflow's job ids and job names: what a check run's name starts with."""
    keys: set[str] = set()
    in_jobs, indent = False, 0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        depth = len(line) - len(line.lstrip(" "))
        if depth == 0:
            in_jobs, indent = stripped.split("#")[0].strip() == "jobs:", 0
            continue
        if not in_jobs:
            continue
        indent = indent or depth
        if depth == indent and (job := JOB_ID.fullmatch(stripped)):
            keys.add(job[1])
        elif depth == 2 * indent and (name := JOB_NAME.fullmatch(stripped)):
            keys.add(name[1])
    return keys


def workflow_of(root: Path, context: str) -> str:
    """The workflow whose job produces ``context``.

    A reusable workflow's check runs are named `<caller job> / <called job>`, so the caller's job
    id (or name) before the first ` / ` finds the file; a plain job's run is its name.
    """
    caller = context.split(" / ", 1)[0]
    workflows = root / ".github" / "workflows"
    for path in sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")]):
        if caller in job_keys(path.read_text()):
            return path.relative_to(root).as_posix()
    return ""


def local_target(context: str) -> str:
    """The make target a context names (`make check-core`), with its argument; "" if none."""
    named = MAKE.search(context)
    if named is None:
        return ""
    target, rest = named[1], named[2].split()
    if rest and target in ARGUMENT and len(rest) == 1 and "=" not in rest[0]:
        rest = [f"{ARGUMENT[target]}={rest[0]}"]
    return " ".join(["make", target, *rest])


def required_checks(root: Path) -> list[Check]:
    """Every status check an active branch ruleset requires, in file order (offline, pure)."""
    found: list[Check] = []
    for title, ruleset in declared_rulesets(root).items():
        if ruleset.get("enforcement") != "active" or ruleset.get("target", "branch") != "branch":
            continue
        for rule in as_objects(ruleset.get("rules", [])):
            if rule.get("type") != "required_status_checks":
                continue
            parameters = as_object(rule.get("parameters", {}))
            for status in as_objects(parameters.get("required_status_checks", [])):
                context = str(status["context"])
                app = status.get("integration_id")
                found.append(
                    Check(
                        context=context,
                        ruleset=title,
                        workflow=workflow_of(root, context),
                        local=local_target(context),
                        integration_id=app if isinstance(app, int) else None,
                    )
                )
    return found


def show_checks(root: Path, *, as_json: bool = False) -> int:
    """Print the required checks: a table, or JSON for tools (the repo-gate skill)."""
    checks = required_checks(root)
    if as_json:
        print(json.dumps([asdict(check) for check in checks], indent=2))
        return 0
    if not checks:
        print("no ruleset in .github/rulesets/ requires a status check")
        return 0
    rows = [
        ("CHECK", "RULESET", "WORKFLOW", "LOCAL"),
        *((c.context, c.ruleset, c.workflow or "-", c.local or "-") for c in checks),
    ]
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    for row in rows:
        print(
            "  ".join(
                [*(cell.ljust(width) for cell, width in zip(row[:3], widths, strict=True)), row[3]]
            )
        )
    return 0


class Repo:
    """The declared settings of the checkout at ``root``, compared with or applied to GitHub."""

    def __init__(self, root: Path, github: GitHub | None = None) -> None:
        self.root = root
        self.github = github or GitHub(root)
        self.gh = self.github.call

    def rulesets(self) -> dict[str, Object]:
        return declared_rulesets(self.root)

    def declared(self) -> Declared:
        loaded: Declared = json.loads((self.root / ".github" / "repo-settings.json").read_text())
        return loaded

    def exists(self, path: str) -> bool:
        try:
            self.gh("GET", path)
        except RepoError:
            return False
        return True

    def live_rulesets(self, name: str) -> dict[str, str]:
        """The repository's own rulesets, name -> id, as GitHub has them (no organisation ones)."""
        listed = as_objects(self.gh("GET", f"repos/{name}/rulesets"))
        return {
            str(r["name"]): str(r["id"])
            for r in listed
            if r.get("source_type", "Repository") == "Repository"
        }

    def undeclared(self, live: dict[str, str]) -> list[str]:
        """Live rulesets no file declares; none while the repo has no `.github/rulesets/`."""
        if not (self.root / ".github" / "rulesets").is_dir():
            return []
        return sorted(live.keys() - self.rulesets().keys())

    def branch_policies(self, name: str, env: str) -> list[str]:
        path = f"repos/{name}/environments/{env}/deployment-branch-policies"
        found = as_object(self.gh("GET", path))
        return sorted(str(p["name"]) for p in as_objects(found.get("branch_policies", [])))

    def ruleset_differences(self, name: str, fields: Collection[str] = RULESET_FIELDS) -> list[str]:
        found: list[str] = []
        live = self.live_rulesets(name)
        found.extend(
            f"ruleset {title!r}: not declared in .github/rulesets/ (`make repo-apply` deletes it)"
            for title in self.undeclared(live)
        )
        for title, want in self.rulesets().items():
            if title not in live:
                found.append(f"ruleset {title!r}: missing")
                continue
            have = as_object(self.gh("GET", f"repos/{name}/rulesets/{live[title]}"))
            for field in fields:
                mine, theirs = want.get(field), have.get(field)
                if field == "rules":
                    mine, theirs = normalise(mine), normalise(declared_rules(mine, theirs))
                if mine != theirs:
                    found.append(f"ruleset {title!r} {field}: want {mine!r}, live {theirs!r}")
        return found

    def settings_differences(self, name: str, want: Object) -> list[str]:
        live = as_object(self.gh("GET", f"repos/{name}"))
        return [
            f"setting {key}: want {value!r}, live {live.get(key)!r}"
            for key, value in want.items()
            if live.get(key) != value
        ]

    def environment_differences(self, name: str, want: dict[str, Environment]) -> list[str]:
        found: list[str] = []
        for env, spec in want.items():
            if not self.exists(f"repos/{name}/environments/{env}"):
                found.append(f"environment {env}: missing")
                continue
            if (branches := self.branch_policies(name, env)) != sorted(spec["branches"]):
                found.append(f"environment {env}: deploys from {branches}, want {spec['branches']}")
        return found

    def pages_differences(self, name: str, want: Pages | None) -> list[str]:
        if want is None:
            return []
        if not self.exists(f"repos/{name}/pages"):
            return [
                "pages: not enabled (`make repo-apply` after the first docs deploy makes gh-pages)"
            ]
        source = as_object(self.gh("GET", f"repos/{name}/pages")).get("source")
        return [] if source == want else [f"pages: want {want}, live {source}"]

    def live_labels(self, name: str) -> dict[str, Object]:
        """The repository's labels by lowercased name (GitHub's names ignore case)."""
        listed = as_objects(self.gh("GET", f"repos/{name}/labels?per_page=100"))
        return {str(label.get("name", "")).lower(): label for label in listed}

    def label_differences(self, name: str, want: list[Label]) -> list[str]:
        if not want:
            return []
        live = self.live_labels(name)
        found: list[str] = []
        for label in want:
            have = live.get(label["name"].lower())
            if have is None:
                found.append(f"label {label['name']!r}: missing")
                continue
            for field in LABEL_FIELDS:
                mine = label.get(field)
                if mine is not None and have.get(field) != mine:
                    found.append(
                        f"label {label['name']!r} {field}: want {mine!r}, live {have.get(field)!r}"
                    )
        return found

    def differences(self, name: str) -> list[str]:
        """Every way the live repository differs from the files."""
        want = self.declared()
        return [
            *self.ruleset_differences(name),
            *self.settings_differences(name, want["settings"]),
            *self.environment_differences(name, want.get("environments", {})),
            *self.pages_differences(name, want.get("pages")),
            *self.label_differences(name, want.get("labels", [])),
        ]

    def check_runs(self, name: str, sha: str) -> list[Object]:
        """Every check run on commit ``sha``, page by page."""
        runs: list[Object] = []
        page = 1
        while True:
            path = f"repos/{name}/commits/{sha}/check-runs?per_page={PAGE}&page={page}"
            batch = as_objects(as_object(self.gh("GET", path)).get("check_runs", []))
            runs += batch
            if len(batch) < PAGE:
                return runs
            page += 1

    def context_differences(self, name: str) -> list[str]:
        """Each required check that never reported on the default branch's newest commit.

        Required workflows run on every push to it, so a context missing there is one no job
        produces any more: a job or matrix renamed without its ruleset. A check run counts only
        from the app the ruleset names (its `integration_id`), as GitHub counts it.
        """
        checks = required_checks(self.root)
        if not checks:
            return []
        branch = str(as_object(self.gh("GET", f"repos/{name}")).get("default_branch", "main"))
        sha = str(as_object(self.gh("GET", f"repos/{name}/commits/{branch}")).get("sha", ""))
        reported: set[tuple[str, object]] = set()
        for run in self.check_runs(name, sha):
            app = run.get("app")
            reported.add((str(run.get("name")), as_object(app).get("id") if app else None))
        names = {run_name for run_name, _ in reported}
        found: list[str] = []
        for check in checks:
            if check.integration_id is None:
                seen = check.context in names
            else:
                seen = (check.context, check.integration_id) in reported
            if not seen:
                source = (
                    f"{check.workflow} no longer produces it"
                    if check.workflow
                    else "no workflow in .github/workflows/ produces it"
                )
                found.append(
                    f"required check {check.context!r} (ruleset {check.ruleset!r}): never "
                    f"reported on {branch} {sha[:7]}; {source}: rename the job back, or change "
                    "the ruleset's context and run `make repo-apply`"
                )
        return found

    def apply_environments(self, name: str, want: dict[str, Environment]) -> None:
        policy = {"protected_branches": False, "custom_branch_policies": True}
        for env, spec in want.items():
            self.gh("PUT", f"repos/{name}/environments/{env}", {"deployment_branch_policy": policy})
            for branch in sorted(set(spec["branches"]) - set(self.branch_policies(name, env))):
                path = f"repos/{name}/environments/{env}/deployment-branch-policies"
                self.gh("POST", path, {"name": branch, "type": "branch"})

    def apply_pages(self, name: str, want: Pages | None) -> None:
        """Serve Pages from the docs branch once it exists (the first docs deploy creates it)."""
        if want is None or not self.exists(f"repos/{name}/branches/{want['branch']}"):
            return
        method = "PUT" if self.exists(f"repos/{name}/pages") else "POST"
        self.gh(method, f"repos/{name}/pages", {"source": want})

    def apply_labels(self, name: str, want: list[Label]) -> None:
        """Create a missing label, update a differing one; never delete an undeclared one."""
        if not want:
            return
        live = self.live_labels(name)
        for label in want:
            have = live.get(label["name"].lower())
            if have is None:
                self.gh("POST", f"repos/{name}/labels", label)
                continue
            wanted = {f: label.get(f) for f in LABEL_FIELDS if label.get(f) is not None}
            if any(have.get(field) != value for field, value in wanted.items()):
                path = f"repos/{name}/labels/{urllib.parse.quote(str(have['name']), safe='')}"
                self.gh("PATCH", path, wanted)

    def apply(self, name: str) -> None:
        live = self.live_rulesets(name)
        for title, want in self.rulesets().items():
            if title in live:
                self.gh("PUT", f"repos/{name}/rulesets/{live[title]}", want)
            else:
                self.gh("POST", f"repos/{name}/rulesets", want)
        for title in self.undeclared(live):
            self.gh("DELETE", f"repos/{name}/rulesets/{live[title]}")
        want = self.declared()
        self.gh("PATCH", f"repos/{name}", want["settings"])
        self.apply_environments(name, want.get("environments", {}))
        self.apply_pages(name, want.get("pages"))
        self.apply_labels(name, want.get("labels", []))


def read_only_differences(
    repo: Repo, name: str, parts: Collection[str]
) -> tuple[list[str], list[str]]:
    """(the ruleset differences, every difference) of the read-only ``parts``.

    Raises:
        RepoError: GitHub refused a read; on a 403 or 404, says what the token may lack.
    """
    try:
        drift = repo.ruleset_differences(name, READ_ONLY_FIELDS) if "rulesets" in parts else []
        return drift, [*drift, *(repo.context_differences(name) if "contexts" in parts else [])]
    except RepoError as error:
        if not re.search(r"HTTP 40[34]", str(error)):
            raise
        msg = (
            f"{error}: this token cannot read it (a private repo's GITHUB_TOKEN may not; it may "
            "need a GitHub App token, template-core#115)"
        )
        raise RepoError(msg) from error


def main(
    root: Path,
    action: str,
    github: GitHub | None = None,
    *,
    parts: Collection[str] = (),
    as_json: bool = False,
) -> int:
    """Run ``action``; ``parts`` (of PARTS) limits `check` to its read-only parts.

    Raises:
        DkError: ``parts`` given to an action other than check, or ``as_json`` to one but checks.
    """
    if parts and action != "check":
        msg = "--rulesets-only and --contexts go with `dk repo check` only"
        raise DkError(msg)
    if as_json and action != "checks":
        msg = "--json goes with `dk repo checks` only"
        raise DkError(msg)
    if action == "checks":
        return show_checks(root, as_json=as_json)
    repo = Repo(root, github)
    name = repo.github.name()
    if action == "apply":
        repo.apply(name)
    if parts:
        drift, found = read_only_differences(repo, name, parts)
    else:
        found = drift = repo.differences(name)
    for line in found:
        print(line)
    summary = "matches .github/" if not found else f"{len(found)} difference(s)"
    print(f"{name}: {summary}{f'; {APPLY}' if drift else ''}")
    return 1 if found else 0
