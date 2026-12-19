"""Generate a C++ executable embedding Python blocks (C++ host mode)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from hywpy.bridge.binding_gen import render_template
from hywpy.bridge.cpp_scan import _mask_noncode
from hywpy.errors import HywpyError
from hywpy.frontend.ast_nodes import EmbedBlock, HostCode, Module

HOST_ENTRY_NAME = "hywpy_host_main"
RAW_DELIMITER_BASE = "HYWPY_PY"

_MAIN_RE = re.compile(r"\bmain\s*\(")


@dataclass(frozen=True)
class EmbedResult:
    """Generated C++ source for a C++-host module.

    ``embedded_script`` is the Python code executed after interpreter startup
    and before the original C++ ``main`` runs.
    """

    embedded_script: str
    cpp_source: str
    host_main_params: int


def generate_embedded_executable(
    module: Module,
    *,
    block_codes: Mapping[EmbedBlock, str] | None = None,
) -> EmbedResult:
    """Generate an executable C++ source that embeds and runs Python blocks."""
    if module.host != "cpp":
        raise ValueError("仅支持 C++ 宿主模块生成嵌入可执行程序")

    python_blocks = module.blocks_for("python")
    script_parts: list[str] = []
    for block in python_blocks:
        code = block_codes.get(block, block.code) if block_codes is not None else block.code
        script_parts.append(code.strip("\n") + "\n")
    embedded_script = "\n".join(script_parts)

    host_code = _host_code_with_gaps(module)
    host_code, host_main_params = _rename_host_main(host_code)
    cpp_source = render_template(
        "embed_main.cpp.j2",
        host_code=host_code,
        script_literal=_raw_string_literal(embedded_script),
        host_main_params=host_main_params,
    )
    return EmbedResult(
        embedded_script=embedded_script,
        cpp_source=cpp_source,
        host_main_params=host_main_params,
    )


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
