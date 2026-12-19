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


def interpolate_module(
    module: Module,
    *,
    bindings: HostBindings | None = None,
) -> dict[EmbedBlock, str]:
    """Return each embed block mapped to its code after ``$var`` substitution.

    Only Python-host modules support interpolation in v0.1; other modules get
    their block code returned unchanged.
    """
    if module.host != "python":
        return {block: block.code for block in module.blocks}
    host_bindings = bindings if bindings is not None else collect_python_bindings(module.host_code)
    return {block: interpolate_block(block, module, host_bindings) for block in module.blocks}


def interpolate_block(block: EmbedBlock, module: Module, bindings: HostBindings) -> str:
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
                hint="请先在宿主代码顶层为它赋一个字面量，例如 N = 10",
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
        return format_cpp_literal(bindings.literals[name])

    return _INTERPOLATION_RE.sub(replace, block.code)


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
    "collect_python_bindings",
    "format_cpp_literal",
    "interpolate_block",
    "interpolate_module",
]
