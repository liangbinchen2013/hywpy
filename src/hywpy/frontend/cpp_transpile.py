"""Transpile C++-host hywpy modules into executable Python source (v0.2).

A C++ host module mixes C++-style statements with Python ``def`` blocks and
``python '''...'''`` blocks. Instead of compiling a native executable that
embeds CPython, hywpy now translates the C++ host code into Python source and
runs that Python program:

* ``a = 0`` defines a Python variable;
* ``a++`` / ``a--`` / ``++a`` / ``--a`` become ``a += 1`` / ``a -= 1``;
* ``std::cout << x << std::endl;`` becomes ``print(x)``;
* ``int a = 0;``, ``std::vector<int> v = {1, 2};`` etc. become assignments;
* ``if`` / ``else`` / ``while`` / ``for`` blocks with C++ braces become
  indented Python blocks;
* inline Python ``def`` blocks and ``python '''...'''`` blocks are emitted in
  source order;
* ``main`` is unwrapped into top-level Python code (with ``argc``/``argv``
  supplied from ``sys.argv`` when requested).

Only a practical subset of C++ is supported; anything that cannot be
translated either raises ``E1003`` or fails the generated Python syntax check
(``E1002``) mapped back to the original source lines.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hywpy.errors import HywpyError, SourceSpan
from hywpy.frontend.ast_nodes import EmbedBlock, HostCode, Module
from hywpy.frontend.inline_python import InlinePythonFunction, extract_inline_python

if TYPE_CHECKING:
    from hywpy.codegen import GeneratedPython

_MULTI_OPS = (
    "<<=",
    ">>=",
    "//",
    "++",
    "--",
    "<<",
    ">>",
    "<=",
    ">=",
    "==",
    "!=",
    "&&",
    "||",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "&=",
    "|=",
    "^=",
    "->",
    "::",
    "...",
)

_QUALIFIERS = frozenset(
    {
        "const",
        "static",
        "constexpr",
        "consteval",
        "constinit",
        "volatile",
        "mutable",
        "inline",
        "register",
        "extern",
        "unsigned",
        "signed",
        "long",
        "short",
        "struct",
        "class",
        "enum",
        "typename",
        "thread_local",
        "virtual",
        "explicit",
        "friend",
    }
)
_TYPE_ATOMS = frozenset(
    {
        "int",
        "char",
        "bool",
        "float",
        "double",
        "void",
        "auto",
        "size_t",
        "ssize_t",
        "ptrdiff_t",
        "wchar_t",
        "int8_t",
        "int16_t",
        "int32_t",
        "int64_t",
        "uint8_t",
        "uint16_t",
        "uint32_t",
        "uint64_t",
        "string",
    }
)
_CONTAINERS = frozenset(
    {
        "vector",
        "deque",
        "list",
        "array",
        "set",
        "unordered_set",
        "map",
        "unordered_map",
        "pair",
        "tuple",
        "optional",
    }
)
_TEMPLATE_TYPES = _CONTAINERS
_ASSIGN_OPS = frozenset({"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="})
_PYTHON_INT_TYPES = frozenset(
    {
        "int",
        "long",
        "short",
        "unsigned",
        "signed",
        "size_t",
        "ssize_t",
        "ptrdiff_t",
        "int8_t",
        "int16_t",
        "int32_t",
        "int64_t",
        "uint8_t",
        "uint16_t",
        "uint32_t",
        "uint64_t",
    }
)
_CONTINUE_PREV = frozenset(
    {
        "=",
        "+=",
        "-=",
        "*=",
        "/=",
        "%=",
        "<<",
        ">>",
        "<<=",
        ">>=",
        "&&",
        "||",
        ",",
        ".",
        "->",
        "::",
        "?",
        ":",
        "+",
        "-",
        "*",
        "/",
        "%",
        "<",
        ">",
        "<=",
        ">=",
        "==",
        "!=",
        "&",
        "|",
        "^",
        "(",
        "[",
        "{",
    }
)
_CONTINUE_NEXT = frozenset(
    {
        "<<",
        ">>",
        "+",
        "-",
        "*",
        "/",
        "%",
        "&&",
        "||",
        ",",
        ".",
        "->",
        "?",
        ":",
        "=",
        "+=",
        "-=",
        "*=",
        "/=",
        "%=",
        "<",
        ">",
        "<=",
        ">=",
        "==",
        "!=",
        "&",
        "|",
        "^",
        ")",
        "]",
        "}",
    }
)


@dataclass(frozen=True)
class CppToken:
    """A token of the supported C++ subset."""

    kind: str
    text: str
    line: int
    column: int


@dataclass(frozen=True)
class _RawPython:
    """Python source lines injected at a given source line."""

    line: int
    order: int
    lines: tuple[tuple[int, str], ...]


@dataclass
class _OutLine:
    text: str
    orig_line: int
    level: int
    raw: bool = False


def tokenize_cpp(code: str) -> list[CppToken]:
    """Tokenize C++ host code while skipping comments and preprocessor lines."""
    tokens: list[CppToken] = []
    index = 0
    length = len(code)
    line = 1
    column = 1
    at_line_start = True

    while index < length:
        char = code[index]
        if char == "\n":
            line += 1
            column = 1
            index += 1
            at_line_start = True
            continue
        if char in " \t\r":
            column += 1
            index += 1
            continue
        if at_line_start and char == "#":
            while index < length:
                if code[index] == "\\" and index + 1 < length and code[index + 1] == "\n":
                    index += 2
                    line += 1
                    column = 1
                    continue
                if code[index] == "\n":
                    break
                index += 1
                column += 1
            continue
        at_line_start = False
        if char == "/" and index + 1 < length and code[index + 1] == "/":
            if _is_floor_division(code, index):
                tokens.append(CppToken("op", "//", line, column))
                index += 2
                column += 2
                continue
            while index < length and code[index] != "\n":
                index += 1
                column += 1
            continue
        if char == "/" and index + 1 < length and code[index + 1] == "*":
            index += 2
            column += 2
            while index < length:
                if code[index] == "*" and index + 1 < length and code[index + 1] == "/":
                    index += 2
                    column += 2
                    break
                if code[index] == "\n":
                    line += 1
                    column = 1
                else:
                    column += 1
                index += 1
            continue
        if char in {'"', "'"}:
            start = index
            start_line = line
            start_column = column
            quote = char
            index += 1
            column += 1
            while index < length:
                current = code[index]
                if current == "\\" and index + 1 < length:
                    if code[index + 1] == "\n":
                        line += 1
                        column = 1
                    else:
                        column += 2
                    index += 2
                    continue
                if current == quote:
                    index += 1
                    column += 1
                    break
                if current == "\n":
                    line += 1
                    column = 1
                else:
                    column += 1
                index += 1
            tokens.append(CppToken("str", code[start:index], start_line, start_column))
            continue
        if char.isalpha() or char == "_":
            start = index
            start_column = column
            while index < length and (code[index].isalnum() or code[index] == "_"):
                index += 1
                column += 1
            tokens.append(CppToken("id", code[start:index], line, start_column))
            continue
        if char.isdigit() or (char == "." and index + 1 < length and code[index + 1].isdigit()):
            start = index
            start_column = column
            index, column = _scan_number(code, index, column)
            tokens.append(CppToken("num", _clean_number(code[start:index]), line, start_column))
            continue
        matched = next((op for op in _MULTI_OPS if code.startswith(op, index)), None)
        if matched is not None:
            tokens.append(CppToken("op", matched, line, column))
            index += len(matched)
            column += len(matched)
            continue
        tokens.append(CppToken("op", char, line, column))
        index += 1
        column += 1
    return tokens


def _is_floor_division(code: str, index: int) -> bool:
    """Tell Python ``//`` floor division apart from a C++ ``//`` comment.

    C++ has no floor division, but the hywpy C++-host dialect accepts Python
    expressions inside functions. ``//`` is treated as floor division when it
    appears between expressions on the same line; standalone or statement-tail
    comments remain comments.
    """
    previous = index - 1
    while previous >= 0 and code[previous] in " \t\r":
        previous -= 1
    if previous < 0 or code[previous] == "\n" or code[previous] in "{};,":
        return False
    end = code.find("\n", index + 2)
    if end == -1:
        end = len(code)
    tail = code[index + 2 : end].strip()
    while tail.endswith((";", "}")):
        tail = tail[:-1].rstrip()
    if not tail or any(ord(char) > 127 for char in tail):
        return False
    first = tail[0]
    if not (first.isalnum() or first in "([+-~."):
        return False
    line_start = code.rfind("\n", 0, index) + 1
    prefix = code[line_start:index].lstrip()
    if prefix.startswith(("if", "while", "for", "switch", "else")) and code[previous] == ")":
        return False
    if (
        " " in tail
        and any(char.isalpha() for char in tail)
        and not any(operator in tail for operator in "()[]+-*/%<>=&|")
    ):
        return False
    return True


def transpile_cpp_host(
    module: Module,
    *,
    block_codes: Mapping[EmbedBlock, str] | None = None,
) -> GeneratedPython:
    """Transpile a C++-host module into executable Python source."""
    if module.host != "cpp":
        raise ValueError("仅支持 C++ 宿主模块转译为 Python")
    raw_host = _host_code_with_gaps(module)
    extraction = extract_inline_python(raw_host)
    host_code = extraction.host_code
    raw_blocks = _collect_raw_python(module, extraction.functions, block_codes)
    tokens = tokenize_cpp(host_code)
    transpiler = _Transpiler(module, tokens, raw_blocks)
    return transpiler.run()


def _collect_raw_python(
    module: Module,
    inline_functions: tuple[InlinePythonFunction, ...],
    block_codes: Mapping[EmbedBlock, str] | None,
) -> list[_RawPython]:
    raw_blocks: list[_RawPython] = []
    order = 0
    for block in module.blocks_for("python"):
        code = block_codes.get(block, block.code) if block_codes is not None else block.code
        lines = _block_lines(code, block)
        if lines:
            raw_blocks.append(_RawPython(line=block.span.line, order=order, lines=tuple(lines)))
            order += 1
    for function in inline_functions:
        lines = tuple(
            (function.line + offset, text)
            for offset, text in enumerate(function.code.rstrip("\n").split("\n"))
        )
        raw_blocks.append(_RawPython(line=function.line, order=order, lines=lines))
        order += 1
    raw_blocks.sort(key=lambda item: (item.line, item.order))
    return raw_blocks


def _block_lines(code: str, block: EmbedBlock) -> list[tuple[int, str]]:
    normalized = code.replace("\r\n", "\n").replace("\r", "\n")
    stripped = normalized.strip("\n")
    if not stripped:
        return []
    leading = len(normalized) - len(normalized.lstrip("\n"))
    first_line = block.code_line + leading
    return [(first_line + offset, text) for offset, text in enumerate(stripped.split("\n"))]


def _host_code_with_gaps(module: Module) -> str:
    parts: list[str] = []
    for item in module.items:
        if isinstance(item, HostCode):
            parts.append(item.text)
        else:
            parts.append("\n" * item.newline_count)
    return "".join(parts)


def _scan_number(code: str, index: int, column: int) -> tuple[int, int]:
    length = len(code)
    if code.startswith(("0x", "0X"), index):
        index += 2
        column += 2
        while index < length and (code[index].isdigit() or code[index] in "abcdefABCDEF"):
            index += 1
            column += 1
    else:
        while index < length and code[index].isdigit():
            index += 1
            column += 1
        if index < length and code[index] == ".":
            index += 1
            column += 1
            while index < length and code[index].isdigit():
                index += 1
                column += 1
        if index < length and code[index] in "eE":
            probe = index + 1
            if probe < length and code[probe] in "+-":
                probe += 1
            if probe < length and code[probe].isdigit():
                column += probe - index
                index = probe
                while index < length and code[index].isdigit():
                    index += 1
                    column += 1
    while index < length and code[index] in "uUlLfF":
        index += 1
        column += 1
    return index, column


def _clean_number(text: str) -> str:
    if text.lower().startswith("0x"):
        return text.rstrip("uUlL") or text
    return text.rstrip("uUlLfF") or text


class _Transpiler:
    def __init__(self, module: Module, tokens: list[CppToken], raw_blocks: list[_RawPython]):
        self._module = module
        self._tokens = tokens
        self._pos = 0
        self._raw_blocks = raw_blocks
        self._raw_pos = 0
        self._out: list[_OutLine] = []
        self._saw_main = False
        self._var_types: dict[str, str] = {}
        self._cin_imported = False
        self._sys_imported = False

    def run(self) -> GeneratedPython:
        while not self._at_end():
            if self._peek().text == ";":
                self._advance()
                continue
            self._parse_statement(0, in_function=False)
        self._flush_raw_before(10**9)
        if not self._saw_main:
            raise self._error_at_line(
                1,
                "C++ 宿主代码缺少 main() 函数定义",
                hint=(
                    "C++ 宿主程序必须定义 int main(...) 作为入口函数；"
                    "hywpy 会把它转译为 Python 顶层代码执行"
                ),
            )
        return self._render()

    # ------------------------------------------------------------------ tokens
    def _at_end(self) -> bool:
        return self._pos >= len(self._tokens)

    def _peek(self, offset: int = 0) -> CppToken | None:
        index = self._pos + offset
        if 0 <= index < len(self._tokens):
            return self._tokens[index]
        return None

    def _advance(self) -> CppToken:
        token = self._tokens[self._pos]
        self._pos += 1
        return token

    def _text(self, offset: int = 0) -> str | None:
        token = self._peek(offset)
        return None if token is None else token.text

    # ------------------------------------------------------------------ errors
    def _error(self, token: CppToken, message: str, *, hint: str | None = None) -> HywpyError:
        return HywpyError(
            "E1003",
            message,
            hint=hint or "请使用 hywpy 支持的 C++ 子集，或改用 python '''...''' 块编写 Python 代码",
            span=SourceSpan(
                file=self._module.source_path,
                line=token.line,
                column=token.column,
                length=max(len(token.text), 1),
                source_line=self._module.source_line(token.line),
            ),
        )

    def _error_at_line(self, line: int, message: str, *, hint: str | None = None) -> HywpyError:
        return HywpyError(
            "E1003",
            message,
            hint=hint,
            span=SourceSpan(
                file=self._module.source_path,
                line=line,
                column=1,
                length=1,
                source_line=self._module.source_line(line),
            ),
        )

    # ------------------------------------------------------------------ output
    def _emit(self, text: str, orig_line: int, level: int) -> None:
        self._out.append(_OutLine(text=text, orig_line=orig_line, level=level))

    def _flush_raw_before(self, line: int) -> None:
        while self._raw_pos < len(self._raw_blocks) and self._raw_blocks[self._raw_pos].line < line:
            raw = self._raw_blocks[self._raw_pos]
            self._raw_pos += 1
            for orig_line, text in raw.lines:
                self._out.append(_OutLine(text=text, orig_line=orig_line, level=0, raw=True))

    def _inject_function_globals(self) -> None:
        """Declare top-level variables mutated by generated C++-style functions.

        Python treats names assigned inside ``def`` as local unless declared
        ``global``. In the C++-style transpiler dialect, assignments in a
        function to a variable initialized at the module top level refer to that
        global variable (for example ``edge_cnt = edge_cnt + 1`` in a graph
        helper). Generated (non-raw) functions therefore receive ``global``
        declarations for such names, excluding parameters and function-local
        variables.
        """
        ranges: list[tuple[int, int, int]] = []
        body_indices: set[int] = set()
        out = self._out
        for index, item in enumerate(out):
            if item.raw or item.level != 0 or not item.text.startswith("def "):
                continue
            end = len(out)
            for probe in range(index + 1, len(out)):
                if out[probe].level <= item.level:
                    end = probe
                    break
            ranges.append((index, end, item.level))
            body_indices.update(range(index + 1, end))

        global_names: set[str] = set()
        for index, item in enumerate(out):
            if index in body_indices or item.raw:
                continue
            target = _plain_assignment_target(item.text)
            if target is not None:
                global_names.add(target)
        if not global_names:
            return

        insertions: list[tuple[int, _OutLine]] = []
        for header_index, end, level in ranges:
            header = out[header_index]
            params = _function_param_names(header.text)
            names: list[str] = []
            for item in out[header_index + 1 : end]:
                if item.raw or item.level <= level:
                    continue
                target = _plain_assignment_target(item.text)
                if target is None or target in params or target not in global_names:
                    continue
                if target not in names:
                    names.append(target)
            if names:
                insertions.append(
                    (
                        header_index + 1,
                        _OutLine(
                            text="global " + ", ".join(names),
                            orig_line=header.orig_line,
                            level=level + 1,
                        ),
                    )
                )
        for position, line in reversed(insertions):
            out.insert(position, line)

    def _render(self) -> GeneratedPython:
        from hywpy.codegen import GeneratedPython

        self._inject_function_globals()
        rendered: list[str] = []
        line_map: list[int] = []
        for item in self._out:
            if item.raw:
                rendered.append(item.text.replace("\r", ""))
            elif item.text:
                rendered.append(("    " * item.level + item.text).rstrip())
            else:  # pragma: no cover - generated empty lines are skipped
                rendered.append("")
            line_map.append(item.orig_line)
        source = "\n".join(rendered)
        if source:
            source += "\n"
        return GeneratedPython(source=source, line_map=tuple(line_map), imported_names=())

    # ------------------------------------------------------------------ parser
    def _parse_statement(self, indent: int, *, in_function: bool) -> None:
        token = self._peek()
        if token is None:
            return
        self._flush_raw_before(token.line)
        text = token.text
        if text == ";":
            self._advance()
            return
        if text == "{":
            opening = self._advance()
            produced = self._parse_braced_content(opening, indent, in_function=in_function)
            if not produced:
                self._emit("pass", opening.line, indent)
            return
        if text == "if":
            self._parse_if(indent, in_function=in_function)
            return
        if text == "while":
            self._parse_while(indent, in_function=in_function)
            return
        if text == "for":
            self._parse_for(indent, in_function=in_function)
            return
        if text == "do":
            raise self._error(token, "暂不支持 do...while 语句")
        if text == "else":
            raise self._error(token, "else 没有对应的 if")
        if text == "using":
            self._collect_simple_tokens()
            return
        if self._try_parse_function(indent):
            return
        self._parse_simple_statement(indent, in_function=in_function)

    def _parse_simple_statement(self, indent: int, *, in_function: bool) -> None:
        tokens = self._collect_simple_tokens()
        if not tokens:
            return
        orig_line = tokens[0].line
        for text in self._translate_simple_tokens(tokens, in_function=in_function):
            self._emit(text, orig_line, indent)

    def _parse_braced_content(
        self,
        opening: CppToken,
        indent: int,
        *,
        in_function: bool,
    ) -> bool:
        before = len(self._out)
        while not self._at_end() and self._peek().text != "}":
            if self._peek().text == ";":
                self._advance()
                continue
            self._parse_statement(indent, in_function=in_function)
        if self._at_end():
            raise self._error(opening, "C++ 宿主代码缺少匹配的 '}'", hint="请检查大括号是否成对")
        self._advance()
        return len(self._out) > before

    def _parse_body(self, indent: int, *, in_function: bool) -> None:
        token = self._peek()
        if token is None:
            raise self._error_at_line(
                self._module.source.count("\n") + 1,
                "控制语句缺少语句体",
                hint="请在 if / while / for 后提供 { ... } 或一条语句",
            )
        if token.text == "{":
            opening = self._advance()
            produced = self._parse_braced_content(opening, indent, in_function=in_function)
            if not produced:
                self._emit("pass", opening.line, indent)
        else:
            before = len(self._out)
            self._parse_statement(indent, in_function=in_function)
            if len(self._out) == before:
                self._emit("pass", token.line, indent)

    def _collect_parens(self, owner: CppToken) -> list[CppToken]:
        token = self._peek()
        if token is None or token.text != "(":
            raise self._error(
                owner,
                f"'{owner.text}' 后缺少 '('",
                hint="C++ 控制语句需写成 if (...) / while (...) / for (...) 形式",
            )
        self._advance()
        depth = 1
        items: list[CppToken] = []
        while not self._at_end():
            current = self._advance()
            if current.text == "(":
                depth += 1
            elif current.text == ")":
                depth -= 1
                if depth == 0:
                    return items
            items.append(current)
        raise self._error(owner, "圆括号未闭合", hint="请检查 '(' 与 ')' 是否成对")

    def _parse_if(self, indent: int, *, in_function: bool) -> None:
        keyword = self._advance()
        if self._peek() is not None and self._peek().text != "(":
            self._parse_python_if(indent, keyword, in_function=in_function)
            return
        condition = self._translate_expr(self._collect_parens(keyword))
        self._emit(f"if {condition}:", keyword.line, indent)
        self._parse_body(indent + 1, in_function=in_function)
        while self._peek() is not None and self._peek().text == "else":
            else_token = self._advance()
            next_token = self._peek()
            if next_token is not None and next_token.text == "if":
                if_token = self._advance()
                if self._peek() is not None and self._peek().text != "(":
                    condition_tokens = self._collect_python_header(if_token)
                    self._emit(
                        f"elif {self._translate_expr(condition_tokens)}:",
                        if_token.line,
                        indent,
                    )
                    self._parse_python_block(
                        indent + 1,
                        header_token=if_token,
                        in_function=in_function,
                    )
                    continue
                elif_condition = self._translate_expr(self._collect_parens(if_token))
                self._emit(f"elif {elif_condition}:", if_token.line, indent)
                self._parse_body(indent + 1, in_function=in_function)
            elif next_token is not None and next_token.text == ":":
                self._advance()
                self._emit("else:", else_token.line, indent)
                self._parse_python_block(
                    indent + 1,
                    header_token=else_token,
                    in_function=in_function,
                )
                break
            else:
                self._emit("else:", else_token.line, indent)
                self._parse_body(indent + 1, in_function=in_function)
                break

    def _parse_python_if(
        self,
        indent: int,
        keyword: CppToken,
        *,
        in_function: bool,
    ) -> None:
        condition = self._translate_expr(self._collect_python_header(keyword))
        self._emit(f"if {condition}:", keyword.line, indent)
        self._parse_python_block(indent + 1, header_token=keyword, in_function=in_function)
        while self._peek() is not None and self._peek().text in {"elif", "else"}:
            branch = self._advance()
            if branch.text == "elif":
                condition_tokens = self._collect_python_header(branch)
                self._emit(
                    f"elif {self._translate_expr(condition_tokens)}:",
                    branch.line,
                    indent,
                )
                self._parse_python_block(
                    indent + 1,
                    header_token=branch,
                    in_function=in_function,
                )
                continue
            if self._peek() is not None and self._peek().text == ":":
                self._advance()
                self._emit("else:", branch.line, indent)
                self._parse_python_block(
                    indent + 1,
                    header_token=branch,
                    in_function=in_function,
                )
                break
            if self._peek() is not None and self._peek().text == "if":
                if_token = self._advance()
                if self._peek() is not None and self._peek().text == "(":
                    else_condition = self._translate_expr(self._collect_parens(if_token))
                    self._emit(f"elif {else_condition}:", if_token.line, indent)
                    self._parse_body(indent + 1, in_function=in_function)
                    continue
                self._pos -= 1
            raise self._error(branch, "else 缺少 ':' 或 '{'", hint="Python 风格 else 请写成 else:")

    def _parse_while(self, indent: int, *, in_function: bool) -> None:
        keyword = self._advance()
        if self._peek() is not None and self._peek().text != "(":
            condition = self._translate_expr(self._collect_python_header(keyword))
            self._emit(f"while {condition}:", keyword.line, indent)
            self._parse_python_block(
                indent + 1,
                header_token=keyword,
                in_function=in_function,
            )
            return
        condition = self._translate_expr(self._collect_parens(keyword))
        self._emit(f"while {condition}:", keyword.line, indent)
        self._parse_body(indent + 1, in_function=in_function)

    def _parse_for(self, indent: int, *, in_function: bool) -> None:
        keyword = self._advance()
        if self._peek() is None or self._peek().text != "(":
            header = self._collect_python_header(keyword)
            depth = 0
            in_index: int | None = None
            for index, token in enumerate(header):
                if token.text in {"(", "[", "{"}:
                    depth += 1
                elif token.text in {")", "]", "}"}:
                    depth = max(0, depth - 1)
                elif depth == 0 and token.text == "in":
                    in_index = index
                    break
            if in_index is None or in_index == 0 or in_index == len(header) - 1:
                raise self._error(
                    keyword,
                    "无法识别的 Python for 循环头部",
                    hint="Python 风格请写成 for 变量 in 可迭代对象:",
                )
            target = self._translate_expr(header[:in_index])
            iterable = self._translate_expr(header[in_index + 1 :])
            self._emit(f"for {target} in {iterable}:", keyword.line, indent)
            self._parse_python_block(
                indent + 1,
                header_token=keyword,
                in_function=in_function,
            )
            return
        header = self._collect_parens(keyword)
        colon_parts = _split_top_level(header, ":")
        if len(colon_parts) == 2:
            left, right = colon_parts
            name = _declarator_name(left)
            if name is None:
                raise self._error(keyword, "无法识别 for 循环中的变量名")
            iterable = self._translate_expr(right)
            self._emit(f"for {name} in {iterable}:", keyword.line, indent)
            self._parse_body(indent + 1, in_function=in_function)
            return
        parts = _split_top_level(header, ";")
        if len(parts) != 3:
            raise self._error(
                keyword,
                "无法识别的 for 循环头部",
                hint="支持 for (int i = 0; i < n; i++) 以及 for (auto x : values) 两种形式",
            )
        init, condition, step = parts
        range_loop = self._try_range_for(init, condition, step)
        if range_loop is not None:
            name, range_expr = range_loop
            self._emit(f"for {name} in range({range_expr}):", keyword.line, indent)
            self._parse_body(indent + 1, in_function=in_function)
            return
        for line in self._translate_simple_tokens(init, in_function=in_function):
            self._emit(line, keyword.line, indent)
        condition_text = self._translate_expr(condition) if condition else "True"
        self._emit(f"while {condition_text}:", keyword.line, indent)
        self._parse_body(indent + 1, in_function=in_function)
        step_lines = self._translate_simple_tokens(step, in_function=in_function)
        for line in step_lines:
            self._emit(line, keyword.line, indent + 1)

    def _collect_python_header(self, owner: CppToken) -> list[CppToken]:
        tokens: list[CppToken] = []
        depth = 0
        questions = 0
        while not self._at_end():
            token = self._advance()
            text = token.text
            if text in {"(", "[", "{"}:
                depth += 1
            elif text in {")", "]", "}"}:
                if depth == 0:
                    raise self._error(
                        owner,
                        f"'{owner.text}' 后缺少 '(' 或 ':'",
                        hint="C++ 风格请使用括号，Python 风格请使用冒号并缩进代码块",
                    )
                depth -= 1
            elif depth == 0 and text == "?":
                questions += 1
            elif depth == 0 and text == ":":
                if questions > 0:
                    questions -= 1
                else:
                    return tokens
            tokens.append(token)
        raise self._error(
            owner,
            f"'{owner.text}' 后缺少 '(' 或 ':'",
            hint=(
                "C++ 风格请写成 if (...) / while (...) / for (...；"
                "Python 风格请写成 if 条件: / while 条件: / for 变量 in 对象:"
            ),
        )

    def _parse_python_block(
        self,
        indent: int,
        *,
        header_token: CppToken,
        in_function: bool,
    ) -> None:
        token = self._peek()
        if token is None:
            self._emit("pass", header_token.line, indent)
            return
        if token.text == "{":
            opening = self._advance()
            produced = self._parse_braced_content(opening, indent, in_function=in_function)
            if not produced:
                self._emit("pass", opening.line, indent)
            return
        if token.line == header_token.line:
            before = len(self._out)
            while (
                not self._at_end()
                and self._peek().line == header_token.line
                and self._peek().text != "}"
            ):
                if self._peek().text == ";":
                    self._advance()
                    continue
                pos_before = self._pos
                count_before = len(self._out)
                self._parse_statement(indent, in_function=in_function)
                if self._pos == pos_before and len(self._out) == count_before:
                    self._advance()
            if len(self._out) == before:
                self._emit("pass", header_token.line, indent)
            return
        if token.line < header_token.line or token.column <= header_token.column:
            self._emit("pass", header_token.line, indent)
            return
        before = len(self._out)
        while not self._at_end():
            current = self._peek()
            if current.line <= header_token.line or current.text == "}":
                break
            if current.column <= header_token.column:
                break
            if current.text == ";":
                self._advance()
                continue
            pos_before = self._pos
            count_before = len(self._out)
            self._parse_statement(indent, in_function=in_function)
            if self._pos == pos_before and len(self._out) == count_before:
                self._advance()
        if len(self._out) == before:
            self._emit("pass", header_token.line, indent)

    def _try_range_for(
        self,
        init: list[CppToken],
        condition: list[CppToken],
        step: list[CppToken],
    ) -> tuple[str, str] | None:
        if not init or len(condition) < 3 or not step:
            return None
        split = _find_top_level_assignment(init)
        if split is None or split[1] != "=":
            return None
        lhs, _, start_tokens = split
        decl = _parse_decl_lhs(lhs)
        name = decl[0] if decl is not None else (lhs[0].text if len(lhs) == 1 else None)
        if name is None or not _is_identifier(name):
            return None
        step_text = _step_for(step, name)
        if step_text is None:
            return None
        comparison = _condition_for(condition, name)
        if comparison is None:
            return None
        stop, inclusive = comparison
        start = self._translate_expr(start_tokens)
        if inclusive:
            stop = f"({stop}) + ({step_text})"
        if step_text == "1":
            args = f"{start}, {stop}"
        else:
            args = f"{start}, {stop}, {step_text}"
        if decl is not None:
            self._record_declared_type(name, decl[1], start_tokens)
        return name, args

    def _try_parse_function(self, indent: int) -> bool:
        start = self._pos
        tokens = self._tokens
        count = len(tokens)
        if tokens[start].kind != "id":
            return False
        if tokens[start].text == "def" and start + 2 < count:
            name_token = tokens[start + 1]
            if name_token.kind != "id" or tokens[start + 2].text != "(":
                return False
            cursor = start + 2
            close = _find_matching(tokens, cursor, "(", ")")
            if close is None or close + 1 >= count or tokens[close + 1].text != "{":
                return False
            opening = tokens[close + 1]
            params = tokens[cursor + 1 : close]
            self._pos = close + 2
            params_text = self._translate_params(params)
            self._emit(f"def {name_token.text}({params_text}):", name_token.line, indent)
            produced = self._parse_braced_content(opening, indent + 1, in_function=True)
            if not produced:
                self._emit("pass", opening.line, indent + 1)
            return True
        cursor = start
        while cursor < count and tokens[cursor].text not in {"(", ";", "=", "{", "}", ",", ":"}:
            cursor += 1
        if cursor >= count or tokens[cursor].text != "(":
            return False
        before = tokens[start:cursor]
        if len(before) < 2:
            return False
        name_token = before[-1]
        type_tokens = before[:-1]
        if name_token.kind != "id" or not _is_type_spec(type_tokens):
            return False
        close = _find_matching(tokens, cursor, "(", ")")
        if close is None:
            return False
        after = close + 1
        while after < count and tokens[after].text in {"const", "noexcept", "override", "final"}:
            after += 1
        if after >= count or tokens[after].text != "{":
            return False

        params = tokens[cursor + 1 : close]
        opening = tokens[after]
        self._pos = after + 1
        if name_token.text == "main":
            self._saw_main = True
            self._emit_main_args(params, name_token.line, indent)
            produced = self._parse_braced_content(opening, indent, in_function=False)
            if not produced:
                self._emit("pass", opening.line, indent)
            return True

        params_text = self._translate_params(params)
        self._emit(f"def {name_token.text}({params_text}):", name_token.line, indent)
        produced = self._parse_braced_content(opening, indent + 1, in_function=True)
        if not produced:
            self._emit("pass", opening.line, indent + 1)
        return True

    def _emit_main_args(self, params: list[CppToken], orig_line: int, indent: int) -> None:
        names = _param_names(params)
        if "argc" not in names and "argv" not in names:
            return
        if not self._sys_imported:
            self._emit("import sys as _hywpy_sys", orig_line, indent)
            self._sys_imported = True
        if "argc" in names:
            self._emit("argc = len(_hywpy_sys.argv)", orig_line, indent)
        if "argv" in names:
            self._emit("argv = _hywpy_sys.argv", orig_line, indent)

    def _collect_simple_tokens(self) -> list[CppToken]:
        collected: list[CppToken] = []
        depth = 0
        last: CppToken | None = None
        while not self._at_end():
            token = self._peek()
            text = token.text
            if text in {")", "]", "}"}:
                if depth == 0:
                    break
                depth -= 1
                collected.append(self._advance())
                last = token
                continue
            if depth == 0 and text == ";":
                self._advance()
                break
            if (
                depth == 0
                and last is not None
                and token.line > last.line
                and _implicit_break(last, token)
            ):
                break
            if text in {"(", "[", "{"}:
                depth += 1
            collected.append(self._advance())
            last = token
        return collected

    # ------------------------------------------------------------- statements
    def _translate_simple_tokens(
        self,
        tokens: list[CppToken],
        *,
        in_function: bool,
    ) -> list[str]:
        if not tokens:
            return []
        first = tokens[0].text
        if first == "return":
            rest = tokens[1:]
            if not rest:
                return ["return"] if in_function else []
            expression = self._translate_expr(rest)
            if in_function:
                return [f"return {expression}"]
            if _is_zero_literal(rest):
                return []
            return [f"raise SystemExit({expression})"]
        if first in {"break", "continue"}:
            return [first]

        stream = _stream_start(tokens)
        if stream is not None:
            kind, index = stream
            if kind == "cout":
                return self._translate_cout(tokens[index:], tokens[0])
            return self._translate_cin(tokens[index:], tokens[0])

        if len(tokens) == 2 and tokens[0].kind == "id" and tokens[1].text in {"++", "--"}:
            operator = "+=" if tokens[1].text == "++" else "-="
            return [f"{tokens[0].text} {operator} 1"]
        if len(tokens) == 2 and tokens[0].text in {"++", "--"} and tokens[1].kind == "id":
            operator = "+=" if tokens[0].text == "++" else "-="
            return [f"{tokens[1].text} {operator} 1"]

        assignment = _find_top_level_assignment(tokens)
        if assignment is not None:
            lhs, operator, rhs = assignment
            declaration = _parse_decl_lhs(lhs)
            if declaration is not None:
                name, type_tokens = declaration
                if operator != "=":
                    raise self._error(
                        lhs[-1],
                        f"不支持的声明赋值运算符 '{operator}'",
                        hint="变量声明请使用 '类型 名称 = 初始值;' 形式",
                    )
                self._record_declared_type(name, type_tokens, rhs)
                return [f"{name} = {self._translate_initializer(rhs)}"]
            lhs_text = self._translate_expr(lhs)
            rhs_text = self._translate_expr(rhs)
            if operator == "=" and len(lhs) == 1 and lhs[0].kind == "id":
                self._record_inferred_type(lhs[0].text, rhs)
            return [f"{lhs_text} {operator} {rhs_text}"]

        declaration = _parse_decl_lhs(tokens)
        if declaration is not None:
            name, type_tokens = declaration
            self._record_declared_type(name, type_tokens, None)
            return [f"{name} = {_default_value(type_tokens)}"]
        expression = self._translate_expr(tokens)
        return [expression] if expression else []

    def _translate_initializer(self, tokens: list[CppToken]) -> str:
        if (
            tokens
            and tokens[0].text == "{"
            and _find_matching(tokens, 0, "{", "}") == len(tokens) - 1
        ):
            return self._translate_brace_list(tokens[1:-1])
        return self._translate_expr(tokens)

    def _translate_brace_list(self, tokens: list[CppToken]) -> str:
        parts = _split_top_level(tokens, ",")
        if parts == [[]] or not parts:
            return "[]"
        return "[" + ", ".join(self._translate_expr(part) for part in parts) + "]"

    def _translate_cout(self, tokens: list[CppToken], owner: CppToken) -> list[str]:
        if not tokens or tokens[0].text != "<<":
            raise self._error(owner, "std::cout 后缺少 '<<'")
        operands: list[list[CppToken]] = []
        current: list[CppToken] = []
        depth = 0
        for token in tokens:
            if token.text in {"(", "[", "{"}:
                depth += 1
            elif token.text in {")", "]", "}"}:
                depth -= 1
            if depth == 0 and token.text == "<<":
                if current:
                    operands.append(current)
                current = []
                continue
            current.append(token)
        if current:
            operands.append(current)
        lines: list[str] = []
        args: list[str] = []
        for operand in operands:
            if _is_endl(operand):
                lines.append(_print_call(args, newline=True))
                args = []
                continue
            if _is_stream_manipulator(operand):
                continue
            args.append(self._translate_expr(operand))
        if args:
            lines.append(_print_call(args, newline=False))
        return lines

    def _translate_cin(self, tokens: list[CppToken], owner: CppToken) -> list[str]:
        if not tokens or tokens[0].text != ">>":
            raise self._error(owner, "std::cin 后缺少 '>>'")
        targets: list[list[CppToken]] = []
        current: list[CppToken] = []
        depth = 0
        for token in tokens:
            if token.text in {"(", "[", "{"}:
                depth += 1
            elif token.text in {")", "]", "}"}:
                depth -= 1
            if depth == 0 and token.text == ">>":
                if current:
                    targets.append(current)
                current = []
                continue
            current.append(token)
        if current:
            targets.append(current)
        lines: list[str] = []
        if not self._cin_imported:
            lines.append("from hywpy.runtime import cin as _hywpy_cin")
            self._cin_imported = True
        for target in targets:
            target_text = self._translate_expr(target)
            category = self._var_types.get(target_text) if len(target) == 1 else None
            method = {
                "int": "read_int()",
                "float": "read_float()",
                "bool": "read_bool()",
            }.get(category or "", "read_token()")
            lines.append(f"{target_text} = _hywpy_cin.{method}")
        return lines

    # ------------------------------------------------------------- type hints
    def _record_declared_type(
        self,
        name: str,
        type_tokens: list[CppToken],
        rhs: list[CppToken] | None,
    ) -> None:
        category = _type_category(type_tokens)
        if category in {"other", "auto"}:
            inferred = _infer_literal_type(rhs) if rhs else None
            self._var_types[name] = inferred or "other"
        else:
            self._var_types[name] = category

    def _record_inferred_type(self, name: str, rhs: list[CppToken]) -> None:
        inferred = _infer_literal_type(rhs)
        if inferred is not None:
            self._var_types[name] = inferred

    def _translate_params(self, tokens: list[CppToken]) -> str:
        if not tokens or (len(tokens) == 1 and tokens[0].text == "void"):
            return ""
        rendered: list[str] = []
        for segment in _split_top_level(tokens, ",", angle_aware=True):
            if not segment:
                continue
            default_tokens: list[CppToken] | None = None
            split = _find_top_level_assignment(segment)
            if split is not None and split[1] == "=":
                segment, default_tokens = split[0], split[2]
            name = _declarator_name(segment)
            if name is None:
                raise self._error(segment[-1], "无法识别函数参数名")
            if default_tokens is not None:
                rendered.append(f"{name}={self._translate_expr(default_tokens)}")
            else:
                rendered.append(name)
        return ", ".join(rendered)

    # ------------------------------------------------------------- expressions
    def _translate_expr(self, tokens: list[CppToken]) -> str:
        if not tokens:
            return ""
        question = _find_top_level_token(tokens, "?")
        if question is not None:
            colon = _find_top_level_token(tokens[question + 1 :], ":")
            if colon is not None:
                colon_index = question + 1 + colon
                condition = self._translate_expr(tokens[:question])
                yes = self._translate_expr(tokens[question + 1 : colon_index])
                no = self._translate_expr(tokens[colon_index + 1 :])
                return f"({yes} if {condition} else {no})"

        pieces: list[str] = []
        index = 0
        count = len(tokens)
        while index < count:
            token = tokens[index]
            text = token.text
            if text in {"true", "false", "NULL", "nullptr"} and token.kind == "id":
                pieces.append(
                    {"true": "True", "false": "False", "NULL": "None", "nullptr": "None"}[text]
                )
                index += 1
                continue
            if (
                token.kind == "id"
                and index + 4 < count
                and tokens[index + 1].text == "."
                and tokens[index + 2].text in {"size", "length"}
                and tokens[index + 3].text == "("
                and tokens[index + 4].text == ")"
            ):
                pieces.append(f"len({text})")
                index += 5
                continue
            if text == "." and index + 2 < count and tokens[index + 1].text == "cast":
                cursor = index + 2
                if tokens[cursor].text == "<":
                    end = _skip_template_args(tokens, cursor)
                    if (
                        end is not None
                        and end + 1 < count
                        and tokens[end].text == "("
                        and tokens[end + 1].text == ")"
                    ):
                        index = end + 2
                        continue
            if (
                text == "std"
                and token.kind == "id"
                and index + 2 < count
                and tokens[index + 1].text == "::"
                and tokens[index + 2].kind == "id"
            ):
                member = tokens[index + 2].text
                cursor = index + 3
                template_end = cursor
                if cursor < count and tokens[cursor].text == "<":
                    end = _skip_template_args(tokens, cursor)
                    if end is not None:
                        template_end = end
                if (
                    member in {"vector", "deque", "list", "array", "set", "unordered_set"}
                    and template_end < count
                    and tokens[template_end].text == "{"
                ):
                    close = _find_matching(tokens, template_end, "{", "}")
                    if close is not None:
                        items = self._translate_brace_list(tokens[template_end + 1 : close])
                        if member in {"set", "unordered_set"}:
                            pieces.append("{" + items[1:-1] + "}" if items != "[]" else "set()")
                        else:
                            pieces.append(items)
                        index = close + 1
                        continue
                if member in {"string", "to_string"}:
                    pieces.append("str")
                    index += 3
                    continue
                pieces.append(member)
                index += 3
                continue
            if (
                text == "py"
                and token.kind == "id"
                and index + 4 < count
                and tokens[index + 1].text == "::"
                and tokens[index + 2].text == "call"
                and tokens[index + 3].text == "("
                and tokens[index + 4].kind == "str"
            ):
                close = _find_matching(tokens, index + 3, "(", ")")
                if close is not None:
                    function_name = _unquote(tokens[index + 4].text)
                    arg_tokens = tokens[index + 5 : close]
                    if arg_tokens and arg_tokens[0].text == ",":
                        arg_tokens = arg_tokens[1:]
                    args_text = self._translate_expr(arg_tokens) if arg_tokens else ""
                    pieces.append(
                        f"{function_name}({args_text})" if args_text else f"{function_name}()"
                    )
                    index = close + 1
                    continue
            if text in {"++", "--"} and index + 1 < count and tokens[index + 1].kind == "id":
                name = tokens[index + 1].text
                sign = "+" if text == "++" else "-"
                pieces.append(f"({name} := {name} {sign} 1)")
                index += 2
                continue
            if token.kind == "id" and index + 1 < count and tokens[index + 1].text in {"++", "--"}:
                operator = tokens[index + 1].text
                sign = "+" if operator == "++" else "-"
                inverse = "-" if operator == "++" else "+"
                pieces.append(f"({text} := {text} {sign} 1) {inverse} 1")
                index += 2
                continue
            if text == "{":
                close = _find_matching(tokens, index, "{", "}")
                if close is not None:
                    pieces.append(self._translate_brace_list(tokens[index + 1 : close]))
                    index = close + 1
                    continue
            pieces.append(
                {
                    "!": "not",
                    "&&": "and",
                    "||": "or",
                    "->": ".",
                    "::": ".",
                }.get(text, text)
            )
            index += 1
        return " ".join(pieces)


# ------------------------------------------------------------------ utilities
def _plain_assignment_target(text: str) -> str | None:
    """Return the target name of a plain assignment line, if any."""
    match = re.match(
        r"^([A-Za-z_]\w*)\s*(?:\+|-|\*|/|%|<<|>>|&|\||\^)?=(?!=)",
        text,
    )
    if match is None:
        return None
    return match.group(1)


def _function_param_names(header: str) -> set[str]:
    """Extract parameter names from a generated ``def name(params):`` header."""
    open_index = header.find("(")
    close_index = header.rfind(")")
    if open_index < 0 or close_index <= open_index:
        return set()
    params = header[open_index + 1 : close_index]
    names: set[str] = set()
    for part in params.split(","):
        candidate = part.split("=", 1)[0].strip()
        if _is_identifier(candidate):
            names.add(candidate)
    return names


def _implicit_break(last: CppToken, next_token: CppToken) -> bool:
    if last.text in {"++", "--"}:
        return True
    if last.text in _CONTINUE_PREV:
        return False
    if next_token.text in _CONTINUE_NEXT:
        return False
    return True


def _skip_template_args(tokens: list[CppToken], start: int) -> int | None:
    depth = 0
    for index in range(start, len(tokens)):
        text = tokens[index].text
        if text == "<":
            depth += 1
        elif text == ">":
            depth -= 1
            if depth == 0:
                return index + 1
        elif text == ">>":
            depth -= 2
            if depth <= 0:
                return index + 1
        elif text in {";", "{", "}"}:
            return None
    return None


def _find_matching(
    tokens: list[CppToken],
    open_index: int,
    open_text: str,
    close_text: str,
) -> int | None:
    depth = 0
    for index in range(open_index, len(tokens)):
        text = tokens[index].text
        if text == open_text:
            depth += 1
        elif text == close_text:
            depth -= 1
            if depth == 0:
                return index
    return None


def _split_top_level(
    tokens: list[CppToken],
    separator: str,
    *,
    angle_aware: bool = False,
) -> list[list[CppToken]]:
    parts: list[list[CppToken]] = []
    current: list[CppToken] = []
    depth = 0
    angle = 0
    for index, token in enumerate(tokens):
        text = token.text
        if angle_aware and text == "<" and _looks_like_template_open(tokens, index):
            angle += 1
            current.append(token)
            continue
        if angle_aware and angle > 0:
            if text == ">":
                angle -= 1
            elif text == ">>":
                angle = max(0, angle - 2)
            current.append(token)
            continue
        if text in {"(", "[", "{"}:
            depth += 1
        elif text in {")", "]", "}"}:
            depth = max(0, depth - 1)
        elif depth == 0 and angle == 0 and text == separator:
            parts.append(current)
            current = []
            continue
        current.append(token)
    parts.append(current)
    return parts


def _looks_like_template_open(tokens: list[CppToken], index: int) -> bool:
    if index <= 0:
        return False
    previous = tokens[index - 1]
    return previous.kind == "id" and previous.text in _TEMPLATE_TYPES


def _find_top_level_token(tokens: list[CppToken], text: str) -> int | None:
    depth = 0
    for index, token in enumerate(tokens):
        if token.text in {"(", "[", "{"}:
            depth += 1
        elif token.text in {")", "]", "}"}:
            depth = max(0, depth - 1)
        elif depth == 0 and token.text == text:
            return index
    return None


def _find_top_level_assignment(
    tokens: list[CppToken],
) -> tuple[list[CppToken], str, list[CppToken]] | None:
    depth = 0
    for index, token in enumerate(tokens):
        if token.text in {"(", "[", "{"}:
            depth += 1
        elif token.text in {")", "]", "}"}:
            depth = max(0, depth - 1)
        elif depth == 0 and token.text in _ASSIGN_OPS:
            return tokens[:index], token.text, tokens[index + 1 :]
    return None


def _is_type_spec(tokens: list[CppToken]) -> bool:
    if not tokens:
        return False
    index = 0
    count = len(tokens)
    saw_type = False
    while index < count:
        token = tokens[index]
        text = token.text
        if token.kind == "id" and text in _QUALIFIERS:
            index += 1
            continue
        if text in {"*", "&", "&&"}:
            index += 1
            continue
        if text == "std" and index + 2 < count and tokens[index + 1].text == "::":
            member = tokens[index + 2]
            if member.kind != "id" or member.text not in (_TYPE_ATOMS | _CONTAINERS):
                return False
            index += 3
            saw_type = True
        elif token.kind == "id" and text in (_TYPE_ATOMS | _CONTAINERS):
            index += 1
            saw_type = True
        else:
            return False
        if index < count and tokens[index].text == "<":
            end = _skip_template_args(tokens, index)
            if end is None:
                return False
            index = end
    return saw_type


def _parse_decl_lhs(tokens: list[CppToken]) -> tuple[str, list[CppToken]] | None:
    if len(tokens) < 2:
        return None
    name_token = tokens[-1]
    if name_token.kind != "id":
        return None
    type_tokens = tokens[:-1]
    if not _is_type_spec(type_tokens):
        return None
    return name_token.text, type_tokens


def _declarator_name(tokens: list[CppToken]) -> str | None:
    identifiers = [token for token in tokens if token.kind == "id"]
    if not identifiers:
        return None
    return identifiers[-1].text


def _param_names(tokens: list[CppToken]) -> set[str]:
    if not tokens or (len(tokens) == 1 and tokens[0].text == "void"):
        return set()
    names: set[str] = set()
    for segment in _split_top_level(tokens, ",", angle_aware=True):
        if not segment:
            continue
        split = _find_top_level_assignment(segment)
        left = split[0] if split is not None and split[1] == "=" else segment
        name = _declarator_name(left)
        if name is not None:
            names.add(name)
    return names


def _type_category(tokens: list[CppToken]) -> str:
    names = {token.text for token in tokens if token.kind == "id"}
    if names & _CONTAINERS:
        return "container"
    if "bool" in names:
        return "bool"
    if names & {"float", "double"}:
        return "float"
    if "string" in names:
        return "string"
    if names & _PYTHON_INT_TYPES:
        return "int"
    if "char" in names:
        return "char"
    if "auto" in names:
        return "auto"
    return "other"


def _default_value(type_tokens: list[CppToken]) -> str:
    category = _type_category(type_tokens)
    if category == "int":
        return "0"
    if category == "float":
        return "0.0"
    if category == "bool":
        return "False"
    if category == "string":
        return '""'
    if category == "char":
        return '""'
    names = {token.text for token in type_tokens if token.kind == "id"}
    if names & {"map", "unordered_map", "set", "unordered_set"}:
        return "{}"
    if names & {"vector", "deque", "list", "array"}:
        return "[]"
    return "None"


def _infer_literal_type(tokens: list[CppToken] | None) -> str | None:
    if not tokens or len(tokens) != 1:
        return None
    token = tokens[0]
    if token.kind == "num":
        lower = token.text.lower()
        if lower.startswith("0x"):
            return "int"
        return "float" if any(char in token.text for char in ".eE") else "int"
    if token.kind == "str":
        return "string" if token.text.startswith('"') else "char"
    if token.text in {"true", "false"}:
        return "bool"
    return None


def _is_identifier(text: str) -> bool:
    return (
        bool(text)
        and (text[0].isalpha() or text[0] == "_")
        and all(char.isalnum() or char == "_" for char in text)
    )


def _is_zero_literal(tokens: list[CppToken]) -> bool:
    if len(tokens) == 1 and tokens[0].kind == "num" and tokens[0].text == "0":
        return True
    return len(tokens) == 1 and tokens[0].text in {"false", "NULL", "nullptr"}


def _step_for(step: list[CppToken], name: str) -> str | None:
    if len(step) == 2 and step[0].text == name and step[1].text == "++":
        return "1"
    if len(step) == 2 and step[0].text == name and step[1].text == "--":
        return "-1"
    if len(step) == 2 and step[0].text == "++" and step[1].text == name:
        return "1"
    if len(step) == 2 and step[0].text == "--" and step[1].text == name:
        return "-1"
    split = _find_top_level_assignment(step)
    if split is None or split[1] not in {"+=", "-="}:
        return None
    lhs, operator, rhs = split
    if len(lhs) != 1 or lhs[0].text != name:
        return None
    rhs_text = " ".join(token.text for token in rhs)
    if operator == "+=":
        return rhs_text
    return f"-({rhs_text})"


def _condition_for(
    condition: list[CppToken],
    name: str,
) -> tuple[str, bool] | None:
    if len(condition) < 3 or condition[0].text != name:
        return None
    operator = condition[1].text
    rhs = condition[2:]
    if operator not in {"<", "<=", ">", ">=", "!="}:
        return None
    rhs_text = " ".join(token.text for token in rhs)
    if operator in {"<", "!=", ">"}:
        return rhs_text, False
    return rhs_text, True


def _stream_start(tokens: list[CppToken]) -> tuple[str, int] | None:
    texts = [token.text for token in tokens]
    if texts[:3] == ["std", "::", "cout"]:
        return "cout", 3
    if texts[:3] == ["std", "::", "cin"]:
        return "cin", 3
    if texts[:1] == ["cout"]:
        return "cout", 1
    if texts[:1] == ["cin"]:
        return "cin", 1
    return None


def _is_endl(tokens: list[CppToken]) -> bool:
    texts = [token.text for token in tokens]
    return texts in (["endl"], ["std", "::", "endl"])


def _is_stream_manipulator(tokens: list[CppToken]) -> bool:
    texts = [token.text for token in tokens]
    return texts in (
        ["flush"],
        ["std", "::", "flush"],
        ["ends"],
        ["std", "::", "ends"],
    )


def _print_call(args: list[str], *, newline: bool) -> str:
    if not args:
        return "print()"
    if newline:
        if len(args) == 1:
            return f"print({args[0]})"
        return f'print({", ".join(args)}, sep="")'
    if len(args) == 1:
        return f'print({args[0]}, end="")'
    return f'print({", ".join(args)}, sep="", end="")'


def _unquote(text: str) -> str:
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        return text[1:-1]
    return text


__all__ = [
    "CppToken",
    "tokenize_cpp",
    "transpile_cpp_host",
]
