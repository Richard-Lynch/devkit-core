"""`dk`: versioned behaviour for template-core repos. `dk --help` lists the commands.

Every command but `help` reads the repo's facts from `.copier-answers.yml` at `--root` (default:
the top of the git checkout holding the current directory).
"""

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from devkit_core import (
    __version__,
    changelog,
    classify,
    deps,
    docs,
    facts,
    friction,
    make_help,
    module,
    release,
    repo,
    schema,
    stack,
    template_why,
)
from devkit_core.facts import DkError, Layout
from devkit_core.python import api_check, smoke
from devkit_core.python import release as python_release

# The Python API griffe checks (`make api-check`): dk's contract is its CLI and schemas, so the
# only public object is the console script's entry point; the rest of the package is internal.
__all__ = ["main"]

type Handler = Callable[[argparse.Namespace], int]


def root_of(args: argparse.Namespace) -> Path:
    given: Path | None = args.root
    return given.resolve() if given is not None else facts.git_root(Path.cwd())


def layout_of(args: argparse.Namespace) -> Layout:
    return Layout(facts.load(root_of(args)), args.layout)


def checkout_layout_of(args: argparse.Namespace) -> Layout:
    """``layout_of`` for commands that need only the checkout: no answers file is fine."""
    return Layout(facts.load_or_bare(root_of(args)), args.layout)


HANDLERS: dict[str, Handler] = {
    "help": lambda a: make_help.main(a.makefiles),
    "repo": lambda a: repo.main(
        root_of(a),
        a.action,
        parts=[p for p, on in zip(repo.PARTS, (a.rulesets_only, a.contexts), strict=True) if on],
        as_json=a.json,
    ),
    "docs check": lambda a: docs.check(layout_of(a)),
    "docs index": lambda a: docs.write_index(layout_of(a)),
    "docs schema": lambda a: docs.show_schema(a.kind),
    "deps show": lambda a: deps.show(layout_of(a), a.module),
    "deps check": lambda a: deps.check(layout_of(a), a.module),
    "deps sync": lambda a: deps.sync(layout_of(a), a.module),
    "module new": lambda a: module.main(
        layout_of(a),
        a.name,
        a.description,
        module.Options(kind=a.kind, stack=a.stack, db=a.db, worker=a.worker),
    ),
    "module kinds": lambda a: module.show_kinds(layout_of(a)),
    "module remove": lambda a: module.remove(layout_of(a), a.name, keep_code=a.keep_code),
    "stack add": lambda a: stack.add(root_of(a), a.name),
    "stack remove": lambda a: stack.remove(root_of(a), a.name),
    "python smoke": lambda a: smoke.main(layout_of(a)),
    "python api-check": lambda a: api_check.main(layout_of(a), a.objects),
    "python release": lambda a: python_release.main(layout_of(a), a.action),
    "release classify": lambda a: classify.main(root_of(a), a.rules, a.base),
    "release tag": lambda a: release.tag(root_of(a), a.version, dry_run=a.dry_run),
    "release fragment": lambda a: changelog.fragment(checkout_layout_of(a), a.type, a.text, a.slug),
    "release prepare": lambda a: changelog.prepare(
        checkout_layout_of(a), a.notes, dry_run=a.dry_run
    ),
    "release pr": lambda a: changelog.pr(checkout_layout_of(a), a.lock, a.notes, dry_run=a.dry_run),
    "release check-fragments": lambda a: changelog.check(
        checkout_layout_of(a), a.base, no_changelog=a.no_changelog
    ),
    "template-why": lambda a: template_why.main(root_of(a), a.files),
    "friction": lambda a: friction.main(
        root_of(a), a.draft, dry_run=a.dry_run, no_search=a.no_search
    ),
}


type Sub = Callable[
    [Callable[..., argparse.ArgumentParser], str, str, str], argparse.ArgumentParser
]


