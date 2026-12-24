"""`dk python smoke`: build the prod image, start it, wait for healthy, call /mcp, remove it.

Needs a docker CLI and daemon. Probes run inside the container (`docker exec`), so no port is
published, and it works from the devcontainer (which talks to the host's daemon) exactly as from a
host. The MCP probe runs when the app serves MCP (`interfaces` in the answers; MCP when unset).
An app with the db stack opens its database at startup, so its container joins this checkout's
compose network (`<CHECKOUT_ID>_default`, where the `db` service is) with the devcontainer's
DATABASE_URL; without the db stack it runs alone, as before.

Any other setting that the app needs to start is in the project's own, committed
`python/smoke.toml`, with a made-up value. Nothing else reaches the container: no variable of the
caller's environment, and no secret.
"""

import json
import os
import re
import subprocess
import sys
import textwrap
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Final

from devkit_core.facts import DkError, Facts, Layout

# Images a checkout builds outside the devcontainer CLI carry this label, valued with the
# checkout's path, so `make clean` (tools/dev.py) finds them.
CHECKOUT_LABEL: Final = "template-core.checkout"
TIMEOUT_S: Final = 60
SETTINGS_FILE: Final = "smoke.toml"
# The table's name says what goes in it, right where the values are.
SETTINGS_TABLE: Final = "made-up-settings"
SETTING: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# How much of a failed app's log is shown: its last lines, and at most so many characters of them.
LOG_LINES: Final = 50
LOG_CHARS: Final = 10_000
# A user name can be a token, and a password can hold a raw `@` or `/`: up to the last `@`.
URL_LOGIN: Final = re.compile(r"://(?:[^\s/?#:]*:\S*|[^\s/?#]*)@")
REFERENCE: Final = re.compile(r"(?<![a-z0-9+.-])op://", re.IGNORECASE)
# Healthy is not yet answering: right after a fresh build on a loaded host, `docker exec` has
# printed nothing (exit 0). Each pause before the next try; the try after the last one is final.
MCP_BACKOFF_S: Final = (1, 2, 4, 8)
# Runs inside the prod container with its own interpreter: POST an MCP initialize, print the reply.
MCP_INITIALIZE: Final = """
import json, urllib.request
body = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "smoke", "version": "0"},
    },
}
request = urllib.request.Request(
    "http://127.0.0.1:8000/mcp",
    data=json.dumps(body).encode(),
    headers={"Accept": "application/json, text/event-stream", "Content-Type": "application/json"},
    method="POST",
)
print(urllib.request.urlopen(request, timeout=5).read().decode())
"""

type Docker = Callable[..., str]


class SmokeError(DkError):
    """The prod image did not behave."""


def docker_in(cwd: Path) -> Docker:
    """A docker runner in ``cwd`` that fails loudly and returns stdout (`logs`: stderr as well)."""

    def docker(*args: str) -> str:
        result = subprocess.run(
            ["docker", *args],
            stdin=subprocess.DEVNULL,  # else docker eats the caller's stdin (devcontainer exec)
            stdout=subprocess.PIPE,
            # `docker logs` writes what the app wrote to stderr, its errors, to its own stderr.
            stderr=subprocess.STDOUT if args[0] == "logs" else subprocess.PIPE,
            text=True,
            errors="replace",
            cwd=cwd,
            check=False,
        )
        if result.returncode != 0:
            output = f"{result.stdout}{result.stderr or ''}"
            msg = f"docker {args[0]} failed ({result.returncode}):\n{output}"
            raise SmokeError(msg)
        return result.stdout.strip()

    return docker


def last_log(docker: Docker, container: str) -> str:
    """The end of the container's log, for an error that CI may show to anyone.

    A login in a URL is masked: this checkout's DATABASE_URL can be a real one. The mark before each
    line says that it is the app's (or docker's, when the log can't be read), and keeps a GitHub
    runner from obeying a `::command::`.
    """
    what = "The end of its log"
    try:
        text = docker("logs", "--tail", str(LOG_LINES), container)
    except SmokeError as error:  # the caller's error still says why the app failed
        what, text = "Its log could not be read", str(error)
    if not text:
        return "It logged nothing."
    text = URL_LOGIN.sub("://***@", text)[-LOG_CHARS:]
    return f"{what}:\n{textwrap.indent(text, '| ', lambda _line: True)}"


def wait_until_healthy(
    docker: Docker, container: str, sleep: Callable[[float], None] = time.sleep
) -> None:
    """Wait for the image's own HEALTHCHECK (GET /healthz) to report healthy.

    Raises:
        SmokeError: the app exited, its health check fails, or it did not get healthy in time.
    """
    deadline = time.monotonic() + TIMEOUT_S
    while True:
        (inspected,) = json.loads(docker("inspect", container))
        state = inspected["State"]
        status = state["Health"]["Status"]
        # Before the health: Docker calls an exited container unhealthy too.
        if not state["Running"]:
            why = f"the app exited with status {state['ExitCode']} before it was healthy"
        elif status == "healthy":
            return
        elif status == "unhealthy":
            why = "the app is running, but its health check (GET /healthz) fails"
        elif time.monotonic() > deadline:
            why = f"the app is running, but was not healthy within {TIMEOUT_S} seconds"
        else:
            sleep(1)
            continue
        msg = f"{why}. {last_log(docker, container)}"
        raise SmokeError(msg)


