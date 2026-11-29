"""The flat frontmatter subset: what it accepts, what it rejects (with file:line), round trips."""

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from devkit_core import frontmatter
from devkit_core.frontmatter import FrontmatterError

DOC = """\
---
# a comment
name: hello
summary: 'Says hello: politely'
committed: false
count: 3
depends_on: [a, b]   # trailing comment
empty: []
---
# Body

Text, with --- inside.
"""


def test_parses_the_subset() -> None:
    document = frontmatter.parse(DOC, "MODULE.md")
    assert document.fields == {
        "name": "hello",
        "summary": "Says hello: politely",
        "committed": False,
        "count": 3,
        "depends_on": ["a", "b"],
        "empty": [],
    }
    assert document.body == "# Body\n\nText, with --- inside.\n"


@pytest.mark.parametrize(
    ("plain", "expected"),
    [
        ("null", None),
        ("~", None),
        ("True", True),
        ("FALSE", False),
        ("0o17", 15),
        ("0x1F", 31),
        ("+12", 12),
        ("1.5", 1.5),
        ("1e3", 1000.0),
        ("yes", "yes"),  # YAML 1.2: a string (1.1 said bool)
        ("-x", "-x"),
        ("a:b", "a:b"),
        ("C#", "C#"),
    ],
)
def test_plain_scalars_resolve_as_yaml_core_schema(plain: str, expected: object) -> None:
    assert frontmatter.parse(f"---\nk: {plain}\n---\n", "f").fields["k"] == expected


def test_infinity_and_nan() -> None:
    fields = frontmatter.parse("---\na: .inf\nb: -.Inf\nc: .nan\n---\n", "f").fields
    assert fields["a"] == math.inf
    assert fields["b"] == -math.inf
    assert isinstance(fields["c"], float)
    assert math.isnan(fields["c"])


@pytest.mark.parametrize(
    ("quoted", "expected"),
    [
        ("'it''s'", "it's"),
        ('"tab\\there"', "tab\there"),
        ('"\\x41\\u00e9\\U0001F600"', "A\u00e9\U0001f600"),
        ('"say \\"hi\\""', 'say "hi"'),
        ("''", ""),
    ],
)
def test_quoted_scalars(quoted: str, expected: str) -> None:
    assert frontmatter.parse(f"---\nk: {quoted}\n---\n", "f").fields["k"] == expected


@pytest.mark.parametrize(
    ("block", "line", "why"),
    [
        ("name: a\nnested:\n  x: 1\n", 3, "nested has no value"),
        ("list:\n- a\n", 2, "list has no value"),
        ("Name: a\n", 2, "not 'key: value'"),
        ("  name: a\n", 2, "not 'key: value'"),
        ("name: a\nname: b\n", 3, "duplicate key 'name'"),
        ("name: [a, b\n", 2, "must close with ]"),
        ("name: [a, [b]]\n", 2, "nested collections"),
        ("name: {a: 1}\n", 2, "nested collections"),
        ("name: a: b\n", 2, "reads as a mapping in YAML; quote it"),
        ("name: a:\n", 2, "reads as a mapping in YAML; quote it"),
        ("name: &anchor x\n", 2, "starts with a YAML indicator; quote it"),
        ("name: - x\n", 2, "starts with a YAML indicator; quote it"),
        ("name: 'open\n", 2, "unclosed ' quote"),
        ('name: "open\n', 2, 'unclosed " quote'),
        ('name: "\\q"\n', 2, "unknown escape \\q"),
        ('name: "\\uD800"\n', 2, "is not a character"),
        ("name: 'a' b\n", 2, "unexpected 'b' after the value"),
        ("name: [a,, b]\n", 2, "empty value"),
        ("name:    # only a comment\n", 2, "name has no value"),
        ("name: x:\ty\n", 2, "reads as a mapping"),
    ],
    ids=lambda v: str(v)[:24],
)
def test_near_misses_fail_with_file_and_line(block: str, line: int, why: str) -> None:
    with pytest.raises(FrontmatterError, match=f"^docs/PURPOSE.md:{line}: ") as raised:
        frontmatter.parse(f"---\n{block}---\n", "docs/PURPOSE.md")
    assert why in str(raised.value)


@pytest.mark.parametrize(
    "text", ["no frontmatter\n", "---\nname: a\n", " ---\nname: a\n---\n", "\n---\na: b\n---\n"]
)
def test_frontmatter_must_open_the_file_and_close(text: str) -> None:
    with pytest.raises(FrontmatterError, match=r"^f:1: no frontmatter"):
        frontmatter.parse(text, "f")


def test_line_separators_are_content_not_line_breaks() -> None:
    text = "---\nk: 'a\u2028b'\n---\n"
    assert frontmatter.parse(text, "f").fields["k"] == "a\u2028b"


keys = st.from_regex(r"[a-z][a-z0-9_]{0,10}", fullmatch=True)
text = st.text(st.characters(blacklist_categories=["Cs"], blacklist_characters="\n\r"), max_size=20)
scalars = (
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False)
    | text
    | st.sampled_from(["true", "null", "1.5", "- x", "a: b", " pad ", "x #y", "[a]", "'", '"'])
)
fields = st.dictionaries(keys, scalars | st.lists(scalars, max_size=4), max_size=6)


@given(fields)
def test_render_then_parse_round_trips(original: frontmatter.Fields) -> None:
    rendered = frontmatter.render(original) + "body\n"
    document = frontmatter.parse(rendered, "f")
    assert document.fields == original
    assert document.body == "body\n"


@given(fields, keys, st.lists(st.from_regex(r"[a-z][a-z0-9_]{0,8}", fullmatch=True), max_size=4))
def test_set_field_changes_only_that_key(
    original: frontmatter.Fields, key: str, value: list[str]
) -> None:
    text = "---\n# keep me\n" + frontmatter.render(original).removeprefix("---\n") + "body\n"
    updated = frontmatter.set_field(text, key, [*value], "f")
    document = frontmatter.parse(updated, "f")
    assert document.fields == {**original, key: value}
    assert document.body == "body\n"
    assert "# keep me" in updated
    assert frontmatter.set_field(updated, key, [*value], "f") == updated