def changelog_commands(add: Callable[..., argparse.ArgumentParser], sub: Sub) -> None:
    """`dk release fragment|prepare|pr|check-fragments` (changelog.py)."""
    fragment = sub(
        add,
        "fragment",
        f"write a changelog fragment <stack>/{changelog.FRAGMENTS}/<slug>.<type>.md",
        "release fragment",
    )
    fragment.add_argument("type", choices=[*changelog.GROUPS, changelog.NOTES])
    fragment.add_argument("text", metavar="TEXT", help="the bullet's text (or the notes)")
    fragment.add_argument("--slug", help="the file's name (default: the branch's last part)")
    built = {
        action: sub(add, action, text, f"release {action}")
        for action, text in (
            ("prepare", "collect the fragments into the next version's CHANGELOG section"),
            ("pr", "rebuild release/next from origin/main, prepare it, open or update its PR"),
        )
    }
    for found in built.values():
        found.add_argument(
            "--notes", type=Path, help="the notes file (default: <stack>/docs/release-notes.md)"
        )
        found.add_argument(
            "--dry-run", action="store_true", help="say what it would do; write nothing"
        )
    built["pr"].add_argument(
        "--lock", metavar="CMD", help="refresh the lockfile, e.g. 'uv lock --directory python'"
    )
    check = sub(
        add,
        "check-fragments",
        "fail on a version edit outside release/* or a shipped change without a fragment",
        "release check-fragments",
    )
    check.add_argument("--base", help="compare with this ref (default: the PR's base)")
    check.add_argument(
        "--no-changelog",
        action="store_true",
        help=f"no fragment needed (CI: the PR's {changelog.LABEL} label)",
    )


