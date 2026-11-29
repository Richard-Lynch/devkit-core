"""Check or apply this repository's GitHub settings as code (managed by template-python-app).

    python3 tools/repo.py check   read-only: exit 1 listing every difference from the files
    python3 tools/repo.py apply   create/update everything the files declare, then check

Declared in `.github/rulesets/*.json` (branch and tag rulesets, matched by name) and
`.github/repo-settings.json` (merge settings, deployment environments with their branch policy,
GitHub Pages). Only what the files set is compared; other live settings are left alone. Runs on
the host (`make repo-check`, `make repo-apply`): it needs `gh` logged in as a repository admin,
which CI's token is not. Stdlib only.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TypedDict

ROOT = Path(__file__).resolve().parents[1]
GITHUB = ROOT / ".github"
RULESET_FIELDS = ("target", "enforcement", "conditions", "bypass_actors", "rules")

type Object = dict[str, object]


class Environment(TypedDict):
    branches: list[str]


class Pages(TypedDict):
    branch: str
    path: str


class Declared(TypedDict):
    settings: Object
    environments: dict[str, Environment]
    pages: Pages | None


class RepoError(Exception):
    """A gh call failed, or GitHub answered with an unexpected shape."""


def gh(method: str, path: str, body: object = None) -> object:
    """Call the GitHub API through `gh api`; the decoded JSON (None when the body is empty)."""
    argv = ["gh", "api", "--method", method, path]
    with tempfile.NamedTemporaryFile("w", suffix=".json") as payload:
        if body is not None:
            json.dump(body, payload)
            payload.flush()
            argv += ["--input", payload.name]
        result = subprocess.run(argv, capture_output=True, text=True, check=False, cwd=ROOT)
    if result.returncode != 0:
        msg = f"gh api {method} {path}: {result.stderr.strip() or result.stdout.strip()}"
        raise RepoError(msg)
    return json.loads(result.stdout) if result.stdout.strip() else None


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


def exists(path: str) -> bool:
    try:
        gh("GET", path)
    except RepoError:
        return False
    return True


def repo() -> str:
    view = subprocess.run(
        ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    return view.stdout.strip()


def rulesets() -> dict[str, Object]:
    files = sorted((GITHUB / "rulesets").glob("*.json"))
    loaded = [as_object(json.loads(f.read_text())) for f in files]
    return {str(ruleset["name"]): ruleset for ruleset in loaded}


def declared() -> Declared:
    loaded: Declared = json.loads((GITHUB / "repo-settings.json").read_text())
    return loaded


def live_rulesets(name: str) -> dict[str, str]:
    """Ruleset name -> id, as GitHub has them."""
    return {str(r["name"]): str(r["id"]) for r in as_objects(gh("GET", f"repos/{name}/rulesets"))}


def branch_policies(name: str, env: str) -> list[str]:
    found = as_object(gh("GET", f"repos/{name}/environments/{env}/deployment-branch-policies"))
    return sorted(str(p["name"]) for p in as_objects(found.get("branch_policies", [])))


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


def ruleset_differences(name: str) -> list[str]:
    found: list[str] = []
    live = live_rulesets(name)
    for title, want in rulesets().items():
        if title not in live:
            found.append(f"ruleset {title!r}: missing")
            continue
        have = as_object(gh("GET", f"repos/{name}/rulesets/{live[title]}"))
        for field in RULESET_FIELDS:
            mine, theirs = want.get(field), have.get(field)
            if field == "rules":
                mine, theirs = normalise(mine), normalise(declared_rules(mine, theirs))
            if mine != theirs:
                found.append(f"ruleset {title!r} {field}: want {mine!r}, live {theirs!r}")
    return found


def settings_differences(name: str, want: Object) -> list[str]:
    live = as_object(gh("GET", f"repos/{name}"))
    return [
        f"setting {key}: want {value!r}, live {live.get(key)!r}"
        for key, value in want.items()
        if live.get(key) != value
    ]


def environment_differences(name: str, want: dict[str, Environment]) -> list[str]:
    found: list[str] = []
    for env, spec in want.items():
        if not exists(f"repos/{name}/environments/{env}"):
            found.append(f"environment {env}: missing")
            continue
        if (branches := branch_policies(name, env)) != sorted(spec["branches"]):
            found.append(f"environment {env}: deploys from {branches}, want {spec['branches']}")
    return found


def pages_differences(name: str, want: Pages | None) -> list[str]:
    if want is None:
        return []
    if not exists(f"repos/{name}/pages"):
        return ["pages: not enabled (`make repo-apply` after the first docs deploy makes gh-pages)"]
    source = as_object(gh("GET", f"repos/{name}/pages")).get("source")
    return [] if source == want else [f"pages: want {want}, live {source}"]


def differences(name: str) -> list[str]:
    """Every way the live repository differs from the files."""
    want = declared()
    return [
        *ruleset_differences(name),
        *settings_differences(name, want["settings"]),
        *environment_differences(name, want["environments"]),
        *pages_differences(name, want["pages"]),
    ]


def apply_environments(name: str, want: dict[str, Environment]) -> None:
    policy = {"protected_branches": False, "custom_branch_policies": True}
    for env, spec in want.items():
        gh("PUT", f"repos/{name}/environments/{env}", {"deployment_branch_policy": policy})
        for branch in sorted(set(spec["branches"]) - set(branch_policies(name, env))):
            path = f"repos/{name}/environments/{env}/deployment-branch-policies"
            gh("POST", path, {"name": branch, "type": "branch"})


def apply_pages(name: str, want: Pages | None) -> None:
    """Serve Pages from the docs branch once it exists (the first docs deploy creates it)."""
    if want is None or not exists(f"repos/{name}/branches/{want['branch']}"):
        return
    method = "PUT" if exists(f"repos/{name}/pages") else "POST"
    gh(method, f"repos/{name}/pages", {"source": want})


def apply(name: str) -> None:
    live = live_rulesets(name)
    for title, want in rulesets().items():
        if title in live:
            gh("PUT", f"repos/{name}/rulesets/{live[title]}", want)
        else:
            gh("POST", f"repos/{name}/rulesets", want)
    want = declared()
    gh("PATCH", f"repos/{name}", want["settings"])
    apply_environments(name, want["environments"])
    apply_pages(name, want["pages"])


def main(argv: list[str]) -> int:
    if argv not in (["check"], ["apply"]):
        print(__doc__, file=sys.stderr)
        return 2
    name = repo()
    if argv == ["apply"]:
        apply(name)
    found = differences(name)
    for line in found:
        print(line)
    print(f"{name}: {'matches .github/' if not found else f'{len(found)} difference(s)'}")
    return 1 if found else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except RepoError as error:
        sys.exit(f"repo.py: {error}")
