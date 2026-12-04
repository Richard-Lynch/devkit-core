"""Frontmatter: a `---` YAML block restricted to a flat subset that dk parses with the stdlib.

The subset is one `key: value` per line, where the value is a scalar or a one-line flow list
(`key: [a, b]`); blank lines and `#` comments are allowed. Anything else (nesting, block lists,
multi-line strings, anchors, duplicate keys) is rejected with the file and line. Scalars resolve as
YAML 1.2's core schema does (what check-jsonschema sees): `true`/`false` are bools, `null`/`~` is
null, numbers are numbers, and everything else is a string. A plain scalar YAML would read
differently (`a: b`, `[x`, `&anchor`) must be quoted, and dk says so.
"""

import json
import math
import re
from dataclasses import dataclass
from typing import NoReturn

type Value = str | bool | int | float | None
type Field = Value | list[Value]
type Fields = dict[str, Field]

OPEN = "---\n"
BLOCK = re.compile(r"\A---\n(.*?)^---[ \t]*(?:\n|\Z)", re.DOTALL | re.MULTILINE)
KEY = re.compile(r"^([a-z][a-z0-9_]*):(?:[ \t]+(.*)|[ \t]*)$")
NULL = re.compile(r"null|Null|NULL|~")
BOOL = {"true": True, "True": True, "TRUE": True, "false": False, "False": False, "FALSE": False}
INT = re.compile(r"[-+]?[0-9]+")
OCT = re.compile(r"0o[0-7]+")
HEX = re.compile(r"0x[0-9a-fA-F]+")
FLOAT = re.compile(r"[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?")
INF = re.compile(r"[-+]?\.(inf|Inf|INF)")
NAN = re.compile(r"\.(nan|NaN|NAN)")
# A plain scalar may not start with an indicator, nor contain ': ' or ' #' (YAML 1.2, 7.3.3).
INDICATORS = frozenset("-?:,[]{}#&*!|>'\"%@`")
FLOW_INDICATORS = frozenset(",[]{}")
ESCAPES = {
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "t": "\t",
    "\t": "\t",
    "n": "\n",
    "v": "\v",
    "f": "\f",
    "r": "\r",
    "e": "\x1b",
    " ": " ",
    '"': '"',
    "/": "/",
    "\\": "\\",
    "N": "\x85",
    "_": "\xa0",
    "L": chr(0x2028),
    "P": chr(0x2029),
}
HEX_ESCAPES = {"x": 2, "u": 4, "U": 8}
MAX_CODE_POINT = 0x10FFFF
BYTE_ESCAPE_END = 0x100  # \xXX
SHORT_ESCAPE_END = 0x10000  # \uXXXX, then \UXXXXXXXX
SURROGATES = range(0xD800, 0xE000)


class FrontmatterError(Exception):
    """The frontmatter is missing or outside the flat subset; the message has file:line."""


@dataclass(frozen=True)
class Document:
    """A frontmatter document: its fields, the text after the closing `---`, and the raw block."""

    fields: Fields
    body: str
    block: str


class _Line:
    """A cursor over one frontmatter value, for error messages that name the line."""

    def __init__(self, text: str, where: str) -> None:
        self.text, self.at, self.where = text, 0, where

    def fail(self, why: str) -> NoReturn:
        msg = f"{self.where}: {why}"
        raise FrontmatterError(msg)

    def peek(self) -> str:
        return self.text[self.at : self.at + 1]

    def skip_spaces(self) -> None:
        while self.peek() in {" ", "\t"} and self.peek():
            self.at += 1

    def end(self) -> None:
        """Only spaces and a comment may follow the value."""
        self.skip_spaces()
        rest = self.text[self.at :]
        if rest and not rest.startswith("#"):
            why = f"unexpected {rest!r} after the value"
            self.fail(why)

    def single(self) -> str:
        self.at += 1
        out: list[str] = []
        while True:
            char = self.peek()
            if not char:
                self.fail("unclosed ' quote (frontmatter values are one line)")
            self.at += 1
            if char == "'":
                if self.peek() != "'":
                    return "".join(out)
                self.at += 1
            out.append(char)

    def double(self) -> str:
        self.at += 1
        out: list[str] = []
        while True:
            char = self.peek()
            if not char:
                self.fail('unclosed " quote (frontmatter values are one line)')
            self.at += 1
            if char == '"':
                return "".join(out)
            out.append(self.escape() if char == "\\" else char)

    def escape(self) -> str:
        code = self.peek()
        self.at += 1
        if code in ESCAPES:
            return ESCAPES[code]
        width = HEX_ESCAPES.get(code)
        digits = self.text[self.at : self.at + width] if width else ""
        if not width or not re.fullmatch(r"[0-9a-fA-F]+", digits) or len(digits) != width:
            self.fail(f"unknown escape \\{code} in a double-quoted value")
        self.at += width
        point = int(digits, 16)
        if point > MAX_CODE_POINT or point in SURROGATES:
            self.fail(f"escape \\{code}{digits} is not a character")
        return chr(point)

    def plain(self, *, in_list: bool) -> Value:
        start = self.at
        stops = FLOW_INDICATORS if in_list else frozenset()
        while (char := self.peek()) and char not in stops:
            if char == "#" and self.text[self.at - 1 : self.at] in {" ", "\t"}:
                break
            self.at += 1
        raw = self.text[start : self.at].rstrip(" \t")
        self.at = start + len(raw)
        if not raw:
            self.fail("empty value; write '' for an empty string, or remove the key")
        first, second = raw[0], raw[1:2]
        if first in INDICATORS and not (first in "-?:" and second not in {"", " ", "\t"}):
            self.fail(f"{raw!r} starts with a YAML indicator; quote it")
        if ": " in raw or ":\t" in raw or raw.endswith(":"):
            self.fail(f"{raw!r} reads as a mapping in YAML; quote it")
        return resolve(raw)

    def value(self, *, in_list: bool = False) -> Value:
        char = self.peek()
        if char == "'":
            return self.single()
        if char == '"':
            return self.double()
        if char in {"[", "{"}:
            self.fail("nested collections are not in the frontmatter subset")
        return self.plain(in_list=in_list)

    def flow_list(self) -> list[Value]:
        self.at += 1
        items: list[Value] = []
        self.skip_spaces()
        if self.peek() == "]":
            self.at += 1
            return items
        while True:
            self.skip_spaces()
            items.append(self.value(in_list=True))
            self.skip_spaces()
            char = self.peek()
            self.at += 1
            if char == "]":
                return items
            if char != ",":
                self.fail("a flow list must close with ] on the same line")