def repo_arguments(found: argparse.ArgumentParser) -> None:
    found.add_argument("action", choices=["check", "apply", "checks"])
    for flag, text in (
        ("--rulesets-only", "check: only the rulesets' enforcement, conditions and rules"),
        ("--contexts", "check: only that each required check reported on the default branch"),
        ("--json", "checks: as JSON, for tools"),
    ):
        found.add_argument(flag, action="store_true", help=text)


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--root", type=Path, help="the repo (default: the git checkout holding the cwd)"
    )
    common.add_argument(
        "--layout",
        choices=["stack", "flat"],
        default="stack",
        help="Python under python/ (stack, the default) or at the root (flat)",
    )
    top = argparse.ArgumentParser(prog="dk", description=__doc__.splitlines()[0])
    top.add_argument("--version", action="version", version=f"dk {__version__}")
    commands = top.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def sub(
        add: Callable[..., argparse.ArgumentParser], name: str, text: str, key: str
    ) -> argparse.ArgumentParser:
        found = add(name, parents=[common], help=text, description=text)
        found.set_defaults(handler=key)
        return found

    sub(
        commands.add_parser, "help", "list the make targets documented with `## `", "help"
    ).add_argument("makefiles", nargs="+", type=Path, metavar="MAKEFILE")
    repo_arguments(
        sub(
            commands.add_parser,
            "repo",
            "check or apply .github/ settings on GitHub; list the required checks",
            "repo",
        )
    )

    docs_group = commands.add_parser(
        "docs", help="REPO.md / PURPOSE.md / MODULE.md"
    ).add_subparsers(dest="docs", required=True, metavar="ACTION")
    sub(docs_group.add_parser, "check", "validate the docs and the index's freshness", "docs check")
    sub(docs_group.add_parser, "index", "rewrite REPO.md's generated index", "docs index")
    sub(docs_group.add_parser, "schema", "print a doc's JSON Schema", "docs schema").add_argument(
        "kind", choices=schema.KINDS
    )

    deps_group = commands.add_parser("deps", help="module dependencies").add_subparsers(
        dest="deps", required=True, metavar="ACTION"
    )
    for action, text in (
        ("show", "each module's declared and actual dependencies"),
        ("check", "fail on a stale depends_on or a forbidden import"),
        ("sync", "write depends_on from the imports (its only writer)"),
    ):
        sub(deps_group.add_parser, action, text, f"deps {action}").add_argument(
            "--module", help="only this module"
        )

    module_group = commands.add_parser("module", help="add or remove a module").add_subparsers(
        dest="module_action", required=True, metavar="ACTION"
    )
    new = sub(
        module_group.add_parser, "new", "add a module from <stack>/scaffold/<kind>", "module new"
    )
    new.add_argument("name", metavar="NAME")
    new.add_argument("--description", default="", help="one line for the module (copier's)")
    new.add_argument(
        "--kind", default=module.DEFAULT_KIND, help="the module kind (`dk module kinds`)"
    )
    new.add_argument("--stack", help="the stack whose kind to use (default: the one that has it)")
    new.add_argument("--db", action="store_true", help="with a database repository")
    new.add_argument("--worker", action="store_true", help="with background tasks")
    sub(module_group.add_parser, "kinds", "list the module kinds and what each is", "module kinds")
    remove = sub(
        module_group.add_parser,
        "remove",
        "remove a module's code, tests and registration (idempotent)",
        "module remove",
    )
    remove.add_argument("name", metavar="NAME")
    remove.add_argument(
        "--keep-code", action="store_true", help="only unregister it; keep its code and tests"
    )

    stack_group = commands.add_parser("stack", help="add or remove a stack").add_subparsers(
        dest="stack_action", required=True, metavar="ACTION"
    )
    for action, text in (
        ("add", "switch a stack on, with its seeds, through copier (clean tree only)"),
        ("remove", "switch a stack off and delete its directory (clean tree only)"),
    ):
        sub(stack_group.add_parser, action, text, f"stack {action}").add_argument(
            "name", nargs="?", default="", metavar="NAME", help="the stack, e.g. db"
        )

    python_group = commands.add_parser("python", help="the Python stack").add_subparsers(
        dest="python", required=True, metavar="ACTION"
    )
    sub(python_group.add_parser, "smoke", "build, run and probe the prod image", "python smoke")
    sub(
        python_group.add_parser,
        "api-check",
        "fail on a public-API break since the last tag",
        "python api-check",
    ).add_argument(
        "objects",
        nargs="*",
        metavar="MODULE",
        help="check only these modules (default: [tool.devkit] api in pyproject.toml, else all)",
    )
    sub(python_group.add_parser, "release", "release facts for CI", "python release").add_argument(
        "action", choices=["status", "notes"]
    )

    release_group = commands.add_parser("release", help="release decisions").add_subparsers(
        dest="release", required=True, metavar="ACTION"
    )
    classify_parser = sub(
        release_group.add_parser,
        "classify",
        "classify the diff since the last tag (exit 0/1/2)",
        "release classify",
    )
    classify_parser.add_argument("--rules", type=Path, help=f"default: {classify.RULES}")
    classify_parser.add_argument("--base", help="compare with this ref (default: the last v* tag)")
    tag_parser = sub(
        release_group.add_parser,
        "tag",
        "tag a green, clean main VERSION and push the tag (host)",
        "release tag",
    )
    tag_parser.add_argument("version", metavar="VERSION", help="vX.Y.Z, newer than the last tag")
    tag_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="run every check, say what it would do; write nothing",
    )
    changelog_commands(release_group.add_parser, sub)

    sub(
        commands.add_parser,
        "template-why",
        "who owns each file (owned/seeded/example/project), its layer, and its local edits",
        "template-why",
    ).add_argument("files", nargs="+", metavar="FILE")
    report = sub(
        commands.add_parser,
        "friction",
        "file a friction draft in the template-core this repo came from, with the facts (host)",
        "friction",
    )
    report.add_argument("draft", type=Path, metavar="DRAFT.md")
    report.add_argument(
        "--dry-run", action="store_true", help="print the action and the body; write nothing"
    )
    report.add_argument(
        "--no-search",
        action="store_true",
        help="skip the duplicate search (offline dry runs; a real run then always creates)",
    )
    return top


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return HANDLERS[args.handler](args)
    except DkError as error:
        print(f"dk: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
