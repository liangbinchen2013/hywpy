"""Generate the Python entry module from parsed ``.hywpy`` modules."""

from __future__ import annotations

import json
from dataclasses import dataclass

from hywpy.bridge.binding_gen import DEFAULT_MODULE_NAME
from hywpy.frontend.ast_nodes import EmbedBlock, HostCode, Module

BRIDGE_IMPORT_COMMENT = "hywpy bridge"


@dataclass(frozen=True)
class GeneratedPython:
    """Python entry source and its generated-line to original-line mapping."""

    source: str
    line_map: tuple[int, ...]
    imported_names: tuple[str, ...]

    def original_line(self, generated_line: int) -> int | None:
        """Map a 1-based generated line back to its 1-based original line."""
        if 1 <= generated_line <= len(self.line_map):
            return self.line_map[generated_line - 1]
        return None

    def source_map(self, source_path: str) -> dict[str, object]:
        """Build the JSON-serializable source map payload."""
        return {"version": 1, "source": source_path, "lines": list(self.line_map)}


def generate_python_entry(
    module: Module,
    *,
    extension_name: str = DEFAULT_MODULE_NAME,
    exported_names: tuple[str, ...] | list[str] = (),
) -> GeneratedPython:
    """Replace C++ embed blocks with an import of the compiled extension.

    Host code and blank lines keep their original line numbers: the first C++
    block becomes ``from <extension_name> import <names>`` followed by blank
    lines, later blocks become blank lines only. ``line_map`` records the
    original line for every generated line.
    """
    if module.host != "python":
        raise ValueError("仅支持 Python 宿主模块生成 Python 入口")

    names = tuple(exported_names)
    parts: list[str] = []
    line_map: list[int] = []
    import_emitted = False

    for item in module.items:
        if isinstance(item, HostCode):
            if not item.text:
                continue
            parts.append(item.text)
            line_map.extend(item.span.line + index for index in range(_line_count(item.text)))
            continue

        if item.language != "cpp":
            raise ValueError(f"Python 宿主模块不能包含 {item.language} 嵌入块")

        active_names = () if import_emitted else names
        replacement = _block_replacement(item, active_names, extension_name)
        if active_names:
            import_emitted = True
        parts.append(replacement)
        line_map.extend(item.span.line + index for index in range(_line_count(replacement)))

    return GeneratedPython(
        source="".join(parts),
        line_map=tuple(line_map),
        imported_names=names if import_emitted else (),
    )


def dump_source_map(generated: GeneratedPython, *, source_path: str) -> str:
    """Serialize the source map for ``main.py.map``."""
    payload = generated.source_map(source_path)
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _block_replacement(block: EmbedBlock, names: tuple[str, ...], extension_name: str) -> str:
    if not names:
        return "\n" * block.newline_count
    indent = _leading_indent(block.token_text)
    statement = (
        f"{indent}from {extension_name} import {', '.join(names)}  # {BRIDGE_IMPORT_COMMENT}"
    )
    if block.newline_count == 0:
        return statement
    return statement + "\n" * block.newline_count


def _leading_indent(text: str) -> str:
    return text[: len(text) - len(text.lstrip(" \t"))]


def _line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


__all__ = [
    "BRIDGE_IMPORT_COMMENT",
    "GeneratedPython",
    "dump_source_map",
    "generate_python_entry",
]
