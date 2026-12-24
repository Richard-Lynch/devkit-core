"""`dk python smoke|api-check|release`: docker, griffe and the GitHub API stubbed at their edges."""

import io
import json
import subprocess
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from devkit_core import cli, facts
from devkit_core.cli import main
from devkit_core.facts import Layout
from devkit_core.python import api_check, release, smoke
from devkit_core.python.release import ReleaseError
from devkit_core.python.smoke import SmokeError
from tests.conftest import PACKAGE, Writer, git

# --- release ----------------------------------------------------------------------------------

versions = st.tuples(*[st.integers(0, 99)] * 3).map(lambda v: ".".join(map(str, v)))
body_lines = st.text(
    st.characters(blacklist_characters="\r\n#[", blacklist_categories=["Cs"]), min_size=1
)
bodies = st.lists(body_lines.filter(str.strip), min_size=1, max_size=5).map("\n".join)


@given(wanted=versions, body=bodies, other=versions)
def test_notes_return_exactly_the_versions_section(wanted: str, body: str, other: str) -> None:
    changelog = f"# Changelog\n\n## [{wanted}] - 2026-01-01\n\n{body}\n\n## [{other}x]\n\nolder\n"
    assert release.notes(changelog, wanted) == body.strip()


@pytest.mark.parametrize(
    "changelog",
    ["# Changelog\n", "## [1.0.0]\n\n## [0.9.0]\n\nold\n", "## [1.0.00]\n\nlookalike\n"],
    ids=["no-section", "empty-section", "near-miss-version"],
)
def test_missing_or_empty_notes_fail(changelog: str) -> None:
    with pytest.raises(ReleaseError, match=r"no non-empty '## \[1\.0\.0\]' section"):
        release.notes(changelog, "1.0.0")


@pytest.mark.parametrize("version", ["1.0", "1.0.0rc1", "v1.0.0", "01.2.x"])
def test_version_must_be_major_minor_patch(layout: Layout, put: Writer, version: str) -> None:
    put("python/pyproject.toml", f'[project]\nversion = "{version}"\n')
    with pytest.raises(ReleaseError, match=r"is not MAJOR\.MINOR\.PATCH"):
        release.version(layout)


def http_error(code: int) -> urllib.error.HTTPError:
    url, reason = "https://api.github.com/repos/o/r/releases/tags/v1.0.0", "stub"
    return urllib.error.HTTPError(url, code, reason, Message(), io.BytesIO())


@pytest.fixture
def ci_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GH_TOKEN", "t")


@pytest.mark.parametrize(("status", "expected"), [(200, True), (404, False)])
@pytest.mark.usefixtures("ci_env")
def test_released_asks_the_api(
    monkeypatch: pytest.MonkeyPatch, status: int, expected: bool
) -> None:
    asked: list[str] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        asked.append(request.full_url)
        if status != 200:
            raise http_error(status)
        return io.BytesIO(b"{}")

    monkeypatch.setattr(release.urllib.request, "urlopen", urlopen)
    assert release.released("v1.0.0") is expected
    assert asked == ["https://api.github.com/repos/o/r/releases/tags/v1.0.0"]


@pytest.mark.usefixtures("ci_env")
def test_released_fails_loudly_on_other_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def urlopen(request: object, timeout: float) -> io.BytesIO:
        raise http_error(500)

    monkeypatch.setattr(release.urllib.request, "urlopen", urlopen)
    with pytest.raises(urllib.error.HTTPError, match="stub") as raised:
        release.released("v1.0.0")
    assert raised.value.fp.closed


