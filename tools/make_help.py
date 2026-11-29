"""List the make targets documented with `## ` comments (managed by template-python-app).

Called by `make help` with the Makefiles in use; prints each documented target in file order.
"""

import re
import sys
from pathlib import Path

TARGET = re.compile(r"^([a-z][a-z0-9-]*(?: [a-z][a-z0-9-]*)*):.*?## (.+)$")


def targets(files: list[str]) -> list[tuple[str, str]]:
    """``(target, description)`` for every documented target, in order, first definition wins."""
    found: dict[str, str] = {}
    for name in files:
        for line in Path(name).read_text().splitlines():
            if match := TARGET.match(line):
                for target in match.group(1).split():
                    found.setdefault(target, match.group(2))
    return list(found.items())


def main(files: list[str]) -> None:
    listed = targets(files)
    width = max(len(target) for target, _ in listed)
    print("make <target> [ARGS=... PYTHON=... VERSION=... ALIAS=... NAME=... DESCRIPTION=...]\n")
    for target, description in listed:
        print(f"  {target:<{width}}  {description}")


if __name__ == "__main__":
    main(sys.argv[1:])
