"""Scan top-level C++ function definitions for automatic pybind11 export."""

from __future__ import annotations

import re
from dataclasses import dataclass

_CONTROL_KEYWORDS = frozenset(
    {
        "if",
        "for",
        "while",
        "switch",
        "catch",
        "return",
        "sizeof",
        "alignof",
        "decltype",
        "static_assert",
    }
)
_SKIP_PREFIXES = (
    "class ",
    "struct ",
    "enum ",
    "union ",
    "template",
    "typedef ",
    "using ",
    "extern ",
    "static_assert",
)
_TYPE_KEYWORDS = frozenset(
    {
        "void",
        "bool",
        "char",
        "short",
        "int",
        "long",
        "float",
        "double",
        "signed",
        "unsigned",
        "const",
        "volatile",
        "struct",
        "class",
        "enum",
        "wchar_t",
    }
)
_NAMESPACE_RE = re.compile(r"^(?:inline\s+)?namespace\s+([A-Za-z_]\w*(?:::\w+)*)\s*$")
_HEADER_RE = re.compile(r"^(?P<ret>.*?)(?P<name>[A-Za-z_]\w*)\s*\((?P<params>.*)\)$", re.DOTALL)
_SPECIFIER_RE = re.compile(r"^(?:static|inline|constexpr)\s+")


@dataclass(frozen=True)
class Param:
    """A parsed C++ parameter; ``offset`` points at its type in the block."""

    type: str
    name: str | None
    offset: int
    default: str | None = None


@dataclass(frozen=True)
class FunctionDecl:
    """A top-level (or namespace-qualified) C++ function definition."""

    name: str
    qualified_name: str
    return_type: str
    return_offset: int
    params: tuple[Param, ...]
    offset: int


def scan_functions(code: str) -> list[FunctionDecl]:
    """Return function definitions found at namespace/top level in ``code``.

    Comments, string literals, preprocessor directives, classes, structs,
    templates and control-flow blocks are skipped. Offsets refer to positions
    in the original ``code`` so diagnostics can be mapped back to the source.
    """
    masked = _mask_noncode(code)
    decls: list[FunctionDecl] = []
    _scan_range(masked, 0, len(masked), "", decls)
    return decls


def _mask_noncode(code: str) -> str:
    """Replace comments, literals and preprocessor lines with spaces.

    The returned string has the same length as ``code``; newlines are kept so
    offsets and line numbers stay valid.
    """
    chars = list(code)
    length = len(code)
    index = 0
    at_line_start = True

    while index < length:
        char = code[index]

        if char == "\n":
            at_line_start = True
            index += 1
            continue
        if at_line_start and char in " \t":
            index += 1
            continue

        if at_line_start and char == "#":
            while index < length:
                current = code[index]
                if current == "\\" and index + 1 < length and code[index + 1] == "\n":
                    chars[index] = " "
                    index += 2
                    continue
                if current == "\n":
                    break
                chars[index] = " "
                index += 1
            at_line_start = True
            continue

        at_line_start = False

        if char == "/" and index + 1 < length and code[index + 1] == "/":
            while index < length and code[index] != "\n":
                chars[index] = " "
                index += 1
            continue

        if char == "/" and index + 1 < length and code[index + 1] == "*":
            chars[index] = " "
            chars[index + 1] = " "
            index += 2
            while index < length:
                if code[index] == "*" and index + 1 < length and code[index + 1] == "/":
                    chars[index] = " "
                    chars[index + 1] = " "
                    index += 2
                    break
                if code[index] != "\n":
                    chars[index] = " "
                index += 1
            continue

        if char in {'"', "'"}:
            quote = char
            chars[index] = " "
            index += 1
            while index < length:
                current = code[index]
                if current == "\\" and index + 1 < length:
                    chars[index] = " "
                    if code[index + 1] != "\n":
                        chars[index + 1] = " "
                    index += 2
                    continue
                if current == quote:
                    chars[index] = " "
                    index += 1
                    break
                if current != "\n":
                    chars[index] = " "
                index += 1
            continue

        index += 1

    return "".join(chars)


