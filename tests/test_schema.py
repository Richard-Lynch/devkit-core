"""The shipped schemas and dk's validator, cross-checked with check-jsonschema."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from devkit_core import frontmatter, schema
from devkit_core.facts import DkError

VALID = {
    "repo": (
        "name: demo-proj\nsummary: A demo.\nowner: '@me'\nstacks: [python, web-next]\n"
        "entrypoints: [make]\n"
    ),
    "purpose": "name: docs\npurpose: Docs.\nowner: project\ncommitted: true\ncontents: [guides]\n",
    "module": (
        "name: hello\nsummary: Says hello.\nowner: template\nstatus: example\n"
        "depends_on: []\ninterfaces: [rest, mcp]\n"
    ),
}
# (kind, the valid block with one line replaced or added, what dk says)
INVALID = [
    ("repo", ("name: demo-proj", "name: Demo"), "does not match"),
    ("repo", ("stacks: [python, web-next]", "stacks: [python, python]"), "items must be unique"),
    ("repo", ("stacks: [python, web-next]", "stacks: [web-]"), "does not match"),
    ("repo", ("stacks: [python, web-next]", "stacks: [Web]"), "does not match"),
    ("repo", ("summary: A demo.", "summary: ''"), "shorter than 1"),
    ("repo", ("entrypoints: [make]", "entrypoints: make"), "expected array"),
    ("purpose", ("committed: true", "committed: 'true'"), "expected boolean"),
    ("purpose", ("committed: true", "committed: 1"), "expected boolean"),
    ("purpose", ("owner: project", "owner: someone"), "is not one of"),
    ("purpose", ("contents: [guides]", ""), "contents: required"),
    ("module", ("name: hello", "name: 1hello"), "does not match"),
    ("module", ("name: hello", "name: 12"), "expected string"),
    ("module", ("status: example", "status: stable"), "is not one of"),
    ("module", ("interfaces: [rest, mcp]", "interfaces: [rest, grpc]"), "interfaces[1]"),
    ("module", ("depends_on: []", "depends_on: [common, common]"), "items must be unique"),
    ("module", ("depends_on: []", "depends_on: [Engine]"), "depends_on[0]"),
    ("module", ("depends_on: []", "depends_on: []\nextra: x"), "extra: not allowed"),
]


def fields(block: str) -> dict[str, object]:
    return dict(frontmatter.parse(f"---\n{block}---\n", "f").fields)


def invalid_block(kind: str, change: tuple[str, str]) -> str:
    old, new = change
    assert old in VALID[kind]
    return VALID[kind].replace(old + "\n", f"{new}\n" if new else "")


@pytest.mark.parametrize("kind", schema.KINDS)
def test_valid_docs_pass(kind: str) -> None:
    assert schema.validate(schema.load(kind), fields(VALID[kind])) == []


@pytest.mark.parametrize(("kind", "change", "why"), INVALID, ids=[c[1][1] for c in INVALID])
def test_near_misses_fail_and_say_where(kind: str, change: tuple[str, str], why: str) -> None:
    problems = schema.validate(schema.load(kind), fields(invalid_block(kind, change)))
    assert any(why in problem for problem in problems), problems


def keywords(node: object) -> set[str]:
    if isinstance(node, dict):
        found = {key for key in node if key != "properties"}
        for key, value in node.items():
            children = (
                value.values() if key == "properties" and isinstance(value, dict) else [value]
            )
            for child in children:
                found |= keywords(child)
        return found
    if isinstance(node, list):
        return set().union(*(keywords(item) for item in node)) if node else set()
    return set()


@pytest.mark.parametrize("kind", schema.KINDS)
def test_the_validator_supports_every_keyword_the_schemas_use(kind: str) -> None:
    assert keywords(schema.load(kind)) <= schema.KEYWORDS


def test_unknown_kind() -> None:
    with pytest.raises(DkError, match="no schema 'nope'; choose one of repo, purpose, module"):
        schema.text("nope")


@pytest.mark.parametrize(
    ("value", "rule", "ok"),
    [
        (1, {"type": "integer"}, True),
        (1.0, {"type": "integer"}, True),
        (1.5, {"type": "integer"}, False),
        (True, {"type": "integer"}, False),
        (None, {"type": "null"}, True),
        ({}, {"type": "object"}, True),
        (2, {"type": "number"}, True),
        (1, {"enum": [True]}, False),
        (1, {"enum": [1.0]}, True),
        ("x", {"const": "x"}, True),
        ("y", {"const": "x"}, False),
        ([], {"type": "array", "minItems": 1}, False),
        ([1, 1.0], {"uniqueItems": True}, False),
        ({"a": 1}, {"additionalProperties": {"type": "string"}}, False),
        ({"a": "x"}, {"additionalProperties": {"type": "string"}}, True),
    ],
)
def test_validator_keywords(value: object, rule: schema.Schema, ok: bool) -> None:
    assert (schema.validate(rule, value) == []) is ok


def check_jsonschema() -> str:
    found = shutil.which("check-jsonschema", path=str(Path(sys.executable).parent))
    assert found, "check-jsonschema is a dev dependency"
    return found


def agrees(tmp_path: Path, kind: str, block: str) -> bool:
    """check-jsonschema's verdict on the frontmatter block, read by its own YAML parser."""
    schema_file = tmp_path / f"{kind}.schema.json"
    schema_file.write_text(schema.text(kind))
    instance = tmp_path / "instance.yaml"
    instance.write_text(block)
    result = subprocess.run(
        [check_jsonschema(), "--schemafile", str(schema_file), str(instance)],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


@pytest.mark.parametrize(
    ("kind", "block"),
    [
        *[(kind, VALID[kind]) for kind in schema.KINDS],
        *[(kind, invalid_block(kind, change)) for kind, change, _ in INVALID],
        ("module", VALID["module"].replace("summary: Says hello.", "summary: 1.0")),
        ("module", VALID["module"].replace("summary: Says hello.", "summary: null")),
        ("module", VALID["module"].replace("summary: Says hello.", "summary: yes")),
        ("module", VALID["module"].replace("summary: Says hello.", "summary: 0x1F")),
        ("purpose", VALID["purpose"].replace("committed: true", "committed: False")),
    ],
)
def test_dk_and_check_jsonschema_agree(tmp_path: Path, kind: str, block: str) -> None:
    mine = schema.validate(schema.load(kind), fields(block)) == []
    assert mine is agrees(tmp_path, kind, block)


@pytest.mark.parametrize("kind", schema.KINDS)
def test_the_schemas_are_valid_2020_12(kind: str) -> None:
    loaded = schema.load(kind)
    assert loaded["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    path = Path(str(schema.resources.files("devkit_core") / "schemas" / f"{kind}.schema.json"))
    result = subprocess.run(
        [check_jsonschema(), "--check-metaschema", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(path.read_text()) == loaded
