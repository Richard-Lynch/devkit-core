"""`dk python smoke`: build the prod image, start it, wait for healthy, call /mcp, remove it.

Needs a docker CLI and daemon. Probes run inside the container (`docker exec`), so no port is
published, and it works from the devcontainer (which talks to the host's daemon) exactly as from a
host. The MCP probe runs when the app serves MCP (`interfaces` in the answers; MCP when unset).
An app with the db stack opens its database at startup, so its container joins this checkout's
compose network (`<CHECKOUT_ID>_default`, where the `db` service is) with the devcontainer's
DATABASE_URL; without the db stack it runs alone, as before.
"""

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

from devkit_core.facts import DkError, Facts, Layout

# Images a checkout builds outside the devcontainer CLI carry this label, valued with the
# checkout's path, so `make clean` (tools/dev.py) finds them.
CHECKOUT_LABEL: Final = "template-core.checkout"
TIMEOUT_S: Final = 60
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
    """A docker runner in ``cwd`` that fails loudly and returns stdout."""

    def docker(*args: str) -> str:
        result = subprocess.run(
            ["docker", *args],
            stdin=subprocess.DEVNULL,  # else docker eats the caller's stdin (devcontainer exec)
            capture_output=True,
            text=True,
            cwd=cwd,
            check=False,
        )
        if result.returncode != 0:
            msg = f"docker {args[0]} failed ({result.returncode}):\n{result.stdout}{result.stderr}"
            raise SmokeError(msg)
        return result.stdout.strip()

    return docker


def health(docker: Docker, container: str) -> str:
    """The container's HEALTHCHECK status, from `docker inspect`."""
    (state,) = json.loads(docker("inspect", container))
    return str(state["State"]["Health"]["Status"])


def wait_until_healthy(
    docker: Docker, container: str, sleep: Callable[[float], None] = time.sleep
) -> None:
    """Wait for the image's own HEALTHCHECK (GET /healthz) to report healthy.

    Raises:
        SmokeError: it turned unhealthy, or did not get healthy in time.
    """
    deadline = time.monotonic() + TIMEOUT_S
    while (status := health(docker, container)) != "healthy":
        if status == "unhealthy" or time.monotonic() > deadline:
            msg = f"container is {status}:\n{docker('logs', container)}"
            raise SmokeError(msg)
        sleep(1)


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
    run("build", "--target", "prod", "--label", label, "--tag", tag, ".")
    container = run("run", "--detach", *joins, tag)
    try:
        wait_until_healthy(run, container)
        print("healthz: healthy")
        if "mcp" in facts.strings("interfaces", ("mcp",)):
            probe_mcp(run, container)
    finally:
        run("rm", "--force", container)
    return 0