def _scan_range(masked: str, start: int, end: int, prefix: str, decls: list[FunctionDecl]) -> None:
    segment_start = start
    index = start
    while index < end:
        char = masked[index]
        if char == "{":
            close = _find_closing_brace(masked, index, end)
            header = masked[segment_start:index]
            namespace = _NAMESPACE_RE.match(header.strip())
            if namespace is not None:
                if close != -1:
                    nested = f"{prefix}{namespace.group(1)}::"
                    _scan_range(masked, index + 1, close, nested, decls)
            elif header.strip():
                decl = _parse_header(header, segment_start, prefix)
                if decl is not None:
                    decls.append(decl)
            if close == -1:
                break
            index = close + 1
            segment_start = index
            continue
        if char in {";", "}"}:
            segment_start = index + 1
        index += 1


def _find_closing_brace(masked: str, open_index: int, end: int) -> int:
    depth = 0
    for index in range(open_index, end):
        char = masked[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _parse_header(header: str, segment_start: int, prefix: str) -> FunctionDecl | None:
    raw = header
    stripped = raw.strip()
    if (
        not stripped
        or "(" not in stripped
        or stripped.startswith(_SKIP_PREFIXES)
        or re.search(r"\boperator\b", stripped)
    ):
        return None

    match = _HEADER_RE.match(stripped)
    if match is None:
        return None

    name = match.group("name")
    if name in _CONTROL_KEYWORDS or name == "main" or name.startswith("_hywpy"):
        return None

    return_type = match.group("ret").strip()
    if not return_type:
        return None

    header_abs = segment_start + len(raw) - len(raw.lstrip())
    return_offset = header_abs + match.start("ret")
    return_offset += len(match.group("ret")) - len(match.group("ret").lstrip())
    specifier = _SPECIFIER_RE.match(return_type)
    while specifier is not None:
        return_offset += specifier.end()
        return_type = return_type[specifier.end() :].strip()
        specifier = _SPECIFIER_RE.match(return_type)

    params_abs = header_abs + match.start("params")
    params: list[Param] = []
    for part_text, part_offset in _split_params(match.group("params")):
        param = _parse_param(part_text, part_offset, params_abs)
        if param is not None:
            params.append(param)
    if (
        len(params) == 1
        and params[0].type == "void"
        and params[0].name is None
        and params[0].default is None
    ):
        params = []

    return FunctionDecl(
        name=name,
        qualified_name=f"{prefix}{name}",
        return_type=return_type,
        return_offset=return_offset,
        params=tuple(params),
        offset=header_abs + match.start("name"),
    )


def _split_params(text: str) -> list[tuple[str, int]]:
    if not text.strip():
        return []
    parts: list[tuple[str, int]] = []
    angle = paren = bracket = 0
    start = 0
    for index, char in enumerate(text):
        if char == "<":
            angle += 1
        elif char == ">" and angle > 0:
            angle -= 1
        elif char == "(":
            paren += 1
        elif char == ")" and paren > 0:
            paren -= 1
        elif char == "[":
            bracket += 1
        elif char == "]" and bracket > 0:
            bracket -= 1
        elif char == "," and angle == 0 and paren == 0 and bracket == 0:
            parts.append((text[start:index], start))
            start = index + 1
    parts.append((text[start:], start))
    return parts


def _parse_param(part_text: str, part_offset: int, params_abs: int) -> Param | None:
    leading = len(part_text) - len(part_text.lstrip())
    text = part_text.strip()
    if not text:
        return None
    offset = params_abs + part_offset + leading

    default: str | None = None
    equals = _find_top_level(text, "=")
    if equals != -1:
        default = text[equals + 1 :].strip() or None
        text = text[:equals].rstrip()

    name: str | None = None
    match = re.search(r"\s+([A-Za-z_]\w*)$", text)
    if match is not None and match.group(1) not in _TYPE_KEYWORDS:
        name = match.group(1)
        type_text = text[: match.start()].rstrip()
    else:
        type_text = text
    return Param(type=type_text, name=name, offset=offset, default=default)


def _find_top_level(text: str, target: str) -> int:
    angle = paren = bracket = 0
    for index, char in enumerate(text):
        if char == "<":
            angle += 1
        elif char == ">" and angle > 0:
            angle -= 1
        elif char == "(":
            paren += 1
        elif char == ")" and paren > 0:
            paren -= 1
        elif char == "[":
            bracket += 1
        elif char == "]" and bracket > 0:
            bracket -= 1
        elif char == target and angle == 0 and paren == 0 and bracket == 0:
            return index
    return -1
