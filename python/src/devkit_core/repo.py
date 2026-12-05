"""`dk repo check|apply`: the repository's GitHub settings as code.

    dk repo check   read-only: exit 1 listing every difference from the files
    dk repo apply   create/update what the files declare, delete undeclared rulesets, then check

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
"""

import json
import subprocess
import tempfile
import urllib.parse
from pathlib import Path
from typing import NotRequired, TypedDict

from devkit_core.facts import DkError

RULESET_FIELDS = ("target", "enforcement", "conditions", "bypass_actors", "rules")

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


class Repo:
    """The declared settings of the checkout at ``root``, compared with or applied to GitHub."""

    def __init__(self, root: Path, github: GitHub | None = None) -> None:
        self.root = root
        self.github = github or GitHub(root)
        self.gh = self.github.call

    def rulesets(self) -> dict[str, Object]:
        """Every declared ruleset by name, from all of `.github/rulesets/*.json`.

        Raises:
            RepoError: two files declare the same name (one would silently win).
        """
        found: dict[str, Object] = {}
        origin: dict[str, str] = {}
        for path in sorted((self.root / ".github" / "rulesets").glob("*.json")):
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

    def ruleset_differences(self, name: str) -> list[str]:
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
            for field in RULESET_FIELDS:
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


def main(root: Path, action: str, github: GitHub | None = None) -> int:
    repo = Repo(root, github)
    name = repo.github.name()
    if action == "apply":
        repo.apply(name)
    found = repo.differences(name)
    for line in found:
        print(line)
    print(f"{name}: {'matches .github/' if not found else f'{len(found)} difference(s)'}")
    return 1 if found else 0
