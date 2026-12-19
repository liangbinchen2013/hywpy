"""Generate a C++ executable embedding Python blocks (C++ host mode)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from hywpy.bridge.binding_gen import render_template
from hywpy.bridge.cpp_scan import _mask_noncode
from hywpy.errors import HywpyError
from hywpy.frontend.ast_nodes import EmbedBlock, HostCode, Module
from hywpy.frontend.inline_python import InlinePythonFunction, extract_inline_python

HOST_ENTRY_NAME = "hywpy_host_main"
RAW_DELIMITER_BASE = "HYWPY_PY"

_MAIN_RE = re.compile(r"\bmain\s*\(")
_CPP_RESERVED_NAMES = frozenset(
    {
        "alignas",
        "alignof",
        "and",
        "and_eq",
        "asm",
        "auto",
        "bitand",
        "bitor",
        "bool",
        "break",
        "case",
        "catch",
        "char",
        "char8_t",
        "char16_t",
        "char32_t",
        "class",
        "compl",
        "concept",
        "const",
        "consteval",
        "constexpr",
        "constinit",
        "const_cast",
        "continue",
        "co_await",
        "co_return",
        "co_yield",
        "decltype",
        "default",
        "delete",
        "do",
        "double",
        "dynamic_cast",
        "else",
        "enum",
        "explicit",
        "export",
        "extern",
        "false",
        "float",
        "for",
        "friend",
        "goto",
        "if",
        "inline",
        "int",
        "long",
        "main",
        "mutable",
        "namespace",
        "new",
        "noexcept",
        "not",
        "not_eq",
        "nullptr",
        "operator",
        "or",
        "or_eq",
        "private",
        "protected",
        "public",
        "register",
        "reinterpret_cast",
        "requires",
        "return",
        "short",
        "signed",
        "sizeof",
        "static",
        "static_assert",
        "static_cast",
        "struct",
        "switch",
        "template",
        "this",
        "thread_local",
        "throw",
        "true",
        "try",
        "typedef",
        "typeid",
        "typename",
        "union",
        "unsigned",
        "using",
        "virtual",
        "void",
        "volatile",
        "wchar_t",
        "while",
        "xor",
        "xor_eq",
    }
)


@dataclass(frozen=True)
class EmbedResult:
    """Generated C++ source for a C++-host module.

    ``embedded_script`` is the Python code executed after interpreter startup
    and before the original C++ ``main`` runs.
    """

    embedded_script: str
    cpp_source: str
    host_main_params: int
    inline_functions: tuple[InlinePythonFunction, ...] = ()


def generate_embedded_executable(
    module: Module,
    *,
    block_codes: Mapping[EmbedBlock, str] | None = None,
) -> EmbedResult:
    """Generate an executable C++ source that embeds and runs Python blocks."""
    if module.host != "cpp":
        raise ValueError("仅支持 C++ 宿主模块生成嵌入可执行程序")

    raw_host_code = _host_code_with_gaps(module)
    extraction = extract_inline_python(raw_host_code)
    host_code = extraction.host_code

    script_parts: list[tuple[int, int, str]] = []
    order = 0
    for block in module.blocks_for("python"):
        code = block_codes.get(block, block.code) if block_codes is not None else block.code
        script_parts.append((block.span.line, order, code.strip("\n") + "\n"))
        order += 1
    for function in extraction.functions:
        script_parts.append((function.line, order, function.code.strip("\n") + "\n"))
        order += 1
    script_parts.sort(key=lambda part: (part[0], part[1]))
    embedded_script = "\n".join(part for _, _, part in script_parts)

    full_host_code, host_main_params = _rename_host_main(host_code)
    cpp_source = render_template(
        "embed_main.cpp.j2",
        host_code=full_host_code,
        script_literal=_raw_string_literal(embedded_script),
        host_main_params=host_main_params,
        inline_wrappers=_render_inline_wrappers(extraction.functions),
    )
    return EmbedResult(
        embedded_script=embedded_script,
        cpp_source=cpp_source,
        host_main_params=host_main_params,
        inline_functions=extraction.functions,
    )


def _render_inline_wrappers(functions: tuple[InlinePythonFunction, ...]) -> str:
    seen: set[str] = set()
    wrappers: list[str] = []
    for function in functions:
        name = function.name
        if name in seen or name in _CPP_RESERVED_NAMES or not name.isascii():
            continue
        seen.add(name)
        wrappers.append(
            "template <typename... Args>\n"
            f"inline hywpy_bridge::CallResult {name}(Args&&... args) {{\n"
            f'    return pybind11::call("{name}", std::forward<Args>(args)...);\n'
            "}\n"
        )
    if not wrappers:
        return ""
    return "\n".join(wrappers) + "\n"


def _host_code_with_gaps(module: Module) -> str:
    """Join host fragments while keeping embedded blocks' line counts blank."""
    parts: list[str] = []
    for item in module.items:
        if isinstance(item, HostCode):
            parts.append(item.text)
        else:
            parts.append("\n" * item.newline_count)
    return "".join(parts)


def _raw_string_literal(text: str) -> str:
    delimiter = RAW_DELIMITER_BASE
    while f'){delimiter}"' in text:
        delimiter += "_"
    return f'R"{delimiter}({text}){delimiter}"'


def _rename_host_main(host_code: str) -> tuple[str, int]:
    """Rename the host ``main`` definition and count its parameters."""
    masked = _mask_noncode(host_code)
    for match in _MAIN_RE.finditer(masked):
        open_paren = match.end() - 1
        close_paren = _matching_paren(masked, open_paren)
        if close_paren is None:
            continue
        after = close_paren + 1
        while after < len(masked) and masked[after] in " \t\r\n":
            after += 1
        if after >= len(masked) or masked[after] != "{":
            continue
        params = masked[open_paren + 1 : close_paren]
        renamed = host_code[: match.start()] + HOST_ENTRY_NAME + host_code[match.end() - 1 :]
        return renamed, _count_params(params)
    raise HywpyError(
        "E5001",
        "C++ 宿主代码缺少 main() 函数定义",
        hint="C++ 宿主程序必须定义 int main(...) 作为入口函数",
    )


def _matching_paren(text: str, open_paren: int) -> int | None:
    depth = 0
    for index in range(open_paren, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return None


def _count_params(params: str) -> int:
    stripped = params.strip()
    if not stripped or stripped == "void":
        return 0
    depth = 0
    count = 1
    for char in stripped:
        if char in "<([{":
            depth += 1
        elif char in ">)]}":
            depth -= 1
        elif char == "," and depth == 0:
            count += 1
    return count


__all__ = [
    "HOST_ENTRY_NAME",
    "RAW_DELIMITER_BASE",
    "EmbedResult",
    "generate_embedded_executable",
]
