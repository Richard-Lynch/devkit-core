"""`dk help MAKEFILE...`: list the make targets documented with `## `.

`make help` calls it with $(MAKEFILE_LIST); each documented target prints once, in file order,
under a usage line naming the variables those targets' recipes read (`$(NAME)`, `$(value NAME)`),
so the list follows the Makefiles instead of going stale.
"""

import re
from pathlib import Path

TARGET = re.compile(r"^([a-z][a-z0-9-]*(?: [a-z][a-z0-9-]*)*):.*?## (.+)$")
# Deprecated (v0.1.0's fixed usage line): `usage()` derives it from the Makefiles now.
USAGE = "make <target> [ARGS=... PYTHON=... VERSION=... ALIAS=... NAME=... DESCRIPTION=...]"
# $(VAR), ${VAR} or $(value VAR); not $$(...), which is the shell's
REFERENCE = re.compile(r"(?<!\$)\$[({](?:value )?([A-Z][A-Z0-9_]*)[)}]")
ASSIGNED = re.compile(r"^(?:override |export )?([A-Z][A-Z0-9_]*)\s*(?::{1,3}=|\?=|\+=|!=|=)")
# make's own variables, and the environment the bridge sets: not for the caller to pass
BUILTIN = frozenset(
    {
        "CURDIR",
        "IN_DEVCONTAINER",
        "MAKE",
        "MAKECMDGOALS",
        "MAKEFILE_LIST",
        "MAKEFLAGS",
        "MAKELEVEL",
        "SHELL",
    }
)


def targets(files: list[Path]) -> list[tuple[str, str]]:
    """``(target, description)`` for every documented target, in order, first definition wins."""
    found: dict[str, str] = {}
    for name in files:
        for line in name.read_text().splitlines():
            if match := TARGET.match(line):
                for target in match.group(1).split():
                    found.setdefault(target, match.group(2))
    return list(found.items())


def variables(files: list[Path]) -> list[str]:
    """Variables the documented targets' recipes read, in first-use order.

    Variables the Makefiles assign themselves (HOST_TARGETS, Q...) and make's own are left out:
    what remains is what a caller passes, as in `make test ARGS="-k x"`.
    """
    used: dict[str, None] = {}
    assigned: set[str] = set()
    for name in files:
        documented = False
        for line in name.read_text().splitlines():
            if line.startswith("\t"):
                if documented:
                    used.update(dict.fromkeys(REFERENCE.findall(line)))
            elif match := ASSIGNED.match(line):
                assigned.add(match.group(1))
                documented = False
            elif line.strip() and not line.lstrip().startswith("#"):
                documented = TARGET.match(line) is not None
    return [var for var in used if var not in assigned and var not in BUILTIN]


def usage(files: list[Path]) -> str:
    passed = " ".join(f"{var}=..." for var in variables(files))
    return f"make <target> [{passed}]" if passed else "make <target>"


def main(files: list[Path]) -> int:
    listed = targets(files)
    print(f"{usage(files)}\n")
    width = max((len(target) for target, _ in listed), default=0)
    for target, description in listed:
        print(f"  {target:<{width}}  {description}")
    return 0
