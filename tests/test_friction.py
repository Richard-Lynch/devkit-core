"""`dk friction`: a draft becomes a template-core issue with the facts; gh stubbed at its edge.

template-why's render is stubbed out as skipped, so the blocks come from the header markers;
tests/test_template_why.py covers the render.
"""

import json
import subprocess
from pathlib import Path

import pytest

from devkit_core import __version__, friction, template_why
from devkit_core.cli import main
from devkit_core.facts import DkError
from tests.conftest import Writer, git

DRAFT = """\
# make update conflicts on the Makefile

## What happened
`make update` stopped with a conflict.

## Expected
A clean update.

## Workaround
Took theirs.

## Paths
- `Makefile`
notes.txt
"""


type Calls = list[tuple[str, ...]]


def stub_gh(monkeypatch: pytest.MonkeyPatch, found: object) -> Calls:
    """`gh issue list` answers ``found``; create and comment answer a URL; returns the calls."""
    calls: Calls = []

    def gh(_root: Path, *args: str) -> str:
        calls.append(args)
        if "--body-file" in args:
            calls.append((Path(args[args.index("--body-file") + 1]).read_text(),))
        if args[:2] == ("issue", "list"):
            return json.dumps(found)
        return f"https://github.com/{friction.TEMPLATE_CORE}/issues/9\n"

    monkeypatch.setattr(friction, "gh", gh)
    return calls


@pytest.fixture
def draft(repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch) -> Path:
    skipped = template_why.Render(None, "stubbed")
    monkeypatch.setattr(template_why, "render", lambda _known, _dest: skipped)
    git(repo, "remote", "add", "origin", "https://github.com/me/demo-proj.git")
    put("Makefile", "# managed by template-core: the entrypoint\n")
    put("notes.txt", "mine\n")
    return put("friction.md", DRAFT)


def dk(repo: Path, draft: Path, *argv: str) -> int:
    return main(["friction", str(draft), "--root", str(repo), *argv])


