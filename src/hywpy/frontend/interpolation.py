"""Compile-time ``$var`` interpolation of host literal variables into embed blocks."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field

from hywpy.errors import HywpyError, SourceSpan
from hywpy.frontend.ast_nodes import EmbedBlock, Module

LiteralValue = bool | int | float | str

_INTERPOLATION_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")
_NOT_LITERAL = object()

_CPP_TYPES = (
    r"unsigned\s+long\s+long|unsigned\s+long|unsigned\s+int|unsigned\s+short|"
    r"long\s+long|long\s+int|long|int|short|double|float|bool|std::string|string"
)
_CPP_DECL_RE = re.compile(
    rf"^[ \t]*(?:(?:static|inline)\s+)?(?:(?:const|constexpr)\s+)*"
    rf"(?P<type>{_CPP_TYPES})[ \t]+(?P<name>[A-Za-z_]\w*)[ \t]*=",
    re.MULTILINE,
)
_UNTYPED_CPP_DECL_RE = re.compile(r"^[ \t]*(?P<name>[A-Za-z_]\w*)[ \t]*=", re.MULTILINE)


_CPP_NUMBER_RE = re.compile(
    r"[+-]?(?:0[xX][0-9A-Fa-f]+|(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)[fFlLuU]*"
)
_CPP_STRING_ESCAPES = {
    "\\": "\\",
    '"': '"',
    "'": "'",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
}


@dataclass(frozen=True)
class HostBindings:
    """Literal values and declared names collected from the host language code."""

    literals: dict[str, LiteralValue] = field(default_factory=dict)
    declared: frozenset[str] = frozenset()


def collect_python_bindings(source: str) -> HostBindings:
    """Collect top-level literal assignments from Python host code.

    Only simple ``NAME = literal`` (and annotated) assignments whose value is
    an int, float, str, bool, or a signed number literal are recorded. Later
    non-literal assignments shadow earlier literal values.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return HostBindings()

    literals: dict[str, LiteralValue] = {}
    declared: set[str] = set()
    for statement in tree.body:
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
            continue
        value_node = statement.value
        if value_node is None:
            continue
        value = _literal_value(value_node)
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        else:
            targets = [statement.target]
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            declared.add(target.id)
            if value is _NOT_LITERAL:
                literals.pop(target.id, None)
            else:
                literals[target.id] = value  # type: ignore[assignment]

    return HostBindings(literals=literals, declared=frozenset(declared))


def _literal_value(node: ast.expr) -> object:
    if isinstance(node, ast.Constant) and type(node.value) in (bool, int, float, str):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        operand = _literal_value(node.operand)
        if isinstance(operand, (int, float)) and not isinstance(operand, bool):
            return -operand if isinstance(node.op, ast.USub) else +operand
    return _NOT_LITERAL


