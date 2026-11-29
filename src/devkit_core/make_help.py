"""`dk help MAKEFILE...`: list the make targets documented with `## ` comments.

`make help` calls it with $(MAKEFILE_LIST); each documented target prints once, in file order.
"""

import re
from pathlib import Path

TARGET = re.compile(r"^([a-z][a-z0-9-]*(?: [a-z][a-z0-9-]*)*):.*?## (.+)$")
USAGE = "make <target> [ARGS=... PYTHON=... VERSION=... ALIAS=... NAME=... DESCRIPTION=...]"


def targets(files: list[Path]) -> list[tuple[str, str]]:
    """``(target, description)`` for every documented target, in order, first definition wins."""
    found: dict[str, str] = {}
    for name in files:
        for line in name.read_text().splitlines():
            if match := TARGET.match(line):
                for target in match.group(1).split():
                    found.setdefault(target, match.group(2))
    return list(found.items())


def main(files: list[Path]) -> int:
    listed = targets(files)
    print(f"{USAGE}\n")
    width = max((len(target) for target, _ in listed), default=0)
    for target, description in listed:
        print(f"  {target:<{width}}  {description}")
    return 0
