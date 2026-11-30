"""`dk help`: the documented make targets, in order, first definition wins."""

from pathlib import Path

import pytest

from devkit_core import make_help
from devkit_core.cli import main


def test_lists_documented_targets_in_order(tmp_path: Path) -> None:
    first = tmp_path / "Makefile"
    first.write_text(
        "check: lint test ## the gate\n"
        "undocumented:\n"
        "lint test: ## lint or test\n"
        "\t@echo '## not a target'\n"
        "Upper: ## not lower-case\n"
    )
    second = tmp_path / "project.mk"
    second.write_text("check: ## redefined: ignored\nseed: ## load data\n")
    assert make_help.targets([first, second]) == [
        ("check", "the gate"),
        ("lint", "lint or test"),
        ("test", "lint or test"),
        ("seed", "load data"),
    ]


def test_prints_aligned(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    makefile = tmp_path / "Makefile"
    makefile.write_text("up: ## start\nrepo-check: ## compare\n")
    assert main(["help", str(makefile)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("make <target>")
    assert out[2:] == ["  up          start", "  repo-check  compare"]


def test_no_documented_targets_prints_only_usage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    makefile = tmp_path / "Makefile"
    makefile.write_text("all:\n")
    assert make_help.main([makefile]) == 0
    assert capsys.readouterr().out == "make <target>\n\n"


BRIDGE = """\
HOST_TARGETS := up down
FORWARD_VARS := ARGS PYTHON VERSION NAME
Q := '
up: ## host: start
\t@python3 tools/dev.py up $(Q)$(HOST_TARGETS)$(Q)
ifneq ($(IN_DEVCONTAINER),1)
$(FORWARD):
\t@python3 tools/dev.py run make $@ $(foreach v,$(FORWARD_VARS),$(v)=$(value $(v)))
else
help: ## list targets
\t@dk help $(MAKEFILE_LIST)
endif
"""
STACK = """\
test: ## pytest; extra args: ARGS="-k x"
\tuv run pytest $(ARGS)
test-on: ## another interpreter: PYTHON=3.13
\t$(if $(PYTHON),,$(error PYTHON is required))
\tUV_PROJECT_ENVIRONMENT=/tmp/venv-$(PYTHON) uv run pytest ${ARGS}
undocumented:
\techo $(SECRET)
module: ## add a module: NAME= [DESCRIPTION=]
\tdk module new "$(value NAME)" --description "$(value DESCRIPTION)"
\t@status=$$(git status); echo $$(STACK_LIKE_SHELL)
add-stack: ## add a stack: STACK=
\tcopier update -d "reseed=[$(STACK)]" $(MAKE)
"""


def test_the_usage_line_names_the_variables_documented_recipes_read(tmp_path: Path) -> None:
    bridge = tmp_path / "bridge.mk"
    bridge.write_text(BRIDGE)
    stack = tmp_path / "stack.mk"
    stack.write_text(STACK)
    assert make_help.variables([bridge, stack]) == [
        "ARGS", "PYTHON", "NAME", "DESCRIPTION", "STACK",
    ]  # fmt: skip
    assert make_help.usage([bridge, stack]) == (
        "make <target> [ARGS=... PYTHON=... NAME=... DESCRIPTION=... STACK=...]"
    )


def test_variables_a_makefile_assigns_are_not_listed(tmp_path: Path) -> None:
    makefile = tmp_path / "Makefile"
    makefile.write_text("ARGS ?= -q\ncheck: ## gate\n\techo $(ARGS) $(VERSION)\n")
    assert make_help.variables([makefile]) == ["VERSION"]


# template-core's own recipes, verbatim (python/stack.mk and the root Makefile): MODULE is read
# only inside `$(if ...)`, NAME only through `$(value ...)` and target-specific exports.
TEMPLATE = """\
module: ## python: add a module: NAME=notes [DESCRIPTION="Search notes."]
\t$(if $(value NAME),,$(error NAME is required, e.g. make module NAME=notes))
\tdk module new "$$MODULE_NAME" $(if $(value DESCRIPTION),--description "$$MODULE_DESCRIPTION")
\tdk docs index
module: export MODULE_NAME := $(value NAME)
module: export MODULE_DESCRIPTION := $(value DESCRIPTION)

deps-sync: ## python: rewrite depends_on from the imports, the only writer of it: [MODULE=notes]
\tdk deps sync $(if $(MODULE),--module $(MODULE))

add-stack: ## add a stack and its seeds (clean tree only): STACK=python
\tpython3 tools/stack.py add $(STACK)
"""


def test_the_header_lists_module_and_stack_from_template_cores_recipes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    makefile = tmp_path / "Makefile"
    makefile.write_text(TEMPLATE)
    assert make_help.main([makefile]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        "make <target> [NAME=... DESCRIPTION=... MODULE=... STACK=...]"
    )