def format_cpp_literal(value: LiteralValue) -> str:
    """Render a Python literal as a C++ expression."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        chars = ['"']
        for char in value:
            if char == "\\":
                chars.append("\\\\")
            elif char == '"':
                chars.append('\\"')
            elif char == "\n":
                chars.append("\\n")
            elif char == "\r":
                chars.append("\\r")
            elif char == "\t":
                chars.append("\\t")
            elif ord(char) < 0x20 or ord(char) == 0x7F:
                chars.append(f"\\{ord(char):03o}")
            else:
                chars.append(char)
        chars.append('"')
        return "".join(chars)
    raise TypeError(f"unsupported literal type: {type(value).__name__}")


def _mask_cpp_noncode(code: str) -> str:
    """Blank C++ comments and string literals while preserving newlines/offsets."""
    chars = list(code)
    length = len(code)
    index = 0
    while index < length:
        char = code[index]
        if char == "/" and index + 1 < length and code[index + 1] == "/":
            while index < length and code[index] != "\n":
                chars[index] = " "
                index += 1
            continue
        if char == "/" and index + 1 < length and code[index + 1] == "*":
            while index < length:
                if code[index] == "*" and index + 1 < length and code[index + 1] == "/":
                    chars[index] = chars[index + 1] = " "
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
                    if code[index] != "\n":
                        chars[index] = " "
                    if code[index + 1] != "\n":
                        chars[index + 1] = " "
                    index += 2
                    continue
                if current == quote:
                    chars[index] = " "
                    index += 1
                    break
                if current == "\n":
                    break
                chars[index] = " "
                index += 1
            continue
        index += 1
    return "".join(chars)


def _parse_cpp_string(code: str, start: int) -> tuple[str, int] | None:
    """Parse a double-quoted C++ string literal starting at ``start``."""
    if start >= len(code) or code[start] != '"':
        return None
    out: list[str] = []
    index = start + 1
    while index < len(code):
        char = code[index]
        if char == '"':
            return "".join(out), index + 1
        if char == "\n":
            return None
        if char == "\\":
            if index + 1 >= len(code):
                return None
            escaped = code[index + 1]
            if escaped in _CPP_STRING_ESCAPES:
                out.append(_CPP_STRING_ESCAPES[escaped])
                index += 2
                continue
            return None
        out.append(char)
        index += 1
    return None


def _cpp_literal_tail_ok(code: str, end: int) -> bool:
    line_rest = code[end:].split("\n", 1)[0].lstrip(" \t\r")
    return line_rest == "" or line_rest.startswith((";", "//", "/*"))


def _parse_cpp_literal(code: str, start: int, type_name: str) -> tuple[LiteralValue, int] | None:
    """Parse a literal initializer whose declaration type is ``type_name``."""
    index = start
    while index < len(code) and code[index] in " \t\r\n":
        index += 1
    normalized = " ".join(type_name.split())
    if normalized == "bool":
        for keyword, value in (("true", True), ("false", False)):
            if code.startswith(keyword, index) and not code[index + len(keyword) :].startswith(
                ("_",) + tuple("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
            ):
                if _cpp_literal_tail_ok(code, index + len(keyword)):
                    return value, index + len(keyword)
        return None
    if normalized in ("std::string", "string"):
        parsed = _parse_cpp_string(code, index)
        if parsed is None:
            return None
        value, end = parsed
        if _cpp_literal_tail_ok(code, end):
            return value, end
        return None
    if normalized in ("float", "double") or normalized.endswith(("int", "long", "short")):
        match = _CPP_NUMBER_RE.match(code, index)
        if match is None:
            return None
        token = match.group(0)
        if not _cpp_literal_tail_ok(code, match.end()):
            return None
        if normalized in ("float", "double"):
            try:
                return float(token.rstrip("fFlL")), match.end()
            except ValueError:
                return None
        digits = token.rstrip("uUlL").lstrip("+")
        try:
            if digits.lower().startswith(("0x", "-0x")):
                return int(digits, 16), match.end()
            return int(digits, 10), match.end()
        except ValueError:
            return None
    return None


def _parse_untyped_cpp_literal(code: str, start: int) -> tuple[LiteralValue, int] | None:
    index = start
    while index < len(code) and code[index] in " \t":
        index += 1
    if index >= len(code):
        return None
    if code.startswith("true", index) and code[index + 4 : index + 5] not in tuple(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"
    ):
        if _cpp_literal_tail_ok(code, index + 4):
            return True, index + 4
        return None
    if code.startswith("false", index) and code[index + 5 : index + 6] not in tuple(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"
    ):
        if _cpp_literal_tail_ok(code, index + 5):
            return False, index + 5
        return None
    if code[index] == '"':
        parsed = _parse_cpp_string(code, index)
        if parsed is None:
            return None
        value, end = parsed
        return (value, end) if _cpp_literal_tail_ok(code, end) else None
    match = _CPP_NUMBER_RE.match(code, index)
    if match is None:
        return None
    token = match.group(0)
    if not _cpp_literal_tail_ok(code, match.end()):
        return None
    if token.lower().startswith("0x"):
        try:
            return int(token.rstrip("uUlL"), 16), match.end()
        except ValueError:
            return None
    if any(char in token for char in ".eE"):
        try:
            return float(token.rstrip("fFlL")), match.end()
        except ValueError:
            return None
    try:
        return int(token.rstrip("uUlL"), 10), match.end()
    except ValueError:
        return None


def collect_cpp_bindings(source: str) -> HostBindings:
    """Collect top-level literal declarations from C++ host code.

    Supports ``const``/``constexpr``/``static`` declarations of integer,
    floating point, bool and ``std::string`` literals. Non-literal initializers
    are recorded in ``declared`` so interpolation reports them as non-constant.
    """
    masked = _mask_cpp_noncode(source)
    literals: dict[str, LiteralValue] = {}
    declared: set[str] = set()
    for match in _CPP_DECL_RE.finditer(masked):
        name = match.group("name")
        declared.add(name)
        parsed = _parse_cpp_literal(source, match.end(), match.group("type"))
        if parsed is None:
            literals.pop(name, None)
        else:
            literals[name] = parsed[0]
    depth = 0
    for masked_line, source_line in zip(masked.splitlines(), source.splitlines(), strict=False):
        if depth == 0:
            match = _UNTYPED_CPP_DECL_RE.match(masked_line)
            if match is not None and masked_line[: match.end()].strip().startswith(
                match.group("name")
            ):
                name = match.group("name")
                declared.add(name)
                parsed = _parse_untyped_cpp_literal(source_line, match.end())
                if parsed is None:
                    literals.pop(name, None)
                else:
                    literals[name] = parsed[0]
        depth += masked_line.count("{") - masked_line.count("}")
    return HostBindings(literals=literals, declared=frozenset(declared))


def format_python_literal(value: LiteralValue) -> str:
    """Render a C++ host literal as a Python expression."""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return repr(value)
    raise TypeError(f"unsupported literal type: {type(value).__name__}")


def interpolate_module(
    module: Module,
    *,
    bindings: HostBindings | None = None,
) -> dict[EmbedBlock, str]:
    """Return each embed block mapped to its code after ``$var`` substitution."""
    if module.host == "python":
        host_bindings = (
            bindings if bindings is not None else collect_python_bindings(module.host_code)
        )
        formatter = format_cpp_literal
        undeclared_hint = "请先在宿主 Python 代码顶层为它赋一个字面量，例如 N = 10"
    else:
        host_bindings = bindings if bindings is not None else collect_cpp_bindings(module.host_code)
        formatter = format_python_literal
        undeclared_hint = "请先在宿主 C++ 代码顶层为它定义字面量常量，例如 const int N = 10;"
    return {
        block: interpolate_block(
            block,
            module,
            host_bindings,
            formatter=formatter,
            undeclared_hint=undeclared_hint,
        )
        for block in module.blocks
    }


def mask_comments(code: str, language: str) -> str:
    """Blank comments with spaces while preserving offsets, newlines and strings."""
    chars = list(code)
    length = len(code)
    index = 0
    if language == "cpp":
        while index < length:
            char = code[index]
            if char in {'"', "'"}:
                quote = char
                index += 1
                while index < length:
                    if code[index] == "\\" and index + 1 < length:
                        index += 2
                        continue
                    if code[index] == quote:
                        index += 1
                        break
                    index += 1
                continue
            if code.startswith("//", index):
                chars[index] = chars[index + 1] = " "
                index += 2
                while index < length and code[index] not in "\r\n":
                    chars[index] = " "
                    index += 1
                continue
            if code.startswith("/*", index):
                chars[index] = chars[index + 1] = " "
                index += 2
                while index < length:
                    if code.startswith("*/", index):
                        chars[index] = chars[index + 1] = " "
                        index += 2
                        break
                    if code[index] not in "\r\n":
                        chars[index] = " "
                    index += 1
                continue
            index += 1
        return "".join(chars)

    while index < length:
        char = code[index]
        if code.startswith('"""', index) or code.startswith("'''", index):
            quote = code[index : index + 3]
            index += 3
            while index < length:
                if code[index] == "\\" and index + 1 < length:
                    index += 2
                    continue
                if code.startswith(quote, index):
                    index += 3
                    break
                index += 1
            continue
        if char in {'"', "'"}:
            quote = char
            index += 1
            while index < length:
                if code[index] == "\\" and index + 1 < length:
                    index += 2
                    continue
                if code[index] == quote:
                    index += 1
                    break
                if code[index] in "\r\n":
                    break
                index += 1
            continue
        if char == "#":
            while index < length and code[index] not in "\r\n":
                chars[index] = " "
                index += 1
            continue
        index += 1
    return "".join(chars)


