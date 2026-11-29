"""The doc schemas dk ships, and a small stdlib JSON Schema (2020-12) validator for them.

The validator covers the keywords the shipped schemas use (``KEYWORDS``); a test keeps the two in
step, and CI cross-checks the same schemas with check-jsonschema, so dk and a full validator agree.
"""

import json
import math
import re
from importlib import resources

from devkit_core.facts import DkError

KINDS = ("repo", "purpose", "module")
DOCS = {"repo": "REPO.md", "purpose": "PURPOSE.md", "module": "MODULE.md"}
KEYWORDS = frozenset(
    {
        "$schema",
        "$id",
        "title",
        "description",
        "type",
        "enum",
        "const",
        "pattern",
        "minLength",
        "required",
        "properties",
        "additionalProperties",
        "items",
        "minItems",
        "uniqueItems",
    }
)

type Json = str | bool | int | float | list[Json] | dict[str, Json] | None
type Schema = dict[str, Json]


def text(kind: str) -> str:
    """The schema for ``kind`` (repo, purpose or module) as shipped.

    Raises:
        DkError: ``kind`` is not one of them.
    """
    if kind not in KINDS:
        msg = f"no schema {kind!r}; choose one of {', '.join(KINDS)}"
        raise DkError(msg)
    return resources.files("devkit_core").joinpath("schemas", f"{kind}.schema.json").read_text()


def load(kind: str) -> Schema:
    loaded = json.loads(text(kind))
    if not isinstance(loaded, dict):  # pragma: no cover - the shipped files are objects
        msg = f"schema {kind} is not a JSON object"
        raise DkError(msg)
    return loaded


def same(value: object) -> str:
    """A key under which JSON-equal values (and only those) collide: ``1 == 1.0``, ``1 != true``."""
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        value = int(value)
    return json.dumps(value, sort_keys=True)


def type_of(value: object) -> set[str]:
    """The JSON Schema type names ``value`` satisfies."""
    found: set[str] = set()
    if value is None:
        found.add("null")
    elif isinstance(value, bool):
        found.add("boolean")
    elif isinstance(value, int):
        found |= {"integer", "number"}
    elif isinstance(value, float):
        found |= {"number", "integer"} if value.is_integer() else {"number"}
    elif isinstance(value, str):
        found.add("string")
    elif isinstance(value, list):
        found.add("array")
    else:
        found.add("object")
    return found


def show(path: str) -> str:
    return path or "(top level)"


def check_scalar(schema: Schema, value: object, path: str) -> list[str]:
    """``type``, ``enum``, ``const``, ``pattern`` and ``minLength``."""
    errors: list[str] = []
    wanted = schema.get("type")
    if isinstance(wanted, str) and wanted not in type_of(value):
        errors.append(f"{show(path)}: expected {wanted}, got {json.dumps(value)}")
        return errors
    enum = schema.get("enum")
    if isinstance(enum, list) and same(value) not in {same(item) for item in enum}:
        allowed = ", ".join(json.dumps(item) for item in enum)
        errors.append(f"{show(path)}: {json.dumps(value)} is not one of {allowed}")
    if "const" in schema and same(value) != same(schema["const"]):
        errors.append(f"{show(path)}: must be {json.dumps(schema['const'])}")
    if isinstance(value, str):
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and not re.search(pattern, value):
            errors.append(f"{show(path)}: {json.dumps(value)} does not match {pattern}")
        least = schema.get("minLength")
        if isinstance(least, int) and len(value) < least:
            errors.append(f"{show(path)}: shorter than {least} character(s)")
    return errors


def check_array(schema: Schema, value: list[object], path: str) -> list[str]:
    errors: list[str] = []
    least = schema.get("minItems")
    if isinstance(least, int) and len(value) < least:
        errors.append(f"{show(path)}: fewer than {least} item(s)")
    if schema.get("uniqueItems") is True and len({same(item) for item in value}) != len(value):
        errors.append(f"{show(path)}: items must be unique")
    items = schema.get("items")
    if isinstance(items, dict):
        for index, item in enumerate(value):
            errors += validate(items, item, f"{path}[{index}]")
    return errors


def check_object(schema: Schema, value: dict[str, object], path: str) -> list[str]:
    errors: list[str] = []
    prefix = f"{path}." if path else ""
    required = schema.get("required")
    if isinstance(required, list):
        errors += [
            f"{prefix}{key}: required"
            for key in required
            if isinstance(key, str) and key not in value
        ]
    properties = schema.get("properties")
    properties = properties if isinstance(properties, dict) else {}
    extra = schema.get("additionalProperties", True)
    for key, item in value.items():
        rule = properties.get(key)
        if isinstance(rule, dict):
            errors += validate(rule, item, f"{prefix}{key}")
        elif extra is False:
            known = ", ".join(sorted(properties))
            errors.append(f"{prefix}{key}: not allowed (known keys: {known})")
        elif isinstance(extra, dict):
            errors += validate(extra, item, f"{prefix}{key}")
    return errors


def validate(schema: Schema, value: object, path: str = "") -> list[str]:
    """Every way ``value`` breaks ``schema``, as ``path: why`` lines (empty when valid)."""
    errors = check_scalar(schema, value, path)
    if errors and "type" in schema and schema["type"] not in type_of(value):
        return errors
    if isinstance(value, list):
        errors += check_array(schema, value, path)
    elif isinstance(value, dict):
        errors += check_object(schema, value, path)
    return errors