def resolve(plain: str) -> Value:
    """A plain scalar as YAML 1.2's core schema reads it."""
    resolved: Value = plain
    if NULL.fullmatch(plain):
        resolved = None
    elif plain in BOOL:
        resolved = BOOL[plain]
    elif INT.fullmatch(plain):
        resolved = int(plain)
    elif OCT.fullmatch(plain) or HEX.fullmatch(plain):
        resolved = int(plain, 0)
    elif FLOAT.fullmatch(plain):
        resolved = float(plain)
    elif INF.fullmatch(plain):
        resolved = -math.inf if plain.startswith("-") else math.inf
    elif NAN.fullmatch(plain):
        resolved = math.nan
    return resolved


def parse_field(text: str, where: str) -> Field:
    """One value: a scalar or a flow list (``where`` is ``file:line`` for errors)."""
    line = _Line(text, where)
    value: Field = line.flow_list() if line.peek() == "[" else line.value()
    line.end()
    return value


def parse(text: str, where: str) -> Document:
    """Split ``text`` into its frontmatter fields and body.

    Raises:
        FrontmatterError: no frontmatter, or a line outside the flat subset (with file:line).
    """
    match = BLOCK.match(text)
    if not match:
        msg = f"{where}:1: no frontmatter: the file must start with a '---' line and close one"
        raise FrontmatterError(msg)
    fields: Fields = {}
    # split, not splitlines: U+2028 and friends are content in YAML, not line breaks
    for number, line in enumerate(match.group(1).split("\n"), 2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key = KEY.match(line)
        if not key:
            msg = (
                f"{where}:{number}: not 'key: value' (frontmatter is a flat YAML subset: "
                "one `key: scalar` or `key: [a, b]` per line, keys like snake_case)"
            )
            raise FrontmatterError(msg)
        name, value = key.group(1), key.group(2) or ""
        if name in fields:
            msg = f"{where}:{number}: duplicate key {name!r}"
            raise FrontmatterError(msg)
        if not value.strip() or value.lstrip().startswith("#"):
            msg = f"{where}:{number}: {name} has no value; block lists and nesting are not allowed"
            raise FrontmatterError(msg)
        fields[name] = parse_field(value, f"{where}:{number}")
    return Document(fields=fields, body=text[match.end() :], block=match.group(1))


def double_quoted(value: str) -> str:
    """A double-quoted scalar with every unprintable character escaped (no raw line breaks)."""
    out = []
    for char in value:
        point = ord(char)
        if char in {'"', "\\"}:
            out.append("\\" + char)
        elif char.isprintable():
            out.append(char)
        elif point < BYTE_ESCAPE_END:
            out.append(f"\\x{point:02x}")
        elif point < SHORT_ESCAPE_END:
            out.append(f"\\u{point:04x}")
        else:
            out.append(f"\\U{point:08x}")
    return '"' + "".join(out) + '"'


def render_value(value: Value) -> str:
    """``value`` as a scalar the parser reads back unchanged."""
    if value is None or isinstance(value, bool | int):
        return json.dumps(value)  # null, true, false, 12
    if isinstance(value, float):
        return json.dumps(value).replace("Infinity", ".inf").replace("NaN", ".nan")
    if not all(char.isprintable() for char in value):
        return double_quoted(value)
    try:
        plain = _Line(value, "").plain(in_list=True) if value == value.strip() else None
    except FrontmatterError:
        plain = None
    return value if plain == value else "'" + value.replace("'", "''") + "'"


def render_field(value: Field) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(render_value(item) for item in value) + "]"
    return render_value(value)


def render(fields: Fields) -> str:
    """A frontmatter block (with its `---` lines) holding ``fields``."""
    lines = "".join(f"{key}: {render_field(value)}\n" for key, value in fields.items())
    return f"{OPEN}{lines}---\n"


def set_field(text: str, key: str, value: Field, where: str) -> str:
    """``text`` with one frontmatter key set: its line rewritten in place (else appended).

    Every other line, comments included, and the body are left byte for byte.
    """
    document = parse(text, where)
    line = f"{key}: {render_field(value)}"
    pattern = re.compile(rf"^{re.escape(key)}:.*$", re.MULTILINE)
    block = document.block
    if key in document.fields:
        block = pattern.sub(lambda _: line, block, count=1)
    else:
        block += f"{line}\n"
    return f"{OPEN}{block}---\n{document.body}"