def image(layout: Layout) -> str:
    """The image tag, per checkout (CHECKOUT_ID: the devcontainer id): never shared."""
    checkout = os.environ.get("CHECKOUT_ID", "local")  # ruff: ignore[banned-api] devcontainer env
    return f"{layout.facts.project_name}:smoke-{checkout}"


def database(facts: Facts) -> list[str]:
    """`docker run` arguments that give the container this checkout's database (db stack only).

    Raises:
        SmokeError: the db stack is on but this is not a devcontainer (no CHECKOUT_ID or
            DATABASE_URL to join).
    """
    if "db" not in facts.stacks:
        return []
    env = os.environ  # ruff: ignore[banned-api] the devcontainer's compose project and database
    checkout, url = env.get("CHECKOUT_ID"), env.get("DATABASE_URL")
    if not checkout or not url:
        msg = (
            "the app has the db stack, so its image needs this checkout's database: run "
            "`make smoke` (CHECKOUT_ID and DATABASE_URL come from the devcontainer)"
        )
        raise SmokeError(msg)
    return ["--network", f"{checkout}_default", "--env", f"DATABASE_URL={url}"]


def made_up_settings(layout: Layout) -> dict[str, str]:
    """The settings the project gives this run, from its smoke.toml (none without the file).

    An error names the setting and never quotes its value, which may be a real one by mistake.

    Raises:
        SmokeError: the file is not one table of strings, a value is a 1Password reference, or a
            setting is the db stack's own.
    """
    path = layout.stack / SETTINGS_FILE
    if not path.is_file():
        return {}
    where = layout.rel(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        msg = f"{where} is not valid TOML: {error}"
        raise SmokeError(msg) from error
    table = data.get(SETTINGS_TABLE)
    if not isinstance(table, dict) or len(data) != 1:
        msg = f"{where} must hold one table, [{SETTINGS_TABLE}], and nothing else"
        raise SmokeError(msg)
    for name, value in table.items():
        if not SETTING.fullmatch(name):
            msg = f"{where}: {name!r} is not the name of an environment variable"
            raise SmokeError(msg)
        if not isinstance(value, str):
            why = 'must be a string, as in an environment: "8080", "true"'
        elif REFERENCE.search(value):
            why = "is a 1Password reference; smoke gets no secret, so make a value up"
        elif name == "DATABASE_URL" and "db" in layout.facts.stacks:
            why = "is this checkout's database, which smoke sets itself: take the line out"
        else:
            continue
        msg = f"{where}: {name} {why}"
        raise SmokeError(msg)
    return table


def initialize(docker: Docker, container: str) -> object:
    """One MCP initialize inside the container: the reply, decoded.

    Raises:
        SmokeError: `docker exec` failed, or the probe printed no JSON.
    """
    out = docker("exec", container, "python", "-c", MCP_INITIALIZE)
    try:
        return json.loads(out)
    except json.JSONDecodeError as error:
        msg = f"MCP initialize printed no JSON: {out!r}"
        raise SmokeError(msg) from error


def probe_mcp(docker: Docker, container: str, sleep: Callable[[float], None] = time.sleep) -> None:
    """POST an MCP initialize inside the container and print the server's name.

    No reply yet is retried with backoff (MCP_BACKOFF_S); a reply is final.

    Raises:
        SmokeError: still no reply after the last try, or the reply carries no serverInfo.
    """
    for delay in MCP_BACKOFF_S:
        try:
            reply = initialize(docker, container)
            break
        except SmokeError as error:
            why = str(error).splitlines()[0]
            print(f"mcp: no reply yet ({why}); retrying in {delay}s", file=sys.stderr)
            sleep(delay)
    else:
        reply = initialize(docker, container)
    result = reply.get("result") if isinstance(reply, dict) else None
    server = result.get("serverInfo") if isinstance(result, dict) else None
    if not server:
        msg = f"MCP initialize returned no serverInfo: {reply!r}"
        raise SmokeError(msg)
    print("mcp:", server)


def main(layout: Layout, docker: Docker | None = None) -> int:
    """Build, run, probe, remove.

    Raises:
        SmokeError: the repo is a library (no image to smoke).
    """
    facts = layout.facts
    if facts.kind != "app":
        msg = f"smoke tests an app's prod image; {facts.project_name} is a {facts.kind}"
        raise SmokeError(msg)
    run = docker or docker_in(layout.stack)
    tag = image(layout)
    label = f"{CHECKOUT_LABEL}={facts.root}"
    joins = database(facts)  # before the build: a missing database fails fast
    if given := made_up_settings(layout):
        names = ", ".join(given)
        where = layout.rel(layout.stack / SETTINGS_FILE)
        print(f"made-up settings from {where}: {names}", flush=True)  # above an error, in CI too
    settings = [arg for name, value in given.items() for arg in ("--env", f"{name}={value}")]
    run("build", "--target", "prod", "--label", label, "--tag", tag, ".")
    container = run("run", "--detach", *joins, *settings, tag)
    try:
        wait_until_healthy(run, container)
        print("healthz: healthy")
        if "mcp" in facts.strings("interfaces", ("mcp",)):
            probe_mcp(run, container)
    finally:
        run("rm", "--force", container)
    return 0