def test_dry_run_prints_the_body_with_the_facts_and_writes_nothing(
    repo: Path, draft: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_gh(monkeypatch, [])
    assert dk(repo, draft, "--dry-run") == 0
    out = capsys.readouterr().out
    assert out.startswith(
        "dry run: would create 'make update conflicts on the Makefile' in "
        "Richard-Lynch/template-core with the label friction; nothing written\n\n"
        "## What happened\n\n`make update` stopped with a conflict.\n\n## Expected\n\nA clean"
    )
    assert "## Paths\n\n- `Makefile`\n- `notes.txt`\n" in out
    assert "- repo: me/demo-proj\n" in out
    assert "- template: v2.0.0\n- stacks: python\n- kind: app\n" in out
    assert f"- dk: {__version__}\n" in out
    assert "Makefile\n  owner: owned (its header says managed by template-core)\n" in out
    assert "notes.txt\n  owner: project" in out
    assert [call[:2] for call in calls] == [("issue", "list")]
    assert calls[0][-2:] == ("--json", "number,title,url")
    assert "make update conflicts on the Makefile in:title" in calls[0]


def test_dry_run_names_the_duplicate_it_would_comment_on(
    repo: Path, draft: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub_gh(monkeypatch, [{"number": 7, "title": "x", "url": "https://u/7"}])
    assert dk(repo, draft, "--dry-run") == 0
    assert capsys.readouterr().out.startswith("dry run: would comment on #7 (https://u/7);")


def test_no_search_asks_gh_nothing(
    repo: Path, draft: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_gh(monkeypatch, [])
    assert dk(repo, draft, "--dry-run", "--no-search") == 0
    assert "would create" in capsys.readouterr().out
    assert calls == []


def test_creates_the_issue_with_the_label(
    repo: Path, draft: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_gh(monkeypatch, [])
    assert dk(repo, draft) == 0
    assert capsys.readouterr().out == f"https://github.com/{friction.TEMPLATE_CORE}/issues/9\n"
    create = calls[1]
    assert create[:4] == ("issue", "create", "-R", friction.TEMPLATE_CORE)
    assert create[4:6] == ("--title", "make update conflicts on the Makefile")
    assert create[6:8] == ("--label", "friction")
    assert "## Facts (dk friction)" in calls[2][0]


def test_comments_on_a_matching_open_issue(
    repo: Path, draft: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = stub_gh(monkeypatch, [{"number": 7, "title": "x", "url": "https://u/7"}])
    assert dk(repo, draft) == 0
    assert calls[1][:5] == ("issue", "comment", "7", "-R", friction.TEMPLATE_CORE)
    assert capsys.readouterr().out.endswith("/issues/9\n")


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("## What happened\nx\n", r"friction\.md:1: the draft starts with a `# title` line"),
        ("\n# t\n## Why\n", r"friction\.md:3: unknown section 'Why'; use What happened, "),
        ("# t\nhello\n", r"friction\.md:2: text before the first `## ` section"),
        ("# t\n## What happened\nx\n", r"friction\.md: no `## Expected` section"),
        (
            "# t\n## What happened\n\n## Expected\nx\n## Workaround\n## Paths\n",
            r"friction\.md: `## What happened` is empty",
        ),
    ],
)
def test_a_malformed_draft_is_refused(put: Writer, text: str, error: str) -> None:
    path = put("friction.md", text)
    with pytest.raises(DkError, match=error):
        friction.parse(path)


def test_a_missing_draft_says_how_to_write_one(repo: Path) -> None:
    with pytest.raises(DkError, match=r"nope\.md: not found; write the draft: # title, then ## "):
        friction.parse(repo / "nope.md")


def test_without_paths_or_remote(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub_gh(monkeypatch, [])
    path = put("f.md", "# t\n## What happened\nx\n## Expected\ny\n## Workaround\n## Paths\n")
    assert dk(repo, path, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "## Workaround\n\n(none)\n" in out
    assert "## Paths\n\n(none)\n" in out
    assert "- repo: none (no origin remote)\n" in out
    assert "(no paths)" in out


def test_gh_missing_or_failing_is_one_line(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError

    def failing(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, "", "HTTP 404\n")

    monkeypatch.setattr(friction.subprocess, "run", missing)
    with pytest.raises(DkError, match=r"^gh is not installed; dk friction runs on the host"):
        friction.gh(repo, "issue", "list")
    monkeypatch.setattr(friction.subprocess, "run", failing)
    with pytest.raises(DkError, match=r"^gh issue list -R: HTTP 404$"):
        friction.gh(repo, "issue", "list", "-R", "x")

    def working(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, "[]\n", "")

    monkeypatch.setattr(friction.subprocess, "run", working)
    assert friction.gh(repo, "issue", "list") == "[]\n"
    monkeypatch.setattr(friction.subprocess, "run", failing)
    with pytest.raises(DkError, match=r"^gh issue list -R: HTTP 404$"):
        friction.gh(repo, "issue", "list", "-R", "x")


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("https://user:ghp_s3cr3t@github.com/me/demo-proj.git", "me/demo-proj"),
        ("https://user:p@ss@s3cr3t@github.com/me/demo-proj.git", "me/demo-proj"),
        ("https://github.com/me/demo-proj", "me/demo-proj"),
        ("ssh://git@github.com/me/demo-proj.git", "me/demo-proj"),
        ("git@github.com:me/demo-proj.git", "me/demo-proj"),
        ("https://oauth2:glpat-s3cr3t@gitlab.example.com/me/demo-proj.git", "unknown"),
        ("https://s3cr3t@evil.example/github.com/me/demo-proj.git", "unknown"),
        ("https://github.com.evil.example/me/demo-proj.git", "unknown"),
        ("git@github.com:me/demo-proj.git:s3cr3t", "unknown"),
        ("https://github.com/me/demo proj/x", "unknown"),
        ("/srv/git/demo-proj.git", "unknown"),
    ],
    ids=[
        "token-in-https",
        "at-in-password",
        "plain-https",
        "ssh-scheme",
        "scp",
        "not-github",
        "github-in-path",
        "github-prefix-host",
        "scp-trailing",
        "odd-path",
        "local",
    ],
)
def test_the_remote_is_only_its_slug_never_the_url(url: str, shown: str) -> None:
    """The issue is public: nothing from origin's URL but owner/repo may reach it."""
    assert friction.slug(url) == shown
    assert "s3cr3t" not in friction.slug(url)


def test_the_remote_comes_from_origin(repo: Path) -> None:
    git(repo, "remote", "add", "origin", "https://user:p@ss@s3cr3t@github.com/me/demo-proj.git")
    assert friction.remote(repo) == "me/demo-proj"