@pytest.mark.usefixtures("ci_env")
def test_status_and_notes_through_the_cli(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    put("python/pyproject.toml", '[project]\nversion = "1.2.3"\n')
    put("CHANGELOG.md", "# Changelog\n\n## [1.2.3]\n\n- Fixed it.\n")
    monkeypatch.setattr(release, "released", lambda tag: tag == "v1.2.3")
    assert main(["python", "release", "status", "--root", str(repo)]) == 0
    assert capsys.readouterr().out == "version=1.2.3\nreleased=true\n"
    assert main(["python", "release", "notes", "--root", str(repo)]) == 0
    assert capsys.readouterr().out == "- Fixed it.\n"


@pytest.mark.parametrize(
    ("files", "notes"),
    [
        ({"python/CHANGELOG.md": "## [1.2.3]\n\n- Stack.\n", "CHANGELOG.md": "x"}, "- Stack."),
        ({"CHANGELOG.md": "## [1.2.3]\n\n- Root.\n"}, "- Root."),
    ],
    ids=["stack-changelog-wins", "root-fallback"],
)
def test_notes_prefer_the_stacks_changelog(
    repo: Path,
    put: Writer,
    capsys: pytest.CaptureFixture[str],
    files: dict[str, str],
    notes: str,
) -> None:
    put("python/pyproject.toml", '[project]\nversion = "1.2.3"\n')
    put("pyproject.toml", '[project]\nversion = "9.9.9"\n')  # not the stack's: never read
    for rel, text in files.items():
        put(rel, text)
    assert main(["python", "release", "notes", "--root", str(repo)]) == 0
    assert capsys.readouterr().out == f"{notes}\n"


@pytest.mark.usefixtures("ci_env")
def test_status_reads_the_stacks_pyproject(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    put("python/pyproject.toml", '[project]\nversion = "1.2.3"\n')
    put("pyproject.toml", '[project]\nversion = "9.9.9"\n')
    asked: list[str] = []
    monkeypatch.setattr(release, "released", lambda tag: asked.append(tag) or False)
    assert main(["python", "release", "status", "--root", str(repo)]) == 0
    assert capsys.readouterr().out == "version=1.2.3\nreleased=false\n"
    assert asked == ["v1.2.3"]


def test_flat_layout_reads_the_root_pyproject(repo: Path, put: Writer) -> None:
    put("pyproject.toml", '[project]\nversion = "0.1.0"\n')
    assert release.version(Layout(facts.load(repo), "flat")) == "0.1.0"


# --- smoke ------------------------------------------------------------------------------------


class FakeDocker:
    """Answers docker subcommands; records every call. A health of `exited 3` is an exited app's."""

    def __init__(self, health: list[str], reply: object, log: str = "the logs") -> None:
        self.health = health
        self.reply = reply
        self.log = log
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> str:
        self.calls.append(args)
        match args[0]:
            case "run":
                return "c1"
            case "inspect":
                health, _, exited = self.health.pop(0).partition(" ")
                status = {"Status": "unhealthy" if exited else health}  # as Docker reports it
                state = {"Running": not exited, "ExitCode": int(exited or 0), "Health": status}
                return json.dumps([{"State": state}])
            case "exec":
                return json.dumps(self.reply)
            case "logs":
                return self.log
            case _:
                return ""


MCP_REPLY = {"result": {"serverInfo": {"name": "demo"}}}


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smoke.time, "sleep", lambda _s: None)


def test_smoke_builds_probes_and_removes(
    layout: Layout, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CHECKOUT_ID", "abc")
    monkeypatch.setattr(smoke.time, "sleep", lambda _s: None)
    docker = FakeDocker(["starting", "healthy"], MCP_REPLY)
    assert smoke.main(layout, docker) == 0
    root = layout.facts.root
    assert docker.calls[0] == (
        "build", "--target", "prod", "--label", f"template-core.checkout={root}",
        "--tag", "demo-proj:smoke-abc", ".",
    )  # fmt: skip
    assert docker.calls[1] == ("run", "--detach", "demo-proj:smoke-abc")
    assert docker.calls[-1] == ("rm", "--force", "c1")
    assert capsys.readouterr().out == "healthz: healthy\nmcp: {'name': 'demo'}\n"


def with_db(layout: Layout) -> Layout:
    root = layout.facts.root
    answers = root / ".copier-answers.yml"
    answers.write_text(
        answers.read_text().replace("stacks:\n- python\n", "stacks:\n- python\n- db\n")
    )
    return Layout(facts.load(root))


def test_smoke_runs_a_db_app_on_the_checkouts_database(
    layout: Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHECKOUT_ID", "demo-abc")
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:app@db:5432/app")
    docker = FakeDocker(["healthy"], MCP_REPLY)
    assert smoke.main(with_db(layout), docker) == 0
    assert docker.calls[1] == (
        "run", "--detach", "--network", "demo-abc_default",
        "--env", "DATABASE_URL=postgresql://app:app@db:5432/app", "demo-proj:smoke-demo-abc",
    )  # fmt: skip


def test_smoke_runs_an_app_without_db_alone(
    layout: Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHECKOUT_ID", "demo-abc")
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:app@db:5432/app")
    docker = FakeDocker(["healthy"], MCP_REPLY)
    assert smoke.main(layout, docker) == 0
    assert docker.calls[1] == ("run", "--detach", "demo-proj:smoke-demo-abc")


@pytest.mark.parametrize("missing", ["CHECKOUT_ID", "DATABASE_URL"])
def test_smoke_of_a_db_app_needs_the_devcontainer(
    layout: Layout, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.setenv("CHECKOUT_ID", "demo-abc")
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:app@db:5432/app")
    monkeypatch.delenv(missing)
    docker = FakeDocker([], {})
    with pytest.raises(SmokeError, match=r"needs this checkout's database: run `make smoke`"):
        smoke.main(with_db(layout), docker)
    assert docker.calls == []  # nothing built


def test_smoke_skips_mcp_when_the_app_does_not_serve_it(layout: Layout, put: Writer) -> None:
    text = (layout.facts.root / ".copier-answers.yml").read_text()
    put(".copier-answers.yml", text + "interfaces:\n- rest\n")
    docker = FakeDocker(["healthy"], {})
    assert smoke.main(Layout(facts.load(layout.facts.root)), docker) == 0
    assert not any(call[0] == "exec" for call in docker.calls)


@pytest.mark.parametrize(
    ("health", "reply", "why"),
    [
        (
            ["starting", "exited 3"],
            MCP_REPLY,
            r"exited with status 3 before it was healthy\. The end of its log:\n\| the logs$",
        ),
        (["exited 0"], MCP_REPLY, "exited with status 0 before it was healthy"),
        (
            ["unhealthy"],
            MCP_REPLY,
            r"is running, but its health check \(GET /healthz\) fails\. The end .*:\n\| the logs$",
        ),
        (["healthy"], {"error": {}}, "MCP initialize returned no serverInfo"),
    ],
)
@pytest.mark.usefixtures("no_sleep")
def test_smoke_failures_still_remove_the_container(
    layout: Layout, health: list[str], reply: object, why: str
) -> None:
    docker = FakeDocker(health, reply)
    with pytest.raises(SmokeError, match=why):
        smoke.main(layout, docker)
    assert docker.calls[-1] == ("rm", "--force", "c1")


class SlowMcp(FakeDocker):
    """A fresh container: `docker exec` fails, then prints nothing, then answers (``outs``)."""

    def __init__(self, outs: list[str | None]) -> None:
        super().__init__([], {})
        self.outs = outs

    def __call__(self, *args: str) -> str:
        self.calls.append(args)
        out = self.outs.pop(0)
        if out is None:
            msg = "docker exec failed (1):\nOCI runtime exec failed"
            raise SmokeError(msg)
        return out


def test_smoke_retries_mcp_until_it_answers(capsys: pytest.CaptureFixture[str]) -> None:
    slept: list[float] = []
    docker = SlowMcp([None, "", json.dumps(MCP_REPLY)])
    smoke.probe_mcp(docker, "c1", sleep=slept.append)
    assert slept == [1, 2]
    captured = capsys.readouterr()
    assert captured.out == "mcp: {'name': 'demo'}\n"
    assert captured.err == (
        "mcp: no reply yet (docker exec failed (1):); retrying in 1s\n"
        "mcp: no reply yet (MCP initialize printed no JSON: ''); retrying in 2s\n"
    )


def test_smoke_gives_up_on_mcp_after_the_backoff() -> None:
    slept: list[float] = []
    docker = SlowMcp([""] * (len(smoke.MCP_BACKOFF_S) + 1))
    with pytest.raises(SmokeError, match="MCP initialize printed no JSON: ''"):
        smoke.probe_mcp(docker, "c1", sleep=slept.append)
    assert slept == list(smoke.MCP_BACKOFF_S)
    assert not docker.outs  # every try was made


def test_smoke_does_not_retry_an_mcp_reply() -> None:
    slept: list[float] = []
    with pytest.raises(SmokeError, match="returned no serverInfo"):
        smoke.probe_mcp(SlowMcp(['{"error": {}}']), "c1", sleep=slept.append)
    assert not slept


def test_smoke_times_out(layout: Layout, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, smoke.TIMEOUT_S + 1.0])
    monkeypatch.setattr(smoke.time, "monotonic", lambda: next(clock))
    with pytest.raises(SmokeError, match="is running, but was not healthy within 60 seconds"):
        smoke.wait_until_healthy(FakeDocker(["starting"], {}), "c1", sleep=lambda _s: None)


def test_smoke_shows_a_bounded_log_without_passwords() -> None:
    """Anyone can read a public repo's CI: the log is the app's, whatever it wrote."""
    log = "::error::x\n\nto postgresql://app:s3cr3t%2F@db:5432/app and http://h:80/ failed"
    docker = FakeDocker([], {}, log)
    assert smoke.last_log(docker, "c1") == (
        "The end of its log:\n| ::error::x\n| \n"
        "| to postgresql://***@db:5432/app and http://h:80/ failed"
    )
    assert docker.calls == [("logs", "--tail", "50", "c1")]
    long = smoke.last_log(FakeDocker([], {}, "a" * smoke.LOG_CHARS + "end"), "c1")
    assert len(long) < smoke.LOG_CHARS + 50
    assert long.endswith("aend")
    assert smoke.last_log(FakeDocker([], {}, ""), "c1") == "It logged nothing."


@pytest.mark.parametrize(
    "login", ["app:pw", ":pw", "app:p@ss", "app:p/s?s#", "a@corp:p@/s", "token", "to@ken"]
)
def test_smoke_masks_every_login_in_a_url(login: str) -> None:
    log = f"at x://{login}@db/app, https://h/a?b=c and me@h.example"
    shown = smoke.last_log(FakeDocker([], {}, log), "c1").splitlines()
    assert shown[1:] == ["| at x://***@db/app, https://h/a?b=c and me@h.example"]


class Stopped(FakeDocker):
    """`docker <command>` fails with ``error``."""

    def __init__(self, command: str, error: BaseException) -> None:
        super().__init__(["exited 3"], {})
        self.command = command
        self.error = error

    def __call__(self, *args: str) -> str:
        out = super().__call__(*args)
        if args[0] == self.command:
            raise self.error
        return out


def test_smoke_says_why_the_app_failed_without_its_log(layout: Layout) -> None:
    error = SmokeError("docker logs failed (1):\n::error::no log at x://app:pw@h/")
    docker = Stopped("logs", error)
    with pytest.raises(SmokeError) as raised:
        smoke.main(layout, docker)
    assert str(raised.value) == (
        "the app exited with status 3 before it was healthy. Its log could not be read:\n"
        "| docker logs failed (1):\n| ::error::no log at x://***@h/"
    )
    assert docker.calls[-1] == ("rm", "--force", "c1")


def test_smoke_interrupted_still_removes_the_container(layout: Layout) -> None:
    docker = Stopped("inspect", KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        smoke.main(layout, docker)
    assert docker.calls[-1] == ("rm", "--force", "c1")


def test_smoke_gives_the_app_its_made_up_settings(
    layout: Layout, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """template-core#268. Only the file's: not a variable of the caller's environment."""
    monkeypatch.setenv("CHECKOUT_ID", "abc")
    monkeypatch.setenv("SECRET_API_KEY", "op://vault/item/field")
    monkeypatch.setenv("API_KEY", "real")
    put("python/smoke.toml", '[made-up-settings]\nAPP_TOKENS = \'{"t": "$1"}\'\nAPP_URL = ""\n')
    docker = FakeDocker(["healthy"], MCP_REPLY)
    assert smoke.main(layout, docker) == 0
    assert docker.calls[1] == (
        "run", "--detach", "--env", 'APP_TOKENS={"t": "$1"}', "--env", "APP_URL=",
        "demo-proj:smoke-abc",
    )  # fmt: skip
    out = capsys.readouterr().out
    assert out.startswith("made-up settings from python/smoke.toml: APP_TOKENS, APP_URL\n")
    assert "$1" not in out


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("[made-up-settings\n", "is not valid TOML"),
        ("", r"must hold one table, \[made-up-settings\]"),
        ("made-up-settings = 1\n", "must hold one table"),
        ("[made-up-settings]\n[more]\n", "must hold one table"),
        ("[made-up-settings]\n'A B' = 'canary'\n", "'A B' is not the name of an environment"),
        ('[made-up-settings]\n"A\\n::x" = "canary"\n', r"'A\\n::x' is not the name"),
        ("[made-up-settings]\nPORT = 80\n", "PORT must be a string"),
        ("[made-up-settings]\nKEY = 'op://canary/a/b'\n", "KEY is a 1Password reference"),
        ("[made-up-settings]\nKEY = ' OP://canary/a/b'\n", "KEY is a 1Password reference"),
        ('[made-up-settings]\nKEY = \'{"a": "op://canary/a/b"}\'\n', "KEY is a 1Password"),
        ("[made-up-settings]\nDATABASE_URL = 'canary'\n", "DATABASE_URL is this checkout's"),
    ],
)
def test_smoke_refuses_settings_before_it_builds(
    layout: Layout, put: Writer, monkeypatch: pytest.MonkeyPatch, text: str, why: str
) -> None:
    monkeypatch.setenv("CHECKOUT_ID", "demo-abc")
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:app@db:5432/app")
    put("python/smoke.toml", text)
    docker = FakeDocker([], {})
    with pytest.raises(SmokeError, match=rf"^python/smoke\.toml:? {why}") as raised:
        smoke.main(with_db(layout), docker)
    assert "canary" not in str(raised.value)
    assert docker.calls == []


def test_smoke_lets_an_app_without_the_db_stack_name_its_own_database(
    layout: Layout, put: Writer
) -> None:
    put("python/smoke.toml", "[made-up-settings]\nDATABASE_URL = 'sqlite://'\n")
    assert smoke.made_up_settings(layout) == {"DATABASE_URL": "sqlite://"}


@pytest.mark.parametrize("url", ["https://shop://x", "desktop://callback", "x-op://y"])
def test_smoke_takes_a_url_whose_scheme_only_ends_like_a_reference(
    layout: Layout, put: Writer, url: str
) -> None:
    put("python/smoke.toml", f"[made-up-settings]\nAPP_URL = '{url}'\n")
    assert smoke.made_up_settings(layout) == {"APP_URL": url}


def test_smoke_is_for_apps(repo: Path, put: Writer) -> None:
    text = (repo / ".copier-answers.yml").read_text().replace("kind: app", "kind: library")
    put(".copier-answers.yml", text)
    with pytest.raises(SmokeError, match="demo-proj is a library"):
        smoke.main(Layout(facts.load(repo)), FakeDocker([], {}))


def test_docker_runs_in_the_stack_and_fails_loudly(
    layout: Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, object]] = []

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append({"argv": argv, **kwargs})
        code = 0 if argv[1] == "ps" else 2
        return subprocess.CompletedProcess(argv, code, " out \n", "err")

    monkeypatch.setattr(smoke.subprocess, "run", run)
    docker = smoke.docker_in(layout.stack)
    assert docker("ps") == "out"
    assert seen[0]["cwd"] == layout.stack
    assert seen[0]["stdin"] == subprocess.DEVNULL
    with pytest.raises(SmokeError, match=r"docker build failed \(2\):\n out \nerr"):
        docker("build")


def test_docker_logs_include_what_the_app_wrote_to_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A startup error goes to stderr, which was dropped: template-core#268."""
    cli = tmp_path / "docker"
    cli.write_text("#!/bin/sh\necho started\nprintf 'why it died \\377\\n' >&2\n")
    cli.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    docker = smoke.docker_in(tmp_path)
    assert docker("logs", "c1") == "started\nwhy it died \N{REPLACEMENT CHARACTER}"
    assert docker("ps") == "started"


# --- api-check --------------------------------------------------------------------------------


def test_api_check_without_a_tag(layout: Layout, capsys: pytest.CaptureFixture[str]) -> None:
    assert api_check.main(layout) == 0
    assert capsys.readouterr().out == "api-check: no release tag yet, so no API to break\n"


def test_api_check_runs_griffe_against_the_newest_tag(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "x")
    for tag in ("v0.9.0", "v0.10.0", "w1"):
        git(repo, "tag", tag)
    calls: list[tuple[list[str], object]] = []
    real = subprocess.run

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[0] == "git":
            return real(argv, cwd=repo, capture_output=True, text=True, check=True)
        calls.append((argv, kwargs.get("cwd")))
        return subprocess.CompletedProcess(argv, 3)

    monkeypatch.setattr(api_check.subprocess, "run", run)
    assert main(["python", "api-check", "--root", str(repo)]) == 3
    assert capsys.readouterr().out == "api-check: demo_proj against v0.10.0\n"
    # griffe resolves --search against the tag checkout's root, so it runs from the repo root and
    # searches python/src (a tag whose package is under python/src, as every v2 repo's is)
    assert calls == [
        (
            [
                "uv", "run", "--project", str(repo / "python"), "griffe", "check", "demo_proj",
                "--search", "python/src", "--against", "v0.10.0", "--verbose",
            ],
            repo,
        )
    ]  # fmt: skip


def test_api_check_flat_layout_searches_src_from_the_root(layout: Layout) -> None:
    """The old root-src layout (devkit-core before v0.7.0): the stack is the root, src is `src`."""
    flat = Layout(layout.facts, "flat")
    argv = api_check.command(flat, "v1.0.0")
    assert argv[:4] == ["uv", "run", "--project", str(flat.stack)]
    assert argv[argv.index("--search") + 1] == "src"


def test_api_check_scope_defaults_to_the_package(layout: Layout) -> None:
    assert api_check.scope(layout, []) == ["demo_proj"]


@pytest.mark.parametrize(
    "dotted", [f"{PACKAGE}.cli.main", f"{PACKAGE}.nope", "other.cli", f"{PACKAGE}x"]
)
def test_api_check_refuses_what_is_not_a_module_of_the_package(
    repo: Path, put: Writer, capsys: pytest.CaptureFixture[str], dotted: str
) -> None:
    put(f"python/src/{PACKAGE}/cli.py", "def main() -> int: ...\n")
    assert main(["python", "api-check", dotted, "--root", str(repo)]) == 1
    assert capsys.readouterr().err == (
        f"dk: api-check: {dotted} is not a module of {PACKAGE} under python/src/ "
        f"(griffe checks modules, e.g. {PACKAGE}.cli)\n"
    )


def tagged(repo: Path, put: Writer, version: str, tag: str = "v1.0.0") -> None:
    """A repo with cli.py and api/, tagged ``tag``, whose pyproject is at ``version``."""
    put(f"python/src/{PACKAGE}/cli.py", "def main() -> int: ...\n")
    put(f"python/src/{PACKAGE}/api/__init__.py", "")
    put("python/pyproject.toml", f'[project]\nversion = "{version}"\n')
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "x")
    git(repo, "tag", tag)


# griffe's --verbose report of a break (a real run's shape): `<file>:<line>: <object>:`, then why
CLI_BREAK = f"python/src/{PACKAGE}/cli.py:1: main(argv):\nParameter was removed\n\n"
API_BREAK = f"python/src/{PACKAGE}/api/__init__.py:0: Client:\nPublic object was removed\n\n"


def griffe_stub(
    repo: Path, monkeypatch: pytest.MonkeyPatch, out: str | dict[str, str] = CLI_BREAK
) -> list[list[str]]:
    """Stub griffe: it reports ``out`` (per target, for a dict) and exits 1 when that is not empty.

    Returns the argv of each griffe call.
    """
    calls: list[list[str]] = []
    real = subprocess.run

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[0] == "git":
            return real(argv, cwd=repo, capture_output=True, text=True, check=True)
        calls.append(argv)
        text = out.get(argv[6], "") if isinstance(out, dict) else out
        return subprocess.CompletedProcess(argv, 1 if text else 0, stdout=text)

    monkeypatch.setattr(api_check.subprocess, "run", run)
    return calls


def test_api_check_checks_only_the_named_modules(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """dk's own `make api-check`: its Python API is the CLI module, not every module."""
    tagged(repo, put, "1.0.0")
    calls = griffe_stub(repo, monkeypatch, {f"{PACKAGE}.cli": CLI_BREAK})
    argv = ["python", "api-check", f"{PACKAGE}.cli", f"{PACKAGE}.api", "--root", str(repo)]
    assert main(argv) == 1  # the first failed; the second still ran
    assert [call[6] for call in calls] == [f"{PACKAGE}.cli", f"{PACKAGE}.api"]
    out, err = capsys.readouterr()
    assert out == (
        f"api-check: {PACKAGE}.cli against v1.0.0\n{CLI_BREAK}"
        f"api-check: {PACKAGE}.api against v1.0.0\n"
    )
    assert err == (
        f"dk: api-check: breaks no breaking or removed fragment names: {PACKAGE}.cli.main: name "
        "each in one (`dk release fragment breaking TEXT`), or bump the major\n"
    )


def test_api_check_reads_the_modules_from_pyproject(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An application names its API in its own pyproject.toml: template-core#119."""
    tagged(repo, put, "1.1.0")
    config = f'[tool.devkit]\napi = ["{PACKAGE}.cli"]\n'
    put("python/pyproject.toml", f'[project]\nversion = "1.1.0"\n{config}')
    calls = griffe_stub(repo, monkeypatch, "")
    assert main(["python", "api-check", "--root", str(repo)]) == 0
    assert [call[6] for call in calls] == [f"{PACKAGE}.cli"]
    calls.clear()
    assert main(["python", "api-check", f"{PACKAGE}.api", "--root", str(repo)]) == 0
    assert [call[6] for call in calls] == [f"{PACKAGE}.api"]  # arguments win over the config


@pytest.mark.parametrize("api", ['"demo_proj.cli"', "[1]", '{ cli = "x" }', "[]"])
def test_api_check_refuses_a_config_that_is_not_a_list_of_modules(
    repo: Path, put: Writer, capsys: pytest.CaptureFixture[str], api: str
) -> None:
    put("python/pyproject.toml", f"[tool.devkit]\napi = {api}\n")
    assert main(["python", "api-check", "--root", str(repo)]) == 1
    err = capsys.readouterr().err
    assert err.startswith("dk: python/pyproject.toml: [tool.devkit] api must be a non-empty list")
    assert f'e.g. ["{PACKAGE}.cli"]' in err


def test_api_check_refuses_a_configured_module_that_is_not_one(
    repo: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put("python/pyproject.toml", f'[tool.devkit]\napi = ["{PACKAGE}.nope"]\n')
    assert main(["python", "api-check", "--root", str(repo)]) == 1
    assert f"dk: api-check: {PACKAGE}.nope is not a module of {PACKAGE}" in capsys.readouterr().err


def test_api_check_reports_invalid_pyproject(
    repo: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put("python/pyproject.toml", "[tool.devkit\n")
    assert main(["python", "api-check", "--root", str(repo)]) == 1
    assert capsys.readouterr().err.startswith("dk: python/pyproject.toml: ")


def test_api_check_reads_the_broken_objects_from_griffe(layout: Layout) -> None:
    """A real griffe 2.4 report: parameters, a re-export's target, a removed module (`<module>`)."""
    output = (
        "python/src/pkg/mod.py:1: exported(b):\nParameter was removed\n\n"
        "python/src/pkg/mod.py:3: NewDefaults.__init__(backend):\nParameter default was changed:\n"
        "  Old: 'bg'\n  New: 'tmux'\n\n"
        "python/src/pkg/mod.py:3: NewDefaults.__init__(debug):\nParameter was removed\n\n"
        "\x1b[1mpython/src/pkg/mod.py\x1b[0m:0: gone:\nPublic object was removed\n\n"
        "python/src/pkg/sub/__init__.py:0: helper:\nPublic object was removed\n\n"
        "python/src/pkg/sub/deep.py:0: <module>:\nPublic object was removed\n"
    )
    assert api_check.broken(layout, output) == [
        "pkg.mod.exported",
        "pkg.mod.NewDefaults.__init__",
        "pkg.mod.gone",
        "pkg.sub.helper",
        "pkg.sub.deep",
    ]


def test_api_check_skips_griffe_log_lines(layout: Layout) -> None:
    output = "WARNING    griffe: could not resolve x\n" + CLI_BREAK + "INFO       done\n"
    assert api_check.broken(layout, output) == [f"{PACKAGE}.cli.main"]


def test_api_check_fails_closed_on_a_break_it_cannot_read(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared break next to one dk cannot read must not pass (re-review of #26)."""
    tagged(repo, put, "0.4.0", "v0.4.0")
    put("python/changelog.d/argv.breaking.md", f"`{PACKAGE}.cli.main` takes no argv.\n")
    griffe_stub(
        repo, monkeypatch, CLI_BREAK + "C:\\odd path.py:3: thing:\nPublic object was removed\n"
    )
    assert main(["python", "api-check", "--root", str(repo)]) == 1
    assert capsys.readouterr().err == (
        "dk: api-check: griffe reported 'C:\\\\odd path.py:3: thing:', which is not a break dk can "
        "read (`<file>:<line>: <object>:`), so this check cannot pass: report it on devkit-core\n"
    )


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("Removed `pkg.mod.func`.", True),
        ("pkg.mod.func(old) is gone.", True),
        ("Removed pkg.mod.func.", True),
        ("Removed pkg.mod.func2.", False),
        ("Removed pkg.mod.func.inner.", False),
        ("Removed xpkg.mod.func.", False),
        ("Removed mod.func.", False),
        ("Removed other-pkg.mod.func.", False),
        ("Removed pkg.mod.func-like.", False),
    ],
)
def test_api_check_names_only_the_whole_path(text: str, named: bool) -> None:
    assert api_check.names(text, "pkg.mod.func") is named


def test_api_check_lets_a_break_through_on_a_major_bump(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A major bump declares every break: no fragment needs to name them."""
    tagged(repo, put, "2.0.0")
    calls = griffe_stub(repo, monkeypatch)
    assert main(["python", "api-check", "--root", str(repo)]) == 0
    assert len(calls) == 1  # griffe still ran and listed the breaks
    assert capsys.readouterr().out == (
        f"api-check: {PACKAGE} against v1.0.0\n{CLI_BREAK}"
        "api-check: 2.0.0 is a major above v1.0.0, so these breaks are allowed\n"
    )


def test_api_check_fails_when_griffe_fails_without_a_break(
    repo: Path, monkeypatch: pytest.MonkeyPatch, put: Writer
) -> None:
    """griffe could not load the package: no declaration, a major bump included, passes that."""
    tagged(repo, put, "2.0.0")
    griffe_stub(repo, monkeypatch, "ModuleNotFoundError: demo_proj\n")
    assert main(["python", "api-check", "--root", str(repo)]) == 1


@pytest.mark.parametrize(
    ("version", "tag"),
    [("1.9.0", "v1.0.0"), ("0.15.0", "v0.14.0"), ("10.0.0", "v10.2.0"), ("2.0", "v1.0.0")],
    ids=["minor", "minor-while-0.x", "same-major", "not-major-minor-patch"],
)
def test_api_check_fails_a_break_without_a_major_bump(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, version: str, tag: str
) -> None:
    tagged(repo, put, version, tag)
    griffe_stub(repo, monkeypatch)
    assert main(["python", "api-check", "--root", str(repo)]) == 1


@pytest.mark.parametrize("pyproject", ["", "[project]\n", "[project]\nversion = 2\n"])
def test_api_check_fails_a_break_without_a_version(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, pyproject: str
) -> None:
    tagged(repo, put, "1.0.0")
    put("python/pyproject.toml", pyproject)
    griffe_stub(repo, monkeypatch)
    assert main(["python", "api-check", "--root", str(repo)]) == 1


@pytest.mark.parametrize("kind", ["breaking", "removed"])
def test_api_check_lets_a_break_through_with_a_fragment_that_names_it(
    repo: Path,
    put: Writer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    kind: str,
) -> None:
    """A PR declares its break with a fragment; the version moves only in the release PR."""
    tagged(repo, put, "0.4.0", "v0.4.0")
    put("python/changelog.d/README.md", "kept\n")
    put("python/changelog.d/other.added.md", "A new command.\n")
    put(f"python/changelog.d/argv.{kind}.md", f"`{PACKAGE}.cli.main` takes no argv.\n")
    calls = griffe_stub(repo, monkeypatch)
    assert main(["python", "api-check", "--root", str(repo)]) == 0
    assert len(calls) == 1  # griffe still ran and listed the breaks
    assert capsys.readouterr().out == (
        f"api-check: {PACKAGE} against v0.4.0\n{CLI_BREAK}"
        f"api-check: {PACKAGE}.cli.main: declared in python/changelog.d/argv.{kind}.md\n"
    )


def test_api_check_fails_a_later_break_an_earlier_fragment_does_not_name(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """One declared break does not let through another: each must be named (review P1-1)."""
    tagged(repo, put, "0.4.0", "v0.4.0")
    put("python/changelog.d/argv.breaking.md", f"`{PACKAGE}.cli.main` takes no argv.\n")
    griffe_stub(repo, monkeypatch, CLI_BREAK + API_BREAK)
    assert main(["python", "api-check", "--root", str(repo)]) == 1
    out, err = capsys.readouterr()
    assert f"api-check: {PACKAGE}.cli.main: declared in python/changelog.d/argv.breaking.md" in out
    assert err.startswith(
        f"dk: api-check: breaks no breaking or removed fragment names: {PACKAGE}.api.Client: "
    )


@pytest.mark.parametrize(
    "fragments",
    [
        {},
        {"README.md": "kept\n"},
        {"x.added.md": f"{PACKAGE}.cli.main\n", "x.notes.md": f"Breaking: {PACKAGE}.cli.main\n"},
        {"x.breaking.md": f"{PACKAGE}.cli changed.\n"},
    ],
    ids=["no-directory", "no-fragment", "not-a-major-type", "names-another-object"],
)
def test_api_check_fails_a_break_no_fragment_names(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, fragments: dict[str, str]
) -> None:
    tagged(repo, put, "0.4.0", "v0.4.0")
    for name, text in fragments.items():
        put(f"python/changelog.d/{name}", text)
    griffe_stub(repo, monkeypatch)
    assert main(["python", "api-check", "--root", str(repo)]) == 1


def test_api_check_reports_a_misnamed_fragment_with_the_undeclared_break(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tagged(repo, put, "0.4.0", "v0.4.0")
    put("python/changelog.d/oops.major.md", f"{PACKAGE}.cli.main\n")
    griffe_stub(repo, monkeypatch)
    assert main(["python", "api-check", "--root", str(repo)]) == 1
    err = capsys.readouterr().err
    assert f"breaks no breaking or removed fragment names: {PACKAGE}.cli.main" in err
    assert "\npython/changelog.d/oops.major.md: a fragment is named" in err


def prepared(put: Writer, version: str, group: str) -> None:
    """The release PR: `dk release prepare` set ``version`` and wrote its CHANGELOG section."""
    put("python/pyproject.toml", f'[project]\nversion = "{version}"\n')
    put("python/changelog.d/README.md", "kept\n")
    put(
        "python/CHANGELOG.md",
        f"# Changelog\n\n## [{version}] - 2026-12-13\n\n### Added\n\n- {PACKAGE}.cli.main (#8)\n\n"
        f"### {group}\n\n- `{PACKAGE}.cli.main` takes no argv (#9)\n\n"
        "## [0.4.0] - 2026-12-01\n\n### Breaking\n\n- older (#1)\n",
    )


@pytest.mark.parametrize("group", ["Breaking", "Removed"])
def test_api_check_passes_a_0x_release_pr_that_prepared_a_break(
    repo: Path,
    put: Writer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    group: str,
) -> None:
    """While 0.x, `prepare` makes a breaking fragment a minor and moves it into the CHANGELOG."""
    tagged(repo, put, "0.4.0", "v0.4.0")
    prepared(put, "0.5.0", group)
    griffe_stub(repo, monkeypatch)
    assert main(["python", "api-check", "--root", str(repo)]) == 0
    assert capsys.readouterr().out.endswith(
        f"api-check: {PACKAGE}.cli.main: declared in python/CHANGELOG.md [0.5.0] ### {group}\n"
    )


@pytest.mark.parametrize(
    ("version", "tag", "group"),
    [
        ("0.5.0", "v0.4.0", "Changed"),
        ("0.4.0", "v0.4.0", "Breaking"),
        ("0.3.0", "v0.4.0", "Breaking"),
        ("1.1.0", "v1.0.0", "Breaking"),
    ],
    ids=["only-in-another-group", "the-tags-own-section", "behind-the-tag", "a-1.x-minor"],
)
def test_api_check_fails_a_release_pr_that_declared_no_break(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, version: str, tag: str, group: str
) -> None:
    """A 1.x release bumps the major for a break: a Breaking group under a minor is not one."""
    tagged(repo, put, "0.4.0", tag)
    prepared(put, version, group)
    griffe_stub(repo, monkeypatch)
    assert main(["python", "api-check", "--root", str(repo)]) == 1


def test_api_check_ignores_declarations_when_nothing_broke(
    repo: Path, put: Writer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tagged(repo, put, "0.4.0", "v0.4.0")
    put("python/changelog.d/x.breaking.md", "y\n")
    griffe_stub(repo, monkeypatch, "")
    assert main(["python", "api-check", "--root", str(repo)]) == 0
    assert capsys.readouterr().out == f"api-check: {PACKAGE} against v0.4.0\n"


def test_dks_own_api_is_its_entry_point() -> None:
    """The policy `make api-check` relies on: in devkit_core.cli only `main` is public."""
    assert cli.__all__ == ["main"]
