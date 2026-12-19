"""Extract inline Python ``def`` blocks from C++ host code (v0.2 syntax).

C++ host modules allow writing Python function definitions directly inside
C++ code, using Python indentation::

    int main() {
        def add(a, b):
            return a + b
        std::cout << add(3, 5);
        return 0;
    }

The definitions are transpiled into the embedded Python script, and calls to
them are served by generated C++ wrapper functions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_DEF_START_RE = re.compile(r"^([ \t]*)def[ \t]+([A-Za-z_][A-Za-z0-9_]*)")


@dataclass(frozen=True)
class InlinePythonFunction:
    """A Python function extracted from indented C++ host code."""

    name: str
    code: str
    line: int
    column: int
    indent_width: int


@dataclass(frozen=True)
class InlineExtraction:
    """Result of replacing inline ``def`` blocks with blank lines."""

    host_code: str
    functions: tuple[InlinePythonFunction, ...]


def extract_inline_python(host_code: str, *, start_line: int = 1) -> InlineExtraction:
    """Extract inline Python ``def`` blocks from C++ host code.

    Each extracted block is replaced by empty lines so all following line
    numbers stay unchanged. ``start_line`` is the 1-based line number of the
    first line of ``host_code`` in the original source file.
    """
    if not host_code:
        return InlineExtraction(host_code=host_code, functions=())

    from hywpy.bridge.cpp_scan import _mask_noncode

    lines = host_code.splitlines(keepends=True)
    masked_lines = _mask_noncode(host_code).splitlines(keepends=True)
    if len(masked_lines) < len(lines):
        masked_lines.extend([""] * (len(lines) - len(masked_lines)))

    functions: list[InlinePythonFunction] = []
    index = 0
    while index < len(lines):
        masked_content, _ = _split_line_ending(masked_lines[index])
        match = _DEF_START_RE.match(masked_content)
        if match is None:
            index += 1
            continue
        paren_index = _skip_horizontal_ws(masked_content, match.end())
        if paren_index >= len(masked_content) or masked_content[paren_index] != "(":
            index += 1
            continue
        close_index = _matching_paren(masked_content, paren_index)
        if close_index is None:
            index += 1
            continue
        colon_index = _skip_horizontal_ws(masked_content, close_index + 1)
        if colon_index >= len(masked_content) or masked_content[colon_index] != ":":
            index += 1
            continue

        original_content, _ = _split_line_ending(lines[index])
        cleaned_header = _strip_cpp_line_comment(original_content).rstrip()
        if colon_index >= len(cleaned_header):
            colon_index = len(cleaned_header) - 1
        header_indent = match.group(1)
        indent_width = _indent_columns(header_indent)
        header_code = _dedent_line(cleaned_header, indent_width).rstrip()
        rest = cleaned_header[colon_index + 1 :].strip()
        one_line_suite = bool(rest) and not rest.startswith("#")

        block_end = index + 1
        body_lines: list[str] = []
        if not one_line_suite:
            probe = index + 1
            while probe < len(lines):
                probe_content, _ = _split_line_ending(lines[probe])
                if probe_content.strip() == "":
                    probe += 1
                    continue
                if _indent_columns(_leading_whitespace(probe_content)) <= indent_width:
                    break
                probe += 1
                block_end = probe
            for body_index in range(index + 1, block_end):
                body_content, _ = _split_line_ending(lines[body_index])
                if body_content.strip() == "":
                    body_lines.append("")
                else:
                    body_lines.append(_dedent_line(body_content, indent_width).rstrip())

        code_lines = [header_code, *body_lines]
        code = "\n".join(code_lines) + "\n"
        column = len(header_indent) + 1
        functions.append(
            InlinePythonFunction(
                name=match.group(2),
                code=code,
                line=start_line + index,
                column=column,
                indent_width=indent_width,
            )
        )

        for removed in range(index, block_end):
            _, ending = _split_line_ending(lines[removed])
            lines[removed] = ending
        index = block_end

    return InlineExtraction(host_code="".join(lines), functions=tuple(functions))


def has_inline_python_defs(host_code: str) -> bool:
    """Return whether ``host_code`` contains inline Python ``def`` blocks."""
    return bool(extract_inline_python(host_code).functions)


def _split_line_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    return line, ""


def _skip_horizontal_ws(text: str, index: int) -> int:
    while index < len(text) and text[index] in " \t":
        index += 1
    return index


def _matching_paren(text: str, open_index: int) -> int | None:
    depth = 0
    for index in range(open_index, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return None


def _strip_cpp_line_comment(line: str) -> str:
    quote: str | None = None
    index = 0
    while index < len(line):
        char = line[index]
        if quote is not None:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif char in {'"', "'"}:
            quote = char
        elif char == "/" and index + 1 < len(line) and line[index + 1] == "/":
            return line[:index]
        index += 1
    return line


def _leading_whitespace(text: str) -> str:
    index = 0
    while index < len(text) and text[index] in " \t":
        index += 1
    return text[:index]


def _indent_columns(whitespace: str) -> int:
    column = 0
    for char in whitespace:
        if char == "\t":
            column += 4 - (column % 4)
        else:
            column += 1
    return column


def _dedent_line(line: str, width: int) -> str:
    column = 0
    index = 0
    while index < len(line) and column < width:
        char = line[index]
        if char == " ":
            column += 1
        elif char == "\t":
            column += 4 - (column % 4)
        else:
            break
        index += 1
    return line[index:]


__all__ = [
    "InlineExtraction",
    "InlinePythonFunction",
    "extract_inline_python",
    "has_inline_python_defs",
]