def interpolate_block(
    block: EmbedBlock,
    module: Module,
    bindings: HostBindings,
    *,
    formatter=format_cpp_literal,
    undeclared_hint: str = "请先在宿主代码顶层为它赋一个字面量，例如 N = 10",
) -> str:
    """Substitute ``$name`` references in a single embed block."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in bindings.declared:
            raise _interpolation_error(
                module,
                block,
                match,
                code="E2001",
                message=f"未声明的宿主变量 '{name}'",
                hint=undeclared_hint,
            )
        if name not in bindings.literals:
            raise _interpolation_error(
                module,
                block,
                match,
                code="E2002",
                message=f"插值变量 '{name}' 不是字面量",
                hint="$var 仅支持 int / float / str / bool 字面量，请在编译期确定其值",
            )
        return formatter(bindings.literals[name])

    language = "python" if block.language == "python" else "cpp"
    masked = mask_comments(block.code, language)
    parts: list[str] = []
    last = 0
    for match in _INTERPOLATION_RE.finditer(masked):
        parts.append(block.code[last : match.start()])
        parts.append(replace(match))
        last = match.end()
    parts.append(block.code[last:])
    return "".join(parts)


def _interpolation_error(
    module: Module,
    block: EmbedBlock,
    match: re.Match[str],
    *,
    code: str,
    message: str,
    hint: str,
) -> HywpyError:
    line, column = block.locate(match.start())
    span = SourceSpan(
        file=module.source_path,
        line=line,
        column=column,
        length=len(match.group(0)),
        source_line=module.source_line(line),
    )
    return HywpyError(code, message, hint=hint, span=span)


__all__ = [
    "HostBindings",
    "collect_cpp_bindings",
    "collect_python_bindings",
    "format_cpp_literal",
    "format_python_literal",
    "interpolate_block",
    "interpolate_module",
    "mask_comments",
]
