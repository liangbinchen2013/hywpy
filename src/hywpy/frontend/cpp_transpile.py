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

import ast
import copy
import re
from collections.abc import Mapping
from contextlib import contextmanager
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
    "**",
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
        "string_view",
        "function",
        "FILE",
        "ifstream",
        "ofstream",
        "fstream",
        "istringstream",
        "ostringstream",
        "stringstream",
        "mt19937",
        "uniform_int_distribution",
        "uniform_real_distribution",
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
        "multiset",
        "unordered_multiset",
        "map",
        "unordered_map",
        "multimap",
        "pair",
        "tuple",
        "optional",
        "queue",
        "stack",
        "priority_queue",
        "bitset",
    }
)
_TEMPLATE_TYPES = _CONTAINERS
_CONTAINER_FACTORY = {
    "vector": "_hywpy_vec",
    "deque": "_hywpy_deque",
    "list": "_hywpy_list",
    "array": "_hywpy_vec",
    "set": "_hywpy_set",
    "unordered_set": "_hywpy_unordered_set",
    "multiset": "_hywpy_multiset",
    "unordered_multiset": "_hywpy_unordered_multiset",
    "map": "_hywpy_map",
    "unordered_map": "_hywpy_unordered_map",
    "multimap": "_hywpy_multimap",
    "queue": "_hywpy_queue",
    "stack": "_hywpy_stack",
    "priority_queue": "_hywpy_priority_queue",
    "bitset": "_hywpy_bitset",
}
_STREAM_KINDS = frozenset(
    {
        "ifstream",
        "ofstream",
        "fstream",
        "istringstream",
        "ostringstream",
        "stringstream",
    }
)
_RANDOM_TYPES = frozenset(
    {
        "mt19937",
        "mt19937_64",
        "uniform_int_distribution",
        "uniform_real_distribution",
    }
)


def _is_random_type(tokens: list[CppToken]) -> bool:
    return any(token.kind == "id" and token.text in _RANDOM_TYPES for token in tokens)


def _random_factory(tokens: list[CppToken]) -> str:
    names = {token.text for token in tokens if token.kind == "id"}
    if names & {"mt19937", "mt19937_64"}:
        return "_hywpy_mt19937"
    if "uniform_real_distribution" in names:
        return "_hywpy_uniform_real"
    return "_hywpy_uniform_int"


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


def _math_attr(name: str) -> str:
    return f"__import__('math').{name}"


_MATH_FUNCTIONS = {
    "sqrt": "sqrt",
    "cbrt": "cbrt",
    "pow": "pow",
    "fabs": "fabs",
    "floor": "floor",
    "ceil": "ceil",
    "round": "round",
    "trunc": "trunc",
    "sin": "sin",
    "cos": "cos",
    "tan": "tan",
    "asin": "asin",
    "acos": "acos",
    "atan": "atan",
    "atan2": "atan2",
    "sinh": "sinh",
    "cosh": "cosh",
    "tanh": "tanh",
    "log": "log",
    "log2": "log2",
    "log10": "log10",
    "exp": "exp",
    "fmod": "fmod",
    "hypot": "hypot",
    "inf": None,
}
_STD_RUNTIME_FUNCTIONS = {
    "string_view": "_hywpy_string_view",
    "make_pair": "_hywpy_make_pair",
    "make_tuple": "_hywpy_tuple",
    "tie": "_hywpy_tuple",
    "strlen": "_hywpy_strlen",
    "strstr": "_hywpy_strstr",
    "strchr": "_hywpy_strchr",
    "strrchr": "_hywpy_strrchr",
    "strtok": "_hywpy_strtok",
    "strcmp": "_hywpy_strcmp",
    "strncmp": "_hywpy_strncmp",
    "strcpy": "_hywpy_strcpy",
    "strncpy": "_hywpy_strncpy",
    "strcat": "_hywpy_strcat",
    "memset": "_hywpy_memset",
    "memcpy": "_hywpy_memcpy",
    "isdigit": "_hywpy_isdigit",
    "isalpha": "_hywpy_isalpha",
    "isalnum": "_hywpy_isalnum",
    "isspace": "_hywpy_isspace",
    "isupper": "_hywpy_isupper",
    "islower": "_hywpy_islower",
    "tolower": "_hywpy_tolower",
    "toupper": "_hywpy_toupper",
    "atoi": "_hywpy_atoi",
    "atol": "_hywpy_atoi",
    "atoll": "_hywpy_atoll",
    "atof": "_hywpy_atof",
    "stoi": "_hywpy_atoi",
    "stol": "_hywpy_atoi",
    "stoll": "_hywpy_atoll",
    "stod": "_hywpy_atof",
    "stof": "_hywpy_atof",
    "fopen": "_hywpy_fopen",
    "fclose": "_hywpy_fclose",
    "fprintf": "_hywpy_fprintf",
    "fputs": "_hywpy_fputs",
    "fgets": "_hywpy_fgets",
    "fread": "_hywpy_fread",
    "fwrite": "_hywpy_fwrite",
    "puts": "_hywpy_fputs",
    "sprintf": "_hywpy_sprintf",
    "snprintf": "_hywpy_sprintf",
    "Sleep": "_hywpy_sleep_ms",
    "sleep": "_hywpy_sleep_seconds",
    "usleep": "_hywpy_sleep_us",
    "rand": "_hywpy_rand",
    "srand": "_hywpy_srand",
    "system": "_hywpy_system",
    "getenv": "_hywpy_getenv",
    "clock": "_hywpy_clock",
    "time": "_hywpy_time",
    "exit": "_hywpy_exit",
    "_Exit": "_hywpy_exit",
    "abort": "_hywpy_exit",
    "assert": "_hywpy_assert",
    "__gcd": "_hywpy_gcd",
    "gcd": "_hywpy_gcd",
    "lcm": "_hywpy_lcm",
    "reverse": "_hywpy_reverse",
    "swap": None,
    "runtime_error": "_hywpy_make_error",
    "logic_error": "_hywpy_make_error",
    "out_of_range": "_hywpy_make_error",
    "invalid_argument": "_hywpy_make_error",
    "overflow_error": "_hywpy_make_error",
    "underflow_error": "_hywpy_make_error",
    "domain_error": "_hywpy_make_error",
    "length_error": "_hywpy_make_error",
    "range_error": "_hywpy_make_error",
}
_ALGORITHM_CALLS = {
    "lower_bound": "_hywpy_lower_bound",
    "upper_bound": "_hywpy_upper_bound",
    "accumulate": "_hywpy_accumulate",
    "fill": "_hywpy_fill",
    "reverse": "_hywpy_reverse",
    "count": "_hywpy_count",
    "find": "_hywpy_find",
    "unique": "_hywpy_unique",
    "next_permutation": "_hywpy_next_permutation",
    "prev_permutation": "_hywpy_prev_permutation",
    "iota": "_hywpy_iota",
    "max_element": "_hywpy_max_element",
    "min_element": "_hywpy_min_element",
    "nth_element": "_hywpy_nth_element",
    "partial_sort": "_hywpy_partial_sort",
    "inplace_merge": "_hywpy_inplace_merge",
    "rotate": "_hywpy_rotate",
    "merge": "_hywpy_merge",
}
_BUILTIN_CONSTANTS = {
    "INT_MAX": "2147483647",
    "INT_MIN": "(-2147483648)",
    "UINT_MAX": "4294967295",
    "LONG_LONG_MAX": "9223372036854775807",
    "LONG_LONG_MIN": "(-9223372036854775807 - 1)",
    "LLONG_MAX": "9223372036854775807",
    "LLONG_MIN": "(-9223372036854775808)",
    "EOF": "(-1)",
    "CLOCKS_PER_SEC": "1000",
    "RAND_MAX": "32767",
    "M_PI": "__import__('math').pi",
    "M_E": "__import__('math').e",
    "M_LN2": "__import__('math').log(2)",
    "M_SQRT2": "__import__('math').sqrt(2)",
}


@dataclass(frozen=True)
class CppToken:
    """A token of the supported C++ subset."""

    kind: str
    text: str
    line: int
    column: int


def _rt_attr(name: str) -> str:
    return f"__import__('hywpy.runtime', fromlist=['{name}']).{name}"


def _rt_call(name: str, *args: str) -> str:
    joined = ", ".join(args)
    return f"{_rt_attr(name)}({joined})"


def _ios_flag_expression(flag: str) -> str | None:
    if flag in {"beg", "cur", "end"}:
        return {"beg": "0", "cur": "1", "end": "2"}[flag]
    if flag in {"in", "out", "app", "ate", "trunc", "binary"}:
        return _rt_call("_hywpy_ios_flag", repr(flag))
    return None


def _builtin_attr(name: str) -> str:
    return f"__import__('builtins').{name}"


@dataclass(frozen=True)
class _RawPython:
    """Python source lines injected at a given source line."""

    line: int
    order: int
    lines: tuple[tuple[int, str], ...]
    auto_globals: bool = False


@dataclass
class _OutLine:
    text: str
    orig_line: int
    level: int
    raw: bool = False
    declared: tuple[str, ...] = ()
    inline: bool = False


@dataclass(frozen=True)
class _ClassField:
    """A field declared inside a dialect ``class`` / ``struct`` body."""

    name: str
    type_tokens: list[CppToken]
    default_tokens: list[CppToken] | None
    line: int
    is_static: bool = False


_ACCESS_LABELS = frozenset({"public", "private", "protected"})
_METHOD_MODIFIERS = frozenset(
    {"virtual", "inline", "static", "explicit", "constexpr", "friend", "extern"}
)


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


def _preprocess_conditional_compilation(source: str) -> str:
    """Evaluate simple #if/#ifdef/#ifndef/#elif/#else/#endif blocks.

    Inactive lines are replaced with blank lines so line numbers in the
    transpiled output still match the original source.
    """
    lines = source.splitlines(keepends=True)
    if not any(re.match(r"^\s*#\s*(?:if|ifdef|ifndef|elif|else|endif)\b", line) for line in lines):
        return source

    def line_ending(line: str) -> str:
        if line.endswith("\r\n"):
            return "\r\n"
        if line.endswith("\n"):
            return "\n"
        return ""

    def active() -> bool:
        return not stack or stack[-1]["active"]

    def evaluate(expression: str) -> bool:
        text = expression.split("//", 1)[0].strip()
        text = re.sub(
            r"\bdefined\s*\(\s*([A-Za-z_]\w*)\s*\)",
            lambda match: "1" if match.group(1) in macros else "0",
            text,
        )
        text = re.sub(
            r"\bdefined\s+([A-Za-z_]\w*)",
            lambda match: "1" if match.group(1) in macros else "0",
            text,
        )
        for _ in range(20):
            changed = False

            def replace_name(match: re.Match[str]) -> str:
                nonlocal changed
                name = match.group(0)
                if name in {"and", "or", "not", "True", "False"}:
                    return name
                if name in macros:
                    changed = True
                    return f"({macros[name]})"
                return "0"

            text = re.sub(r"\b[A-Za-z_]\w*\b", replace_name, text)
            if not changed:
                break
        text = re.sub(r"\b(\d+)(?:[uUlL]+)\b", r"\1", text)
        text = text.replace("&&", " and ").replace("||", " or ")
        text = re.sub(r"!(?!=)", " not ", text)
        text = text.replace("true", "True").replace("false", "False")
        try:
            return bool(eval(text, {"__builtins__": {}}, {}))
        except Exception:
            return False

    stack: list[dict[str, bool]] = []
    macros: dict[str, str] = {}
    output: list[str] = []
    index = 0
    while index < len(lines):
        raw_line = lines[index]
        content = raw_line.rstrip("\r\n")
        consumed = [raw_line]
        logical = content
        while logical.rstrip().endswith("\\") and index + len(consumed) < len(lines):
            logical = logical.rstrip()[:-1]
            next_line = lines[index + len(consumed)]
            consumed.append(next_line)
            logical += next_line.rstrip("\r\n")
        index += len(consumed)
        blank_lines = [line_ending(line) for line in consumed]

        match = re.match(r"^\s*#\s*([A-Za-z_]\w*)\b(.*)$", logical)
        directive = match.group(1) if match else ""
        argument = match.group(2).strip() if match else ""
        if directive in {"if", "ifdef", "ifndef"}:
            parent_active = active()
            if directive == "if":
                condition = evaluate(argument) if parent_active else False
            else:
                name = argument.split()[0] if argument.split() else ""
                condition = (name in macros) if directive == "ifdef" else (name not in macros)
                condition = condition and parent_active
            stack.append(
                {
                    "parent": parent_active,
                    "active": parent_active and condition,
                    "taken": parent_active and condition,
                    "else_seen": False,
                }
            )
            output.extend(blank_lines)
            continue
        if directive == "elif":
            if stack:
                frame = stack[-1]
                condition = evaluate(argument) if frame["parent"] and not frame["taken"] else False
                frame["active"] = frame["parent"] and not frame["taken"] and condition
                if frame["active"]:
                    frame["taken"] = True
            output.extend(blank_lines)
            continue
        if directive == "else":
            if stack:
                frame = stack[-1]
                frame["active"] = frame["parent"] and not frame["taken"]
                frame["taken"] = True
                frame["else_seen"] = True
            output.extend(blank_lines)
            continue
        if directive == "endif":
            if stack:
                stack.pop()
            output.extend(blank_lines)
            continue
        if not active():
            output.extend(blank_lines)
            continue
        if directive == "define":
            define_match = re.match(r"^([A-Za-z_]\w*)(\([^)]*\))?\s*(.*)$", argument)
            if define_match:
                name = define_match.group(1)
                value = define_match.group(3).strip()
                if define_match.group(2):
                    macros[name] = "1"
                elif value:
                    macros[name] = value
                else:
                    macros[name] = "1"
        elif directive == "undef":
            name = argument.split()[0] if argument.split() else ""
            macros.pop(name, None)
        output.extend(consumed if not consumed else [line for line in consumed])
    return "".join(output)


def transpile_cpp_host(
    module: Module,
    *,
    block_codes: Mapping[EmbedBlock, str] | None = None,
) -> GeneratedPython:
    """Transpile a C++-host module into executable Python source."""
    if module.host != "cpp":
        raise ValueError("仅支持 C++ 宿主模块转译为 Python")
    preprocessed_source = _preprocess_conditional_compilation(module.source)
    if preprocessed_source != module.source:
        from hywpy.frontend.parser import parse as parse_source

        module = parse_source(
            preprocessed_source,
            host="cpp",
            filename=module.source_path,
        )
    raw_host = _host_code_with_gaps(module)
    extraction = extract_inline_python(raw_host)
    host_code = _interpolate_host_code(module, extraction.host_code)
    inline_functions = _interpolate_inline_functions(module, extraction.functions)
    raw_blocks = _collect_raw_python(module, inline_functions, block_codes)
    tokens = tokenize_cpp(host_code)
    transpiler = _Transpiler(module, tokens, raw_blocks)
    return transpiler.run()


_INLINE_VAR_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


def _interpolate_host_code(module: Module, host_code: str) -> str:
    if "$" not in host_code:
        return host_code
    from hywpy.frontend.interpolation import (
        collect_cpp_bindings,
        format_python_literal,
        mask_comments,
    )

    bindings = collect_cpp_bindings(module.host_code)

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        line = host_code[: match.start()].count("\n") + 1
        last_newline = host_code.rfind("\n", 0, match.start())
        column = match.start() - last_newline
        if name not in bindings.declared:
            raise HywpyError(
                "E2001",
                f"未声明的宿主变量 '${name}'",
                hint="请先在 C++ 宿主顶层声明该变量（例如 typed const 或字面量赋值）",
                span=SourceSpan(
                    file=module.source_path,
                    line=line,
                    column=column,
                    length=len(match.group(0)),
                    source_line=module.source_line(line),
                ),
            )
        if name not in bindings.literals:
            raise HywpyError(
                "E2002",
                f"宿主变量 '${name}' 不是编译期字面量，无法插值",
                hint="请把该变量改为顶层字面量声明",
                span=SourceSpan(
                    file=module.source_path,
                    line=line,
                    column=column,
                    length=len(match.group(0)),
                    source_line=module.source_line(line),
                ),
            )
        return format_python_literal(bindings.literals[name])

    masked = mask_comments(host_code, "cpp")
    parts: list[str] = []
    last = 0
    for match in _INLINE_VAR_RE.finditer(masked):
        parts.append(host_code[last : match.start()])
        parts.append(replace(match))
        last = match.end()
    parts.append(host_code[last:])
    return "".join(parts)


def _interpolate_inline_functions(
    module: Module,
    functions: tuple[InlinePythonFunction, ...],
) -> tuple[InlinePythonFunction, ...]:
    """Interpolate ``$var`` references inside inline Python functions."""
    if not functions or "$" not in "".join(function.code for function in functions):
        return functions
    from hywpy.frontend.interpolation import (
        collect_cpp_bindings,
        format_python_literal,
        mask_comments,
    )

    bindings = collect_cpp_bindings(module.host_code)
    result: list[InlinePythonFunction] = []
    for function in functions:
        current = function

        def replace(match: re.Match[str], current: InlinePythonFunction = current) -> str:
            name = match.group(1)
            if name not in bindings.declared:
                line = current.line + current.code[: match.start()].count("\n")
                column = current.column + match.start()
                raise HywpyError(
                    "E2001",
                    f"未声明的宿主变量 '${name}'（内联 Python def '{current.name}'）",
                    hint="请先在 C++ 宿主顶层声明该变量（例如 typed const 或字面量赋值）",
                    span=SourceSpan(
                        file=module.source_path,
                        line=line,
                        column=column,
                        length=len(match.group(0)),
                        source_line=module.source_line(line),
                    ),
                )
            if name not in bindings.literals:
                line = current.line + current.code[: match.start()].count("\n")
                column = current.column + match.start()
                raise HywpyError(
                    "E2002",
                    f"宿主变量 '${name}' 不是编译期字面量，无法插值到内联 Python def",
                    hint="请把该变量改为顶层字面量声明",
                    span=SourceSpan(
                        file=module.source_path,
                        line=line,
                        column=column,
                        length=len(match.group(0)),
                        source_line=module.source_line(line),
                    ),
                )
            return format_python_literal(bindings.literals[name])

        masked = mask_comments(function.code, "python")
        parts: list[str] = []
        last = 0
        for match in _INLINE_VAR_RE.finditer(masked):
            parts.append(function.code[last : match.start()])
            parts.append(replace(match))
            last = match.end()
        parts.append(function.code[last:])
        code = "".join(parts)
        if code != function.code:
            result.append(
                InlinePythonFunction(
                    name=function.name,
                    code=code,
                    line=function.line,
                    column=function.column,
                    indent_width=function.indent_width,
                )
            )
        else:
            result.append(function)
    return tuple(result)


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
        raw_blocks.append(
            _RawPython(
                line=function.line,
                order=order,
                lines=lines,
                auto_globals=True,
            )
        )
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
        self._var_containers: dict[str, str] = {}
        self._cin_imported = False
        self._sys_imported = False
        self._scope_aliases: list[dict[str, str]] = [{}]
        self._block_depth = 0
        self._scope_counter = 0
        self._field_scopes: list[dict[str, str]] = []
        self._local_name_scopes: list[set[str]] = []
        self._stream_vars: dict[str, str] = {}
        self._pointer_targets: dict[str, str] = {}
        self._iterator_targets: dict[str, str] = {}
        self._pending_lambda_preludes: list[tuple[int, str, int]] = []
        self._loop_depth = 0
        self._switch_depth = 0
        self._break_stack: list[str] = []
        self._macros: dict[str, str] = {}
        self._function_macros: dict[str, tuple[list[str], list[CppToken]]] = {}
        self._expanding_macros: set[str] = set()
        self._collect_simple_macros(module.source)
        self._collect_function_macros(module.source)
        self._tokens = self._expand_function_macro_tokens(tokens)
        self._tokens = self._expand_type_aliases(self._tokens)
        self._known_classes: set[str] = set()
        self._enum_names: set[str] = set()
        active_tokens = self._tokens
        for index, token in enumerate(active_tokens[:-1]):
            if token.text in {"class", "struct"} and active_tokens[index + 1].kind == "id":
                self._known_classes.add(active_tokens[index + 1].text)
            if token.text == "enum":
                cursor = index + 1
                if cursor < len(active_tokens) and active_tokens[cursor].text in {
                    "class",
                    "struct",
                }:
                    cursor += 1
                if cursor < len(active_tokens) and active_tokens[cursor].kind == "id":
                    self._known_classes.add(active_tokens[cursor].text)
                    self._enum_names.add(active_tokens[cursor].text)
        raw_text = "\n".join(text for raw in raw_blocks for _, text in raw.lines)
        shadowed = set(re.findall(r"\bdef\s+([A-Za-z_]\w*)\s*\(", raw_text))
        builtin_names = {"print", "abs", "max", "min", "str", "len"}
        for index, token in enumerate(active_tokens[:-1]):
            if (
                token.kind == "id"
                and token.text in builtin_names
                and active_tokens[index + 1].text == "("
            ):
                shadowed.add(token.text)
        self._shadowed_builtins = shadowed

    def _expand_type_aliases(self, tokens: list[CppToken]) -> list[CppToken]:
        aliases: dict[str, list[CppToken]] = {}
        cleaned: list[CppToken] = []
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if token.text == "typedef":
                cursor = index + 1
                while cursor < len(tokens) and tokens[cursor].text != ";":
                    if tokens[cursor].line > token.line and cursor > index + 1:
                        break
                    cursor += 1
                declaration = tokens[index + 1 : cursor]
                if len(declaration) >= 2 and declaration[-1].kind == "id":
                    aliases[declaration[-1].text] = declaration[:-1]
                index = (
                    cursor + 1 if cursor < len(tokens) and tokens[cursor].text == ";" else cursor
                )
                continue
            if (
                token.text == "using"
                and index + 3 < len(tokens)
                and tokens[index + 1].kind == "id"
                and tokens[index + 2].text == "="
            ):
                cursor = index + 3
                depth = 0
                while cursor < len(tokens):
                    current_text = tokens[cursor].text
                    if current_text in {"<", "(", "["}:
                        depth += 1
                    elif current_text in {">", ")", "]"}:
                        depth = max(0, depth - 1)
                    elif current_text == ">>":
                        depth = max(0, depth - 2)
                    if depth == 0 and current_text == ";":
                        break
                    if (
                        depth == 0
                        and cursor > index + 3
                        and tokens[cursor].line > tokens[cursor - 1].line
                    ):
                        break
                    cursor += 1
                base = tokens[index + 3 : cursor]
                if base:
                    aliases[tokens[index + 1].text] = base
                if cursor < len(tokens) and tokens[cursor].text == ";":
                    cursor += 1
                index = cursor
                continue
            cleaned.append(token)
            index += 1
        if not aliases:
            return cleaned

        def expand(token: CppToken, seen: frozenset[str]) -> list[CppToken]:
            if token.kind == "id" and token.text in aliases and token.text not in seen:
                result: list[CppToken] = []
                for part in aliases[token.text]:
                    replacement = CppToken(part.kind, part.text, token.line, token.column)
                    if part.kind == "id" and part.text in aliases:
                        result.extend(expand(replacement, seen | {token.text}))
                    else:
                        result.append(replacement)
                return result
            return [token]

        expanded: list[CppToken] = []
        for token in cleaned:
            expanded.extend(expand(token, frozenset()))
        return expanded

    def _collect_simple_macros(self, source: str) -> None:
        reserved = (
            _TYPE_ATOMS
            | _CONTAINERS
            | _QUALIFIERS
            | {"int", "long", "short", "unsigned", "signed", "true", "false", "nullptr"}
        )
        for match in re.finditer(
            r"(?m)^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)[ \t]+(.+?)[ \t]*$",
            source,
        ):
            name = match.group(1)
            value = match.group(2).strip()
            if name in reserved or "(" in name or not value or "#" in value:
                continue
            if "//" in value:
                value = value.split("//", 1)[0].rstrip()
            if not value:
                continue
            self._macros[name] = value

    def _collect_function_macros(self, source: str) -> None:
        reserved = (
            _TYPE_ATOMS
            | _CONTAINERS
            | _QUALIFIERS
            | {"int", "long", "short", "unsigned", "signed", "true", "false", "nullptr"}
        )
        lines = source.splitlines()
        index = 0
        while index < len(lines):
            line = lines[index]
            while line.endswith("\\") and index + 1 < len(lines):
                index += 1
                line = line[:-1] + lines[index]
            index += 1
            match = re.match(
                r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)\(([^)]*)\)[ \t]*(.*?)[ \t]*$",
                line,
            )
            if match is None:
                continue
            name, params_text, body_text = match.groups()
            if name in reserved or not body_text or "#" in body_text:
                continue
            if "//" in body_text:
                body_text = body_text.split("//", 1)[0].rstrip()
            if not body_text:
                continue
            params = [part.strip() for part in params_text.split(",") if part.strip()]
            if any(not _is_identifier(param) for param in params):
                continue
            if len(set(params)) != len(params):
                continue
            self._function_macros[name] = (params, tokenize_cpp(body_text))

    def _expand_function_macro_tokens(
        self,
        tokens: list[CppToken],
        active: frozenset[str] = frozenset(),
    ) -> list[CppToken]:
        result: list[CppToken] = []
        index = 0
        while index < len(tokens):
            token = tokens[index]
            macro = self._function_macros.get(token.text) if token.kind == "id" else None
            if (
                macro is not None
                and token.text not in active
                and index + 1 < len(tokens)
                and tokens[index + 1].text == "("
            ):
                close = _find_matching(tokens, index + 1, "(", ")")
                if close is not None:
                    params, body = macro
                    args = _split_macro_arguments(tokens[index + 2 : close])
                    if len(args) == len(params):
                        mapping = dict(zip(params, args, strict=True))
                        substituted: list[CppToken] = []
                        for body_token in body:
                            replacement = (
                                mapping.get(body_token.text) if body_token.kind == "id" else None
                            )
                            source_tokens = replacement if replacement is not None else [body_token]
                            for source_token in source_tokens:
                                substituted.append(
                                    CppToken(
                                        source_token.kind,
                                        source_token.text,
                                        token.line,
                                        token.column,
                                    )
                                )
                        result.extend(
                            self._expand_function_macro_tokens(
                                substituted,
                                active | {token.text},
                            )
                        )
                        index = close + 1
                        continue
            result.append(token)
            index += 1
        return result

    def _expand_macro(self, name: str) -> str:
        raw = self._macros.get(name, "")
        if not raw or name in self._expanding_macros:
            return raw or name
        self._expanding_macros.add(name)
        try:
            return self._translate_expr(tokenize_cpp(raw))
        finally:
            self._expanding_macros.discard(name)

    def _resolve_name(self, name: str) -> str:
        for scope in reversed(self._scope_aliases):
            if name in scope:
                return scope[name]
        if name == "this" and self._field_scopes:
            return "self"
        if self._local_name_scopes and name in self._local_name_scopes[-1]:
            return name
        for members in reversed(self._field_scopes):
            if name in members:
                return members[name]
        return name

    def _mark_local(self, name: str) -> None:
        if self._local_name_scopes:
            self._local_name_scopes[-1].add(name)

    @contextmanager
    def _method_scope(self, members: Mapping[str, str], local_names: set[str]):
        self._field_scopes.append(dict(members))
        self._local_name_scopes.append(set(local_names))
        try:
            yield
        finally:
            self._field_scopes.pop()
            self._local_name_scopes.pop()

    def _fresh_name(self, base: str) -> str:
        self._scope_counter += 1
        return f"{base}__hywpy{self._scope_counter}"

    def _declare_variable(
        self,
        name: str,
        type_tokens: list[CppToken],
        rhs: list[CppToken] | None,
    ) -> str:
        current = self._scope_aliases[-1]
        if name in current:
            target = current[name]
        elif self._block_depth > 0:
            target = self._fresh_name(name)
            current[name] = target
        else:
            target = name
        self._mark_local(name)
        self._record_declared_type(target, type_tokens, rhs)
        return target

    def _loop_target_name(self, name: str) -> str:
        if (
            self._block_depth > 0
            or name in self._var_types
            or any(name in scope for scope in self._scope_aliases)
            or (self._field_scopes and name in self._field_scopes[-1])
        ):
            target = self._fresh_name(name)
            self._mark_local(target)
            return target
        self._mark_local(name)
        return name

    @contextmanager
    def _block_scope(self, initial: Mapping[str, str] | None = None):
        self._scope_aliases.append(dict(initial or {}))
        self._block_depth += 1
        try:
            yield
        finally:
            self._scope_aliases.pop()
            self._block_depth -= 1

    @contextmanager
    def _loop_scope(self):
        self._loop_depth += 1
        self._break_stack.append("loop")
        try:
            yield
        finally:
            self._break_stack.pop()
            self._loop_depth -= 1

    def run(self) -> GeneratedPython:
        while not self._at_end():
            if self._peek().text == ";":
                self._advance()
                continue
            self._parse_statement(0, in_function=False)
        self._flush_raw_before(10**9)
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
    def _emit(
        self,
        text: str,
        orig_line: int,
        level: int,
        *,
        declared: tuple[str, ...] = (),
    ) -> None:
        if self._pending_lambda_preludes:
            pending = self._pending_lambda_preludes
            self._pending_lambda_preludes = []
            for relative_level, prelude_text, prelude_line in pending:
                self._out.append(
                    _OutLine(
                        text=prelude_text,
                        orig_line=prelude_line,
                        level=level + relative_level,
                    )
                )
        self._out.append(_OutLine(text=text, orig_line=orig_line, level=level, declared=declared))

    def _flush_raw_before(self, line: int) -> None:
        while self._raw_pos < len(self._raw_blocks) and self._raw_blocks[self._raw_pos].line < line:
            raw = self._raw_blocks[self._raw_pos]
            self._raw_pos += 1
            for orig_line, text in raw.lines:
                self._out.append(
                    _OutLine(
                        text=text,
                        orig_line=orig_line,
                        level=0,
                        raw=True,
                        inline=raw.auto_globals,
                    )
                )

    def _inject_function_globals(self) -> None:
        """Declare top-level variables mutated by generated C++-style functions."""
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
            if index in body_indices:
                continue
            if item.raw:
                if item.inline or item.text[:1] in {" ", "\t"}:
                    continue
                target = _plain_assignment_target(item.text)
            else:
                target = _plain_assignment_target(item.text)
            if target is not None:
                global_names.add(target)
        if not global_names:
            return

        insertions: list[tuple[int, _OutLine]] = []
        for header_index, end, level in ranges:
            header = out[header_index]
            params = _function_param_names(header.text)
            local_decls: set[str] = set()
            for item in out[header_index + 1 : end]:
                if item.raw or item.level <= level:
                    continue
                if item.declared:
                    local_decls.update(item.declared)
                if item.text.startswith("for ") and " in " in item.text:
                    target = item.text[4:].split(" in ", 1)[0].strip()
                    if _is_identifier(target):
                        local_decls.add(target)
            names: list[str] = []
            for item in out[header_index + 1 : end]:
                if item.raw or item.level <= level:
                    continue
                target = _plain_assignment_target(item.text)
                if (
                    target is None
                    or target in params
                    or target in local_decls
                    or target not in global_names
                ):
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
        self._inject_raw_inline_globals(global_names)

    def _inject_raw_inline_globals(self, global_names: set[str]) -> None:
        """Add ``global`` declarations to extracted colon-style inline functions."""
        out = self._out
        replacement: list[_OutLine] = []
        index = 0
        while index < len(out):
            item = out[index]
            if not (item.raw and item.inline):
                replacement.append(item)
                index += 1
                continue
            group: list[_OutLine] = []
            while index < len(out) and out[index].raw and out[index].inline:
                group.append(out[index])
                index += 1
            blocks: list[list[_OutLine]] = []
            current: list[_OutLine] = []
            for line in group:
                if line.text.startswith("def ") and current:
                    blocks.append(current)
                    current = [line]
                else:
                    current.append(line)
            if current:
                blocks.append(current)
            for block in blocks:
                replacement.extend(self._inject_raw_function_globals(block, global_names))
        self._out = replacement

    def _inject_raw_function_globals(
        self,
        block: list[_OutLine],
        global_names: set[str],
    ) -> list[_OutLine]:
        if not block or not global_names:
            return block
        source = "\n".join(line.text for line in block)
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return block
        if not tree.body or not isinstance(tree.body[0], ast.FunctionDef):
            return block
        function = tree.body[0]
        params = {
            arg.arg
            for arg in [
                *function.args.posonlyargs,
                *function.args.args,
                *function.args.kwonlyargs,
            ]
        }
        if function.args.vararg is not None:
            params.add(function.args.vararg.arg)
        if function.args.kwarg is not None:
            params.add(function.args.kwarg.arg)
        visitor = _RawFunctionAssignmentVisitor()
        for statement in function.body:
            visitor.visit(statement)
        names = sorted((visitor.assigned & global_names) - params - visitor.declared_global)
        if not names:
            return block
        header_item = block[0]
        header_text, suite = _split_def_header(header_item.text)
        global_line = "    global " + ", ".join(names)
        if suite is not None:
            return [
                _OutLine(header_text, header_item.orig_line, 0, raw=True, inline=True),
                _OutLine(global_line, header_item.orig_line, 0, raw=True, inline=True),
                _OutLine("    " + suite, header_item.orig_line, 0, raw=True, inline=True),
                *block[1:],
            ]
        indent = "    "
        for line in block[1:]:
            if line.text.strip():
                indent = line.text[: len(line.text) - len(line.text.lstrip())] or "    "
                break
        inserted = _OutLine(
            text=indent + "global " + ", ".join(names),
            orig_line=header_item.orig_line,
            level=0,
            raw=True,
            inline=True,
        )
        return [block[0], inserted, *block[1:]]

    def _hoist_called_functions(self) -> None:
        out = self._out
        blocks: list[tuple[int, int, str]] = []
        index = 0
        while index < len(out):
            item = out[index]
            is_function = not item.raw and item.level == 0 and item.text.startswith("def ")
            is_class = not item.raw and item.level == 0 and item.text.startswith("class ")
            if not (is_function or is_class):
                index += 1
                continue
            end = index + 1
            while end < len(out) and not out[end].raw and out[end].level > 0:
                end += 1
            if is_function:
                name = item.text[4:].split("(", 1)[0].strip()
            else:
                name = item.text[6:].split(":", 1)[0].strip()
            if _is_identifier(name):
                blocks.append((index, end, name))
            index = end

        moves: list[tuple[int, int, int]] = []
        for start, end, name in blocks:
            pattern = re.compile(r"\b" + re.escape(name) + r"\s*\(")
            target: int | None = None
            for pos in range(start):
                if pattern.search(out[pos].text):
                    target = pos
                    while target > 0 and out[target].level > 0:
                        target -= 1
                    break
            if target is not None:
                moves.append((start, end, target))
        if not moves:
            return
        order = list(range(len(out)))
        for start, end, _target in reversed(moves):
            block_ids = set(range(start, end))
            order = [idx for idx in order if idx not in block_ids]
        for start, end, target in moves:
            position = order.index(target)
            order[position:position] = list(range(start, end))
        self._out = [out[idx] for idx in order]

    def _render(self) -> GeneratedPython:
        from hywpy.codegen import GeneratedPython

        self._hoist_called_functions()
        self._inject_function_globals()
        rendered: list[str] = []
        line_map: list[int] = []
        for item in self._out:
            if item.raw:
                rendered.append(item.text.replace("\r", ""))
            elif item.text:
                text = item.text
                if not (item.level == 0 and item.text.startswith("def ")):
                    text = _rewrite_line_semantics(item.text)
                rendered.append(("    " * item.level + text).rstrip())
            else:  # pragma: no cover - generated empty lines are skipped
                rendered.append("")
            line_map.append(item.orig_line)
        source = "\n".join(rendered)
        if source:
            source += "\n"
        return GeneratedPython(source=source, line_map=tuple(line_map), imported_names=())

    def _translate_field_default(self, field: _ClassField) -> str:
        if field.default_tokens is not None:
            if field.type_tokens:
                return self._translate_initializer(
                    field.default_tokens,
                    type_tokens=field.type_tokens,
                )
            return self._translate_expr(field.default_tokens)
        if field.type_tokens:
            return self._default_initializer(field.type_tokens)
        return "None"

    def _parse_class_field_decl(self, member_tokens: list[CppToken]) -> list[_ClassField]:
        if not member_tokens:
            return []
        member_tokens = list(member_tokens)
        is_static = False
        if member_tokens and member_tokens[0].text == "static":
            is_static = True
            member_tokens = member_tokens[1:]
        parts = _split_top_level(member_tokens, ",", angle_aware=True)
        fields: list[_ClassField] = []
        base_type: list[CppToken] | None = None
        for index, part in enumerate(parts):
            if not part:
                continue
            assignment = _find_top_level_assignment(part)
            if assignment is not None:
                if assignment[1] != "=":
                    return []
                lhs = assignment[0]
                default = assignment[2] or None
            else:
                lhs = part
                default = None
            if index == 0:
                declaration = _parse_decl_lhs(lhs)
                if declaration is not None:
                    name, type_tokens = declaration
                    base_type = type_tokens
                elif len(lhs) == 1 and lhs[0].kind == "id":
                    name = lhs[0].text
                    type_tokens = []
                    base_type = None
                else:
                    return []
                fields.append(
                    _ClassField(
                        name=name,
                        type_tokens=list(type_tokens),
                        default_tokens=list(default) if default else None,
                        line=member_tokens[0].line,
                        is_static=is_static,
                    )
                )
            else:
                if len(lhs) != 1 or lhs[0].kind != "id":
                    return []
                fields.append(
                    _ClassField(
                        name=lhs[0].text,
                        type_tokens=list(base_type or []),
                        default_tokens=list(default) if default else None,
                        line=member_tokens[0].line,
                        is_static=is_static,
                    )
                )
        return fields

    def _scan_class_body(
        self,
        open_index: int,
        close_index: int,
        class_name: str,
    ) -> tuple[list[_ClassField], set[str], list[tuple[int, int, str]]]:
        tokens = self._tokens
        fields: list[_ClassField] = []
        method_names: set[str] = set()
        spans: list[tuple[int, int, str]] = []
        i = open_index + 1
        while i < close_index:
            token = tokens[i]
            if token.text == ";":
                i += 1
                continue
            if token.text in _ACCESS_LABELS and i + 1 < close_index and tokens[i + 1].text == ":":
                i += 2
                continue
            stmt_start = i
            paren = 0
            bracket = 0
            body_open: int | None = None
            j = i
            while j < close_index:
                current = tokens[j]
                text = current.text
                if (
                    j > stmt_start
                    and paren == 0
                    and bracket == 0
                    and current.line > tokens[j - 1].line
                    and _implicit_break(tokens[j - 1], current)
                ):
                    previous = tokens[j - 1].text
                    continues_method = previous == ":" or (
                        previous in {")", "const", "noexcept", "override", "final"}
                        and text in {"{", ":", "const", "noexcept", "override", "final"}
                    )
                    if not continues_method:
                        break
                if text in {"(", "["}:
                    if text == "(":
                        paren += 1
                    else:
                        bracket += 1
                    j += 1
                    continue
                if text in {")", "]"}:
                    if text == ")":
                        paren = max(0, paren - 1)
                    else:
                        bracket = max(0, bracket - 1)
                    j += 1
                    continue
                if paren == 0 and bracket == 0:
                    if text == ";":
                        j += 1
                        break
                    if text == "{":
                        header = tokens[stmt_start:j]
                        close = _find_matching(tokens, j, "{", "}")
                        if close is None or close >= close_index:
                            raise self._error(
                                current,
                                "类成员缺少匹配的 '}'",
                                hint="请检查方法或初始化列表的大括号是否成对",
                            )
                        if _class_header_is_method(header, class_name):
                            body_open = j
                            j = close + 1
                            break
                        j = close + 1
                        continue
                j += 1
            member_tokens = list(tokens[stmt_start:j])
            if member_tokens and member_tokens[-1].text == ";":
                member_tokens = member_tokens[:-1]
            if body_open is not None:
                header = tokens[stmt_start:body_open]
                name = _class_method_name(header, class_name)
                if name is not None:
                    method_names.add(name)
                    spans.append((stmt_start, j, "method"))
                else:
                    spans.append((stmt_start, j, "skip"))
            else:
                parsed = self._parse_class_field_decl(member_tokens)
                if parsed:
                    fields.extend(parsed)
                    spans.append((stmt_start, j, "field"))
                else:
                    spans.append((stmt_start, j, "skip"))
            i = max(j, stmt_start + 1)
        return fields, method_names, spans

    def _parse_class(self, indent: int, kind: str) -> None:
        keyword = self._advance()
        name_token = self._peek()
        if name_token is None or name_token.kind != "id":
            raise self._error(
                keyword,
                f"'{kind}' 后缺少类名",
                hint="请使用大括号写法：class Name { ... } 或 struct Name { ... }",
            )
        self._advance()
        class_name = name_token.text
        brace = self._peek()
        if brace is not None and brace.text == ":":
            raise self._error(
                brace,
                f"方言暂不支持继承：{kind} {class_name} : ...",
                hint="请改用标准 C++ 写法（自动原生编译），或移除继承基类",
            )
        if brace is None or brace.text != "{":
            raise self._error(
                keyword,
                f"{kind} {class_name} 缺少 '{{'",
                hint="方言类请使用大括号写法：class Name { 字段/方法 } 或 struct Name { 字段 }",
            )
        self._advance()
        open_index = self._pos - 1
        close_index = _find_matching(self._tokens, open_index, "{", "}")
        if close_index is None:
            raise self._error(brace, "类定义缺少匹配的 '}'", hint="请检查类定义的大括号是否成对")
        fields, member_names, spans = self._scan_class_body(
            open_index,
            close_index,
            class_name,
        )
        static_fields = [field for field in fields if field.is_static]
        instance_fields = [field for field in fields if not field.is_static]
        members = {name: f"self.{name}" for name in member_names}
        for field in fields:
            if field.is_static:
                members[field.name] = f"{class_name}.{field.name}"
            else:
                members[field.name] = f"self.{field.name}"
        self._emit(f"class {class_name}:", name_token.line, indent)
        body_start = len(self._out)
        span_map = {start: (end, member_kind) for start, end, member_kind in spans}
        while self._pos < close_index:
            token = self._peek()
            if token is None:
                break
            if token.text == ";":
                self._advance()
                continue
            if (
                token.text in _ACCESS_LABELS
                and self._peek(1) is not None
                and self._peek(1).text == ":"
            ):
                self._advance()
                self._advance()
                continue
            info = span_map.get(self._pos)
            if info is None:
                self._advance()
                continue
            end, member_kind = info
            if member_kind == "method":
                before = self._pos
                self._parse_class_method(indent + 1, class_name, members)
                if self._pos <= before:
                    self._pos = end
            else:
                self._pos = end
        self._pos = close_index + 1
        has_init = "__init__" in member_names
        inserted: list[_OutLine] = []
        for field in static_fields:
            default_expr = self._translate_field_default(field)
            inserted.append(_OutLine(f"{field.name} = {default_expr}", field.line, indent + 1))
        if instance_fields:
            if not has_init:
                params = ", ".join(f"{field.name}=None" for field in instance_fields)
                if params:
                    signature = f"def __init__(self, {params}):"
                else:
                    signature = "def __init__(self):"
                inserted.append(_OutLine(signature, name_token.line, indent + 1))
                for field in instance_fields:
                    default_expr = self._translate_field_default(field)
                    assignment = (
                        f"self.{field.name} = ({default_expr} if {field.name} is None "
                        f"else {field.name})"
                    )
                    inserted.append(_OutLine(assignment, field.line, indent + 2))
            else:
                for field in instance_fields:
                    if field.name in member_names:
                        continue
                    default_expr = self._translate_field_default(field)
                    inserted.append(
                        _OutLine(f"{field.name} = {default_expr}", field.line, indent + 1)
                    )
        if inserted:
            self._out[body_start:body_start] = inserted
        if len(self._out) == body_start:
            self._emit("pass", name_token.line, indent + 1)

    def _parse_class_method(
        self,
        indent: int,
        class_name: str,
        members: Mapping[str, str],
    ) -> None:
        start_token = self._peek()
        if start_token is None:
            return
        if start_token.text == "def":
            header_token = self._advance()
            name_token = self._peek()
            if name_token is None or name_token.kind != "id":
                raise self._error(
                    start_token, "def 后缺少方法名", hint="请写成 def name(self, ...) { ... }"
                )
            self._advance()
            open_token = self._peek()
            if open_token is None or open_token.text != "(":
                raise self._error(
                    start_token, "方法名后缺少 '('", hint="请写成 def name(self, ...) { ... }"
                )
            open_index = self._pos
            close_index = _find_matching(self._tokens, open_index, "(", ")")
            if close_index is None:
                raise self._error(
                    open_token, "方法参数圆括号未闭合", hint="请检查 '(' 与 ')' 是否成对"
                )
            params = self._tokens[open_index + 1 : close_index]
            if close_index + 1 >= len(self._tokens):
                raise self._error(
                    start_token, "方法缺少 '{' 或 ':'", hint="请在参数列表后写 { ... }"
                )
            marker = self._tokens[close_index + 1]
            if marker.text not in {"{", ":"}:
                raise self._error(
                    start_token, "方法缺少 '{' 或 ':'", hint="请在参数列表后写 { ... }"
                )
            self._pos = close_index + 2
            params_text = self._translate_params(params)
            self._emit(f"def {name_token.text}({params_text}):", name_token.line, indent)
            local_names = set(_param_names(params))
            with self._method_scope(members, local_names):
                if marker.text == "{":
                    produced = self._parse_braced_content(marker, indent + 1, in_function=True)
                    if not produced:
                        self._emit("pass", marker.line, indent + 1)
                else:
                    self._parse_python_block(
                        indent + 1,
                        header_token=header_token,
                        in_function=True,
                    )
            return
        if start_token.text == "~":
            self._advance()
            name_token = self._peek()
            if name_token is not None and name_token.kind == "id":
                self._advance()
            open_token = self._peek()
            if open_token is None or open_token.text != "(":
                raise self._error(start_token, "析构函数缺少 '('", hint="请写成 ~类名() { ... }")
            open_index = self._pos
            close_index = _find_matching(self._tokens, open_index, "(", ")")
            if close_index is None:
                raise self._error(open_token, "析构函数圆括号未闭合", hint="请检查括号是否成对")
            marker_index = close_index + 1
            while marker_index < len(self._tokens) and self._tokens[marker_index].text in {
                "const",
                "noexcept",
                "override",
                "final",
            }:
                marker_index += 1
            if marker_index >= len(self._tokens) or self._tokens[marker_index].text not in {
                "{",
                ":",
            }:
                raise self._error(start_token, "析构函数缺少 '{'", hint="请写成 ~类名() { ... }")
            marker = self._tokens[marker_index]
            self._pos = marker_index + 1
            self._emit("def __del__(self):", start_token.line, indent)
            with self._method_scope(members, {"self"}):
                if marker.text == "{":
                    produced = self._parse_braced_content(marker, indent + 1, in_function=True)
                    if not produced:
                        self._emit("pass", marker.line, indent + 1)
                else:
                    self._parse_python_block(
                        indent + 1,
                        header_token=start_token,
                        in_function=True,
                    )
            return
        is_static = False
        while (
            self._peek() is not None
            and self._peek().text in _METHOD_MODIFIERS
            and self._peek(1) is not None
            and self._peek(1).text != "("
        ):
            if self._peek().text == "static":
                is_static = True
            self._advance()
        tokens = self._tokens
        cursor = self._pos
        while cursor < len(tokens):
            current_text = tokens[cursor].text
            if current_text == "operator":
                if (
                    cursor + 2 < len(tokens)
                    and tokens[cursor + 1].text == "("
                    and tokens[cursor + 2].text == ")"
                ):
                    cursor += 3
                    continue
                if (
                    cursor + 2 < len(tokens)
                    and tokens[cursor + 1].text == "["
                    and tokens[cursor + 2].text == "]"
                ):
                    cursor += 3
                    continue
                cursor += 1
                continue
            if current_text == "(":
                break
            if current_text in {";", "{", "}"}:
                raise self._error(
                    start_token, "无法识别的类成员声明", hint="支持字段声明、方法和构造函数"
                )
            cursor += 1
        if cursor >= len(tokens):
            raise self._error(
                start_token, "无法识别的类成员声明", hint="支持字段声明、方法和构造函数"
            )
        before = tokens[self._pos : cursor]
        operator_index = next(
            (
                position
                for position, item in enumerate(before)
                if item.kind == "id" and item.text == "operator"
            ),
            None,
        )
        if operator_index is not None:
            operator_name = _operator_method_name(before[operator_index + 1 :])
            if operator_name is None:
                raise self._error(
                    before[operator_index],
                    "暂不支持的运算符重载",
                    hint="请改用受支持的运算符或标准 C++ 写法",
                )
            name_token = before[operator_index]
            method_name = operator_name
            is_constructor = False
        else:
            if not before or before[-1].kind != "id":
                raise self._error(
                    start_token, "无法识别的方法名", hint="请写成 返回类型 名称(参数) { ... }"
                )
            name_token = before[-1]
            method_name = name_token.text
            is_constructor = len(before) == 1 and method_name == class_name
        open_token = tokens[cursor]
        close_index = _find_matching(tokens, cursor, "(", ")")
        if close_index is None:
            raise self._error(open_token, "方法参数圆括号未闭合", hint="请检查 '(' 与 ')' 是否成对")
        params = tokens[cursor + 1 : close_index]
        marker_index = close_index + 1
        while marker_index < len(tokens) and tokens[marker_index].text in {
            "const",
            "noexcept",
            "override",
            "final",
        }:
            marker_index += 1
        init_entries: list[tuple[str, list[CppToken]]] = []
        if is_constructor and marker_index < len(tokens) and tokens[marker_index].text == ":":
            scan = marker_index + 1
            depth = 0
            brace_index: int | None = None
            while scan < len(tokens):
                text = tokens[scan].text
                if text in {"(", "["}:
                    depth += 1
                elif text in {")", "]"}:
                    depth = max(0, depth - 1)
                elif depth == 0 and text == "{":
                    brace_index = scan
                    break
                elif depth == 0 and text == ";":
                    break
                scan += 1
            if brace_index is None:
                raise self._error(
                    start_token, "构造函数初始化列表缺少 '{'", hint="请检查构造函数体"
                )
            init_tokens = tokens[marker_index + 1 : brace_index]
            for part in _split_top_level(init_tokens, ","):
                if not part:
                    continue
                if len(part) >= 3 and part[0].kind == "id" and part[1].text in {"(", "{"}:
                    closing = ")" if part[1].text == "(" else "}"
                    end = _find_matching(part, 1, part[1].text, closing)
                    if end is not None:
                        init_entries.append((part[0].text, part[2:end]))
            marker_index = brace_index
        if marker_index >= len(tokens):
            raise self._error(
                start_token, "方法缺少 '{'", hint="请写成 返回类型 名称(参数) { ... }"
            )
        marker = tokens[marker_index]
        if marker.text == ";":
            self._pos = marker_index + 1
            return
        if marker.text not in {"{", ":"}:
            raise self._error(
                start_token, "方法缺少 '{' 或 ':'", hint="请写成 返回类型 名称(参数) { ... }"
            )
        params_text = self._translate_params(params)
        if is_static:
            self._emit("@staticmethod", name_token.line, indent)
            full_params = params_text
        else:
            full_params = "self" if not params_text else f"self, {params_text}"
        emitted_name = "__init__" if is_constructor else method_name
        self._emit(f"def {emitted_name}({full_params}):", name_token.line, indent)
        local_names = set(_param_names(params))
        if not is_static:
            local_names.add("self")
        self._pos = marker_index + 1
        scope_members = (
            {
                key: (f"{class_name}.{key}" if value.startswith("self.") else value)
                for key, value in members.items()
            }
            if is_static
            else members
        )
        with self._method_scope(scope_members, local_names):
            before_emit = len(self._out)
            if not is_static:
                for field_name, arg_tokens in init_entries:
                    expression = self._translate_expr(arg_tokens) if arg_tokens else "None"
                    self._emit(
                        f"self.{field_name} = {expression}",
                        name_token.line,
                        indent + 1,
                    )
            if marker.text == "{":
                produced = self._parse_braced_content(marker, indent + 1, in_function=True)
                if not produced and len(self._out) == before_emit:
                    self._emit("pass", marker.line, indent + 1)
            else:
                self._parse_python_block(
                    indent + 1,
                    header_token=start_token,
                    in_function=True,
                )
                if len(self._out) == before_emit:
                    self._emit("pass", start_token.line, indent + 1)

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
            with self._block_scope():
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
            self._parse_do_while(indent, in_function=in_function)
            return
        if text == "try":
            self._parse_try(indent, in_function=in_function)
            return
        if text == "catch":
            raise self._error(token, "catch 没有对应的 try")
        if text in {"switch", "case", "default"}:
            if text == "switch":
                self._parse_switch(indent, in_function=in_function)
                return
            raise self._error(
                token,
                f"'{text}' 只能出现在 switch 语句内部",
                hint="请检查 case/default 是否位于 switch { ... } 中",
            )
        if text in {"class", "struct"}:
            self._parse_class(indent, text)
            return
        if text in {"typedef", "template", "namespace", "union"}:
            raise self._error(
                token,
                f"暂不支持 C++ 复合类型/声明（'{text}'）",
                hint="请改用 class/struct 简单字段与方法，或把复杂模板改写到原生 C++ .cpp 文件",
            )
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
        declared = _declared_names(tokens)
        for text in self._translate_simple_tokens(tokens, in_function=in_function):
            self._emit(text, orig_line, indent, declared=declared)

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
        with self._block_scope():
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

    def _parse_try(self, indent: int, *, in_function: bool) -> None:
        keyword = self._advance()
        self._emit("try:", keyword.line, indent)
        self._parse_body(indent + 1, in_function=in_function)
        if self._at_end() or self._peek().text != "catch":
            raise self._error(
                keyword,
                "try 后缺少 catch 子句",
                hint="请写成 try { ... } catch (...) { ... }",
            )
        self._scope_counter += 1
        exc_name = f"_hywpy_exc_{self._scope_counter}"
        self._emit(f"except Exception as {exc_name}:", keyword.line, indent)
        branch_index = 0
        has_catch_all = False
        while not self._at_end() and self._peek().text == "catch":
            catch_token = self._advance()
            header = self._collect_parens(catch_token)
            all_catch = "".join(item.text for item in header) == "..."
            var_name: str | None = None
            type_tokens = header
            if not all_catch:
                declaration = _parse_decl_lhs(header)
                if declaration is not None:
                    var_name, type_tokens = declaration
                elif (
                    len(header) >= 2
                    and header[-1].kind == "id"
                    and _is_identifier(header[-1].text)
                    and header[-1].text not in _TYPE_ATOMS
                ):
                    var_name = header[-1].text
                    type_tokens = header[:-1]
            kind = "any" if all_catch else _catch_type_kind(type_tokens)
            if kind == "any":
                has_catch_all = True
                if branch_index == 0:
                    self._emit("if True:", catch_token.line, indent + 1)
                else:
                    self._emit("else:", catch_token.line, indent + 1)
            else:
                condition = _rt_call("_hywpy_exception_matches", exc_name, repr(kind))
                branch = "if" if branch_index == 0 else "elif"
                self._emit(f"{branch} {condition}:", catch_token.line, indent + 1)
            with self._block_scope():
                if var_name is not None:
                    target = self._declare_variable(var_name, type_tokens, None)
                    value_call = _rt_call("_hywpy_exception_value", exc_name)
                    self._emit(
                        f"{target} = {value_call}",
                        catch_token.line,
                        indent + 2,
                    )
                self._parse_body(indent + 2, in_function=in_function)
            branch_index += 1
            if has_catch_all:
                break
        if not has_catch_all:
            self._emit("else:", keyword.line, indent + 1)
            self._emit("raise", keyword.line, indent + 2)

    def _parse_do_while(self, indent: int, *, in_function: bool) -> None:
        keyword = self._advance()
        self._emit("while True:", keyword.line, indent)
        self._loop_depth += 1
        self._break_stack.append("loop")
        try:
            self._parse_body(indent + 1, in_function=in_function)
        finally:
            self._break_stack.pop()
            self._loop_depth -= 1
        while_token = self._peek()
        if while_token is None or while_token.text != "while":
            raise self._error(
                keyword,
                "do 语句后缺少 while (...)",
                hint="请写成 do { ... } while (条件);",
            )
        self._advance()
        condition = self._translate_expr(self._collect_parens(while_token))
        self._emit(f"if not ({condition}):", while_token.line, indent + 1)
        self._emit("break", while_token.line, indent + 2)
        if self._peek() is not None and self._peek().text == ";":
            self._advance()

    def _parse_switch(self, indent: int, *, in_function: bool) -> None:
        keyword = self._advance()
        expression = self._translate_expr(self._collect_parens(keyword))
        brace = self._peek()
        if brace is None or brace.text != "{":
            raise self._error(
                keyword, "switch 后缺少 '{'", hint="请写成 switch (表达式) { case ...: ... }"
            )
        self._advance()
        switch_var = self._fresh_name("_hywpy_switch")
        self._emit(f"{switch_var} = {expression}", keyword.line, indent)
        first_branch = True
        any_branch = False
        self._switch_depth += 1
        self._break_stack.append("switch")
        try:
            while not self._at_end() and self._peek().text != "}":
                token = self._peek()
                if token.text == ";":
                    self._advance()
                    continue
                if token.text not in {"case", "default"}:
                    raise self._error(
                        token,
                        "switch 内只能出现 case/default 分支",
                        hint="请检查 switch 语句体",
                    )
                label = self._advance()
                if label.text == "case":
                    label_tokens: list[CppToken] = []
                    depth = 0
                    while not self._at_end():
                        current = self._advance()
                        if current.text in {"(", "[", "{"}:
                            depth += 1
                        elif current.text in {")", "]", "}"}:
                            depth -= 1
                        if current.text == ":" and depth == 0:
                            break
                        label_tokens.append(current)
                    value = self._translate_expr(label_tokens)
                    comparator = "if" if first_branch else "elif"
                    self._emit(f"{comparator} {switch_var} == {value}:", label.line, indent)
                else:
                    if self._peek() is not None and self._peek().text == ":":
                        self._advance()
                    self._emit("else:", label.line, indent)
                first_branch = False
                any_branch = True
                before = len(self._out)
                while not self._at_end() and self._peek().text not in {"case", "default", "}"}:
                    if self._peek().text == ";":
                        self._advance()
                        continue
                    position = self._pos
                    self._parse_statement(indent + 1, in_function=in_function)
                    if self._pos == position:
                        self._advance()
                if len(self._out) == before:
                    self._emit("pass", label.line, indent + 1)
            if self._at_end():
                raise self._error(keyword, "switch 缺少匹配的 '}'", hint="请检查大括号是否成对")
            self._advance()
        finally:
            self._break_stack.pop()
            self._switch_depth -= 1
        if not any_branch:
            self._emit("pass", keyword.line, indent + 1)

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
            with self._loop_scope():
                self._parse_python_block(
                    indent + 1,
                    header_token=keyword,
                    in_function=in_function,
                )
            return
        condition = self._translate_expr(self._collect_parens(keyword))
        self._emit(f"while {condition}:", keyword.line, indent)
        with self._loop_scope():
            self._parse_body(indent + 1, in_function=in_function)

    def _structured_iterable_kind(self, tokens: list[CppToken]) -> str | None:
        if len(tokens) != 1 or tokens[0].kind != "id":
            return None
        name = tokens[0].text
        resolved = self._resolve_name(name)
        return self._var_containers.get(resolved) or self._var_containers.get(name)

    def _is_map_container(self, text: str) -> bool:
        resolved = self._resolve_name(text)
        kind = self._var_containers.get(resolved) or self._var_containers.get(text)
        return kind in {"map", "unordered_map", "multimap"}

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
            for target_token in header[:in_index]:
                if target_token.kind == "id":
                    self._mark_local(target_token.text)
            target = self._translate_expr(header[:in_index])
            iterable = self._translate_for_iterable(header[in_index + 1 :])
            self._emit(f"for {target} in {iterable}:", keyword.line, indent)
            with self._loop_scope():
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
            structured = _parse_structured_binding_lhs(left)
            if structured is not None:
                names, _type_tokens = structured
                iterable = self._translate_expr(right)
                kind = self._structured_iterable_kind(right)
                if kind in {"map", "unordered_map"}:
                    self._scope_counter += 1
                    key_name = f"_hywpy_key_{self._scope_counter}"
                    self._emit(
                        f"for {key_name} in {_builtin_attr('sorted')}({iterable}):",
                        keyword.line,
                        indent,
                    )
                    bindings: dict[str, str] = {}
                    if names:
                        bindings[names[0]] = key_name
                    for extra_name in names[1:]:
                        bindings[extra_name] = f"{iterable}[{key_name}]"
                    with self._block_scope(bindings):
                        with self._loop_scope():
                            self._parse_body(indent + 1, in_function=in_function)
                    return
                targets = [self._loop_target_name(name) for name in names]
                bindings = {name: target for name, target in zip(names, targets, strict=True)}
                self._emit(
                    f"for {', '.join(targets)} in {iterable}:",
                    keyword.line,
                    indent,
                )
                with self._block_scope(bindings):
                    with self._loop_scope():
                        self._parse_body(indent + 1, in_function=in_function)
                return
            name = _declarator_name(left)
            if name is None:
                raise self._error(keyword, "无法识别 for 循环中的变量名")
            iterable = self._translate_expr(right)
            decl = _parse_decl_lhs(left)
            if _is_mutable_reference(left):
                self._scope_counter += 1
                index_name = f"_hywpy_idx_{self._scope_counter}"
                range_fn = _builtin_attr("range")
                len_fn = _builtin_attr("len")
                self._emit(
                    f"for {index_name} in {range_fn}({len_fn}({iterable})):",
                    keyword.line,
                    indent,
                )
                with self._block_scope({name: f"{iterable}[{index_name}]"}):
                    with self._loop_scope():
                        self._parse_body(indent + 1, in_function=in_function)
                return
            target = self._loop_target_name(name)
            if decl is not None:
                self._record_declared_type(target, decl[1], None)
            bindings = {name: target} if target != name else None
            self._emit(f"for {target} in {iterable}:", keyword.line, indent)
            with self._block_scope(bindings):
                with self._loop_scope():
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
        loop_bindings: dict[str, str] = {}
        for part in _split_top_level(init, ",", angle_aware=True) if init else []:
            assignment = _find_top_level_assignment(part)
            lhs = assignment[0] if assignment is not None else part
            declaration = _parse_decl_lhs(lhs)
            if declaration is not None:
                loop_name, _type_tokens = declaration
                loop_bindings[loop_name] = self._loop_target_name(loop_name)
        with self._block_scope(loop_bindings):
            range_loop = self._try_range_for(init, condition, step)
            if range_loop is not None:
                name, range_expr = range_loop
                target = loop_bindings.get(name, name)
                self._emit(
                    f"for {target} in {_builtin_attr('range')}({range_expr}):",
                    keyword.line,
                    indent,
                )
                with self._loop_scope():
                    self._parse_body(indent + 1, in_function=in_function)
                return
            for part in _split_top_level(init, ",", angle_aware=True) if init else []:
                for line in self._translate_simple_tokens(part, in_function=in_function):
                    self._emit(line, keyword.line, indent)
            condition_text = self._translate_expr(condition) if condition else "True"
            self._emit(f"while {condition_text}:", keyword.line, indent)
            with self._loop_scope():
                self._parse_body(indent + 1, in_function=in_function)
            for part in _split_top_level(step, ",") if step else []:
                for line in self._translate_simple_tokens(part, in_function=in_function):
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
        if len(_split_top_level(init, ",", angle_aware=True)) > 1:
            return None
        split = _find_top_level_assignment(init)
        if split is None or split[1] != "=":
            return None
        lhs, _, start_tokens = split
        if start_tokens and start_tokens[-1].text == ")":
            return None
        decl = _parse_decl_lhs(lhs)
        name = decl[0] if decl is not None else (lhs[0].text if len(lhs) == 1 else None)
        if name is None or not _is_identifier(name):
            return None
        if (
            decl is None
            and self._field_scopes
            and name in self._field_scopes[-1]
            and not (self._local_name_scopes and name in self._local_name_scopes[-1])
        ):
            return None
        self._mark_local(name)
        step_text = _step_for(step, name)
        if step_text is None:
            return None
        if decl is not None and _type_category(decl[1]) == "float":
            return None
        if any(
            token.kind == "num" and ("." in token.text or "e" in token.text.lower())
            for token in [*start_tokens, *condition, *step]
        ):
            return None
        comparison = _condition_for(condition, name)
        if comparison is None:
            return None
        stop_tokens, inclusive = comparison
        start = self._translate_expr(start_tokens)
        stop = self._translate_expr(stop_tokens)
        if inclusive:
            stop = f"({stop}) + ({step_text})"
        if step_text == "1":
            args = f"{start}, {stop}"
        else:
            args = f"{start}, {stop}, {step_text}"
        if decl is not None:
            self._record_declared_type(name, decl[1], start_tokens)
        return name, args

    def _translate_custom_call(self, class_name: str, arg_tokens: list[CppToken]) -> str:
        if not arg_tokens:
            return f"{class_name}()"
        parts = _split_top_level(arg_tokens, ",")
        args = ", ".join(self._translate_expr(part) for part in parts if part)
        return f"{class_name}({args})"

    def _parse_custom_decl_lhs(
        self,
        tokens: list[CppToken],
    ) -> tuple[str, str] | None:
        if len(tokens) < 2:
            return None
        name_token = tokens[-1]
        if name_token.kind != "id":
            return None
        prefix = tokens[:-1]
        if len(prefix) == 1 and prefix[0].kind == "id" and prefix[0].text in self._known_classes:
            return name_token.text, prefix[0].text
        if (
            len(prefix) >= 2
            and prefix[-1].kind == "id"
            and prefix[-1].text in self._known_classes
            and all(token.text in {"const", "static", "constexpr"} for token in prefix[:-1])
        ):
            return name_token.text, prefix[-1].text
        return None

    def _parse_custom_ctor_decl(
        self,
        tokens: list[CppToken],
    ) -> tuple[str, str, list[CppToken]] | None:
        if len(tokens) < 4 or tokens[0].kind != "id":
            return None
        class_name = tokens[0].text
        if class_name not in self._known_classes:
            return None
        name_token = tokens[1]
        if name_token.kind != "id" or tokens[2].text != "(":
            return None
        close = _find_matching(tokens, 2, "(", ")")
        if close != len(tokens) - 1:
            return None
        return class_name, name_token.text, tokens[3:close]

    def _try_parse_function(self, indent: int) -> bool:
        start = self._pos
        tokens = self._tokens
        count = len(tokens)
        if tokens[start].kind != "id":
            return False
        header_token = tokens[start]
        if tokens[start].text == "def" and start + 2 < count:
            name_token = tokens[start + 1]
            if name_token.kind != "id" or tokens[start + 2].text != "(":
                return False
            cursor = start + 2
            close = _find_matching(tokens, cursor, "(", ")")
            if close is None or close + 1 >= count or tokens[close + 1].text not in {"{", ":"}:
                return False
            marker = tokens[close + 1]
            params = tokens[cursor + 1 : close]
            self._pos = close + 2
            params_text = self._translate_params(params)
            self._emit(f"def {name_token.text}({params_text}):", name_token.line, indent)
            if marker.text == ":":
                self._parse_python_block(
                    indent + 1,
                    header_token=header_token,
                    in_function=True,
                )
                return True
            produced = self._parse_braced_content(marker, indent + 1, in_function=True)
            if not produced:
                self._emit("pass", marker.line, indent + 1)
            return True
        cursor = start
        angle_depth = 0
        while cursor < count:
            text = tokens[cursor].text
            if text == "<":
                angle_depth += 1
            elif text == ">":
                angle_depth = max(0, angle_depth - 1)
            elif text == ">>":
                angle_depth = max(0, angle_depth - 2)
            if angle_depth == 0 and text in {"(", ";", "=", "{", "}", ",", ":"}:
                break
            cursor += 1
        if cursor >= count or tokens[cursor].text != "(":
            return False
        before = tokens[start:cursor]
        if len(before) < 2:
            return False
        name_token = before[-1]
        type_tokens = before[:-1]
        if name_token.kind != "id" or not (
            _is_type_spec(type_tokens)
            or (
                len(type_tokens) == 1
                and type_tokens[0].kind == "id"
                and type_tokens[0].text in self._known_classes
            )
        ):
            return False
        close = _find_matching(tokens, cursor, "(", ")")
        if close is None:
            return False
        after = close + 1
        while after < count and tokens[after].text in {"const", "noexcept", "override", "final"}:
            after += 1
        if after >= count or tokens[after].text not in {"{", ":"}:
            return False

        params = tokens[cursor + 1 : close]
        marker = tokens[after]
        self._pos = after + 1
        if name_token.text == "main":
            self._saw_main = True
            self._emit_main_args(params, name_token.line, indent)
            if marker.text == ":":
                self._parse_python_block(
                    indent,
                    header_token=header_token,
                    in_function=False,
                )
                return True
            produced = self._parse_braced_content(marker, indent, in_function=False)
            if not produced:
                self._emit("pass", marker.line, indent)
            return True

        params_text = self._translate_params(params)
        self._emit(f"def {name_token.text}({params_text}):", name_token.line, indent)
        if marker.text == ":":
            self._parse_python_block(
                indent + 1,
                header_token=header_token,
                in_function=True,
            )
            return True
        produced = self._parse_braced_content(marker, indent + 1, in_function=True)
        if not produced:
            self._emit("pass", marker.line, indent + 1)
        return True

    def _translate_for_iterable(self, tokens: list[CppToken]) -> str:
        if (
            len(tokens) >= 3
            and tokens[0].kind == "id"
            and tokens[0].text == "range"
            and tokens[1].text == "("
        ):
            close = _find_matching(tokens, 1, "(", ")")
            if close == len(tokens) - 1:
                inner = self._translate_expr(tokens[2:close])
                return f"{_builtin_attr('range')}({inner})"
        return self._translate_expr(tokens)

    def _emit_main_args(self, params: list[CppToken], orig_line: int, indent: int) -> None:
        names = _param_names(params)
        if "argc" not in names and "argv" not in names:
            return
        if not self._sys_imported:
            self._emit("import sys as _hywpy_sys", orig_line, indent)
            self._emit(
                f"_hywpy_sys.argv[0] = {str(self._module.source_path)!r}",
                orig_line,
                indent,
            )
            self._sys_imported = True
        if "argc" in names:
            self._emit(f"argc = {_builtin_attr('len')}(_hywpy_sys.argv)", orig_line, indent)
        if "argv" in names:
            self._emit("argv = _hywpy_sys.argv", orig_line, indent)

    def _line_starts_deref_or_paren_statement(self) -> bool:
        tokens = self._tokens
        pos = self._pos
        if pos >= len(tokens):
            return False
        token = tokens[pos]
        if token.text == "*" and pos + 2 < len(tokens) and tokens[pos + 1].kind == "id":
            following = tokens[pos + 2].text
            if following in _ASSIGN_OPS or following in {"++", "--"}:
                return True
        if token.text == "(":
            close = _find_matching(tokens, pos, "(", ")")
            if close is not None and close + 1 < len(tokens):
                following = tokens[close + 1].text
                if following in _ASSIGN_OPS or following in {"++", "--"}:
                    return True
        return False

    def _collect_simple_tokens(self) -> list[CppToken]:
        collected: list[CppToken] = []
        openers: list[tuple[str, CppToken]] = []
        last: CppToken | None = None
        matching = {"(": ")", "[": "]", "{": "}"}
        closing = {")": "(", "]": "[", "}": "{"}
        while not self._at_end():
            token = self._peek()
            text = token.text
            if text in closing:
                if not openers:
                    if text == "}":
                        break
                    raise self._error(
                        token,
                        f"多余的 '{text}'",
                        hint="请检查圆括号 '()'、方括号 '[]' 和大括号 '{}' 是否成对",
                    )
                opener_text, opener_token = openers[-1]
                if matching[opener_text] != text:
                    kind = (
                        "圆括号"
                        if opener_text == "("
                        else "方括号"
                        if opener_text == "["
                        else "大括号"
                    )
                    raise self._error(
                        opener_token,
                        f"括号不匹配：{kind} '{opener_text}' 未闭合，遇到 '{text}'",
                        hint=(
                            f"请检查 '{opener_text}' 与 '{matching[opener_text]}' 是否成对，"
                            f"或 '{text}' 是否多余"
                        ),
                    )
                openers.pop()
                collected.append(self._advance())
                last = token
                continue
            if not openers and text == ";":
                self._advance()
                break
            if (
                not openers
                and last is not None
                and token.line > last.line
                and (_implicit_break(last, token) or self._line_starts_deref_or_paren_statement())
            ):
                break
            if text in matching:
                openers.append((text, token))
            collected.append(self._advance())
            last = token
        if openers:
            opener_text, opener_token = openers[-1]
            kind = "圆括号" if opener_text == "(" else "方括号" if opener_text == "[" else "大括号"
            raise self._error(
                opener_token,
                f"括号不匹配：{kind} '{opener_text}' 未闭合",
                hint=f"请检查 '{opener_text}' 与 '{matching[opener_text]}' 是否成对",
            )
        return collected

    # ------------------------------------------------------------- statements
    def _translate_array_initializer(
        self,
        dimensions: list[list[CppToken]],
        rhs: list[CppToken] | None,
    ) -> str:
        dim_exprs = [self._translate_expr(dim) for dim in dimensions if dim]
        dims_text = "[" + ", ".join(dim_exprs) + "]"
        if rhs is None:
            return _rt_call("_hywpy_array", dims_text)
        initial = self._translate_initializer(rhs)
        return _rt_call("_hywpy_array", dims_text, initial)

    def _translate_enum_tokens(self, tokens: list[CppToken]) -> list[str]:
        index = 1
        if index < len(tokens) and tokens[index].text in {"class", "struct"}:
            index += 1
        enum_name: str | None = None
        if index < len(tokens) and tokens[index].kind == "id":
            enum_name = tokens[index].text
            index += 1
        while index < len(tokens) and tokens[index].text != "{":
            index += 1
        if index >= len(tokens):
            return []
        close = _find_matching(tokens, index, "{", "}")
        if close is None:
            return []
        inner = tokens[index + 1 : close]
        entries: list[tuple[str, str]] = []
        previous: str | None = None
        for part in _split_top_level(inner, ","):
            if not part:
                continue
            item_assignment = _find_top_level_assignment(part)
            if item_assignment is not None:
                name_tokens, _operator, value_tokens = item_assignment
                if not name_tokens or name_tokens[0].kind != "id":
                    continue
                item_name = name_tokens[0].text
                value = self._translate_expr(value_tokens) if value_tokens else "0"
            else:
                if len(part) != 1 or part[0].kind != "id":
                    continue
                item_name = part[0].text
                value = "0" if previous is None else f"({previous}) + 1"
            entries.append((item_name, value))
            previous = value
        lines: list[str] = []
        if enum_name is not None and entries:
            fields = ", ".join(f"{name}={value}" for name, value in entries)
            lines.append(f"{enum_name} = __import__('types').SimpleNamespace({fields})")
        for name, value in entries:
            lines.append(f"{name} = {value}")
        return lines

    def _translate_erase_unique(self, tokens: list[CppToken]) -> list[str] | None:
        if (
            len(tokens) < 10
            or tokens[0].kind != "id"
            or tokens[1].text != "."
            or tokens[2].text != "erase"
            or tokens[3].text != "("
        ):
            return None
        unique_index = 4
        if (
            unique_index + 1 < len(tokens)
            and tokens[unique_index].text == "std"
            and tokens[unique_index + 1].text == "::"
        ):
            unique_index += 2
        if (
            unique_index + 1 >= len(tokens)
            or tokens[unique_index].text != "unique"
            or tokens[unique_index + 1].text != "("
        ):
            return None
        close_unique = _find_matching(tokens, unique_index + 1, "(", ")")
        if close_unique is None or close_unique + 1 >= len(tokens):
            return None
        if tokens[close_unique + 1].text != ",":
            return None
        outer_close = _find_matching(tokens, 3, "(", ")")
        if outer_close != len(tokens) - 1:
            return None
        second = tokens[close_unique + 2 : outer_close]
        if (
            len(second) < 5
            or second[0].text != tokens[0].text
            or second[1].text != "."
            or second[2].text != "end"
            or second[3].text != "("
            or second[4].text != ")"
        ):
            return None
        receiver = self._resolve_name(tokens[0].text)
        return [_rt_call("_hywpy_erase_unique", receiver)]

    def _translate_pointer_declaration(
        self,
        target: str,
        rhs: list[CppToken] | None,
        *,
        reference: bool = False,
    ) -> list[str]:
        if reference and rhs:
            alias = self._translate_expr(rhs)
            self._pointer_targets[target] = alias
            return [f"{target} = None"]
        if (
            not rhs
            or _is_zero_literal(rhs)
            or (len(rhs) == 1 and rhs[0].text in {"nullptr", "NULL"})
        ):
            self._pointer_targets[target] = "None"
            return [f"{target} = None"]
        if rhs[0].text == "&":
            alias = self._translate_expr(rhs[1:])
            self._pointer_targets[target] = alias
            return [f"{target} = None"]
        if rhs[0].text == "new":
            inner = rhs[1:]
            if not inner:
                self._pointer_targets[target] = "None"
                return [f"{target} = None"]
            index = 0
            while index < len(inner) and inner[index].text not in {"(", "["}:
                index += 1
            type_tokens = inner[:index]
            if index < len(inner) and inner[index].text == "[":
                close = _find_matching(inner, index, "[", "]")
                if close is not None:
                    dim_tokens = inner[index + 1 : close]
                    if dim_tokens:
                        dim_expr = self._translate_expr(dim_tokens)
                        expr = _rt_call("_hywpy_array", f"[{dim_expr}]")
                    else:
                        expr = _rt_call("_hywpy_array", "[]")
                    self._pointer_targets[target] = target
                    return [f"{target} = {expr}"]
            value = self._default_initializer(type_tokens or [])
            if index < len(inner) and inner[index].text == "(":
                close = _find_matching(inner, index, "(", ")")
                if close is not None:
                    arg_tokens = inner[index + 1 : close]
                    if arg_tokens:
                        value = self._translate_constructor(type_tokens, arg_tokens)
                    else:
                        value = self._translate_constructor(type_tokens, [])
            self._pointer_targets[target] = f"{target}[0]"
            return [f"{target} = [{value}]"]
        self._pointer_targets[target] = target
        return [f"{target} = {self._translate_expr(rhs)}"]

    def _tie_assignment_targets(self, tokens: list[CppToken]) -> list[str] | None:
        start = 0
        if len(tokens) >= 2 and tokens[0].text == "std" and tokens[1].text == "::":
            start = 2
        if (
            start + 1 >= len(tokens)
            or tokens[start].kind != "id"
            or tokens[start].text != "tie"
            or tokens[start + 1].text != "("
        ):
            return None
        close = _find_matching(tokens, start + 1, "(", ")")
        if close != len(tokens) - 1:
            return None
        args = _split_top_level(tokens[start + 2 : close], ",")
        if not args or any(not _is_lvalue(arg) for arg in args):
            return None
        return [self._translate_expr(arg) for arg in args]

    def _out_of_class_static_definition(self, lhs: list[CppToken]) -> tuple[str, str] | None:
        for index, token in enumerate(lhs[:-1]):
            if token.text != "::" or index < 2 or index + 1 >= len(lhs):
                continue
            class_name = lhs[index - 1].text
            member = lhs[index + 1]
            if (
                class_name in self._known_classes
                and member.kind == "id"
                and _is_type_spec(lhs[: index - 1])
            ):
                return class_name, member.text
        return None

    def _iterator_begin_source(self, rhs: list[CppToken]) -> str | None:
        if len(rhs) < 5:
            return None
        if [token.text for token in rhs[-4:]] != [".", "begin", "(", ")"]:
            return None
        container_tokens = rhs[:-4]
        if len(container_tokens) != 1 or container_tokens[0].kind != "id":
            return None
        raw = container_tokens[0].text
        resolved = self._resolve_name(raw)
        kind = self._var_containers.get(resolved) or self._var_containers.get(raw)
        if kind in {"map", "unordered_map", "multimap"}:
            return None
        return resolved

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
            if first == "break":
                if self._break_stack and self._break_stack[-1] == "switch":
                    return ["pass"]
                return ["break"]
            return ["continue"]
        if first == "throw":
            rest = tokens[1:]
            if not rest:
                return ["raise"]
            return [_rt_call("_hywpy_throw", self._translate_expr(rest))]
        if first == "delete":
            return []
        if first == "enum":
            return self._translate_enum_tokens(tokens)
        erase_unique = self._translate_erase_unique(tokens)
        if erase_unique is not None:
            return erase_unique

        texts = [token.text for token in tokens]
        if tokens[0].kind == "id" and first in {"ios", "std"}:
            if "sync_with_stdio" in texts:
                return []
            if (
                first == "std"
                and len(texts) > 1
                and texts[1] == "::"
                and "sync_with_stdio" in texts
            ):
                return []
        if (
            len(tokens) >= 4
            and tokens[0].kind == "id"
            and (
                texts[:3] in (["std", "::", "cin"], ["std", "::", "cout"], ["std", "::", "cerr"])
                or (len(tokens) > 2 and tokens[0].text in {"cin", "cout", "cerr"})
            )
            and "tie" in texts
        ):
            return []
        if len(tokens) >= 3 and first in {"cin", "cout"} and texts[1] == "." and texts[2] == "tie":
            return []

        stream = _stream_start(tokens)
        if (
            stream is not None
            and len(tokens) > stream[1]
            and tokens[stream[1]].text in {"<<", ">>"}
        ):
            kind, index = stream
            if kind == "cout":
                return self._translate_cout(tokens[index:], tokens[0])
            return self._translate_cin(tokens[index:], tokens[0])

        stream_var = self._stream_variable_start(tokens)
        if stream_var is not None:
            stream_name, stream_kind, index = stream_var
            if tokens[index].text == "<<":
                return self._translate_stream_out(stream_name, tokens[index:], tokens[0])
            if tokens[index].text == ">>":
                return self._translate_stream_in(stream_name, tokens[index:], tokens[0])

        getline_lines = self._translate_getline_statement(tokens)
        if getline_lines is not None:
            return getline_lines
        scanf_lines = self._translate_scanf_statement(tokens, in_function=in_function)
        if scanf_lines is not None:
            return scanf_lines
        stdlib_lines = self._translate_stdlib_statement(tokens)
        if stdlib_lines is not None:
            return stdlib_lines

        if tokens[-1].text in {"++", "--"} and tokens[0].text == "(":
            close = _find_matching(tokens, 0, "(", ")")
            if close == len(tokens) - 2 and _is_lvalue(tokens[1:close]):
                operator = "+=" if tokens[-1].text == "++" else "-="
                lhs = self._translate_expr(tokens[1:close])
                return [f"{lhs} {operator} 1"]
        if tokens[0].text in {"++", "--"} and tokens[1].text == "(":
            close = _find_matching(tokens, 1, "(", ")")
            if close == len(tokens) - 1 and _is_lvalue(tokens[2:close]):
                operator = "+=" if tokens[0].text == "++" else "-="
                lhs = self._translate_expr(tokens[2:close])
                return [f"{lhs} {operator} 1"]
        if tokens[-1].text in {"++", "--"} and _is_lvalue(tokens[:-1]):
            operator = "+=" if tokens[-1].text == "++" else "-="
            lhs = self._translate_expr(tokens[:-1])
            return [f"{lhs} {operator} 1"]
        if tokens[0].text in {"++", "--"} and _is_lvalue(tokens[1:]):
            operator = "+=" if tokens[0].text == "++" else "-="
            lhs = self._translate_expr(tokens[1:])
            return [f"{lhs} {operator} 1"]

        sort_args = _qualified_call(tokens, "sort")
        if sort_args is not None:
            parts = _split_top_level(sort_args, ",")
            if len(parts) == 2:
                receiver = _begin_end_receiver(parts[0], parts[1])
                if receiver is not None:
                    return [f"{receiver}.sort()"]
                return [f"sorted({self._translate_expr(sort_args)})"]
            if len(parts) == 3:
                receiver = _begin_end_receiver(parts[0], parts[1])
                if receiver is not None:
                    comparator = _sort_comparator(parts[2])
                    if comparator is True:
                        return [f"{receiver}.sort(reverse=True)"]
                    if comparator is False:
                        return [f"{receiver}.sort()"]
                    comparator_expr = self._translate_expr(parts[2])
                    return [
                        f"{receiver}.sort(key={_rt_call('_hywpy_cmp_to_key', comparator_expr)})"
                    ]
            return [f"sorted({self._translate_expr(sort_args)})"]
        swap_args = _qualified_call(tokens, "swap")
        if swap_args is not None:
            parts = _split_top_level(swap_args, ",")
            if len(parts) == 2 and all(_is_lvalue(part) for part in parts):
                left = self._translate_expr(parts[0])
                right = self._translate_expr(parts[1])
                return [f"{left}, {right} = {right}, {left}"]

        custom_ctor = self._parse_custom_ctor_decl(tokens)
        if custom_ctor is not None:
            class_name, name, arg_tokens = custom_ctor
            target = self._declare_variable(name, [tokens[0]], arg_tokens)
            initializer = self._translate_custom_call(class_name, arg_tokens)
            return [f"{target} = {initializer}"]

        constructor = _parse_ctor_decl(tokens)
        if constructor is not None:
            name, type_tokens, arg_tokens = constructor
            target = self._declare_variable(name, type_tokens, arg_tokens)
            initializer = self._translate_constructor(type_tokens, arg_tokens)
            initializer = self._wrap_typed_value(initializer, type_tokens)
            return [f"{target} = {initializer}"]

        custom_declaration = self._parse_custom_decl_lhs(tokens)
        if custom_declaration is not None:
            name, class_name = custom_declaration
            target = self._declare_variable(name, [tokens[0]], None)
            if class_name in self._enum_names:
                return [f"{target} = 0"]
            return [f"{target} = {class_name}()"]

        multi_declaration = self._translate_multi_declaration(tokens)
        if multi_declaration is not None:
            return multi_declaration

        assignment = _find_top_level_assignment(tokens)
        if assignment is not None:
            lhs, operator, rhs = assignment
            if operator == "=":
                static_definition = self._out_of_class_static_definition(lhs)
                if static_definition is not None:
                    class_name, member_name = static_definition
                    return [f"{class_name}.{member_name} = {self._translate_expr(rhs)}"]
            structured = _parse_structured_binding_lhs(lhs)
            if structured is not None:
                names, type_tokens = structured
                if operator != "=":
                    raise self._error(
                        lhs[-1],
                        f"不支持的结构化绑定赋值运算符 '{operator}'",
                        hint="结构化绑定请使用 'auto [a, b] = 表达式;' 形式",
                    )
                targets = [self._declare_variable(name, type_tokens, None) for name in names]
                return [f"{', '.join(targets)} = {self._translate_expr(rhs)}"]
            tie_targets = self._tie_assignment_targets(lhs)
            if tie_targets is not None and operator == "=":
                return [f"{', '.join(tie_targets)} = {self._translate_expr(rhs)}"]
            if operator == "=":
                iterator_source = self._iterator_begin_source(rhs)
                if iterator_source is not None:
                    declaration = _parse_decl_lhs(lhs)
                    if declaration is not None:
                        name, type_tokens = declaration
                        target = self._declare_variable(name, type_tokens, None)
                    elif len(lhs) == 1 and lhs[0].kind == "id":
                        target = self._resolve_name(lhs[0].text)
                    else:
                        target = None
                    if target is not None:
                        self._iterator_targets[target] = iterator_source
                        return [f"{target} = 0"]
            custom_declaration = self._parse_custom_decl_lhs(lhs)
            if custom_declaration is not None:
                name, _class_name = custom_declaration
                if operator != "=":
                    raise self._error(
                        lhs[-1],
                        f"不支持的声明赋值运算符 '{operator}'",
                        hint="对象变量声明请使用 '类型 名称 = 初始值;' 形式",
                    )
                target = self._declare_variable(name, [lhs[0]], rhs)
                return [f"{target} = {self._translate_expr(rhs)}"]
            array_declaration = _parse_array_decl_lhs(lhs)
            if array_declaration is not None:
                name, type_tokens, dimensions = array_declaration
                if operator != "=":
                    raise self._error(
                        lhs[-1],
                        f"不支持的数组声明赋值运算符 '{operator}'",
                        hint="数组声明请使用 '类型 名称[大小] = {初值};' 形式",
                    )
                target = self._declare_variable(name, type_tokens, rhs)
                self._var_containers[target] = "vector"
                return [f"{target} = {self._translate_array_initializer(dimensions, rhs)}"]
            declaration = _parse_decl_lhs(lhs)
            if declaration is not None:
                name, type_tokens = declaration
                if operator != "=":
                    raise self._error(
                        lhs[-1],
                        f"不支持的声明赋值运算符 '{operator}'",
                        hint="变量声明请使用 '类型 名称 = 初始值;' 形式",
                    )
                if _is_pointer_like_type(type_tokens):
                    target = self._declare_variable(name, type_tokens, rhs)
                    is_reference = any(token.text in {"&", "&&"} for token in type_tokens)
                    return self._translate_pointer_declaration(
                        target,
                        rhs,
                        reference=is_reference,
                    )
                target = self._declare_variable(name, type_tokens, rhs)
                initializer = self._translate_initializer(rhs, type_tokens=type_tokens)
                plain = self._translate_container_plain(rhs, type_tokens)
                if plain is not None and plain != initializer:
                    return [f"{target} = {plain}; {target} = {initializer}"]
                return [f"{target} = {initializer}"]
            lhs_text = self._translate_expr(lhs)
            rhs_text = self._translate_expr(rhs)
            if operator == "=" and len(lhs) == 1 and lhs[0].kind == "id":
                pointer_name = self._resolve_name(lhs[0].text)
                if pointer_name in self._pointer_targets or lhs[0].text in self._pointer_targets:
                    key = pointer_name if pointer_name in self._pointer_targets else lhs[0].text
                    if (
                        not rhs
                        or _is_zero_literal(rhs)
                        or (len(rhs) == 1 and rhs[0].text in {"nullptr", "NULL"})
                    ):
                        self._pointer_targets[key] = "None"
                        return [f"{key} = None"]
                    if rhs[0].text == "&":
                        self._pointer_targets[key] = self._translate_expr(rhs[1:])
                        return [f"{key} = None"]
                    if rhs[0].text == "new":
                        return self._translate_pointer_declaration(key, rhs)
            if operator == "=" and len(lhs) == 1 and lhs[0].kind == "id":
                target = self._resolve_name(lhs[0].text)
                self._record_inferred_type(target, rhs)
                category = self._var_types.get(target)
                if category == "char":
                    rhs_text = _rt_call("_hywpy_char", rhs_text)
                elif category == "string":
                    rhs_text = _rt_call("_hywpy_string", rhs_text)
            return [f"{lhs_text} {operator} {rhs_text}"]

        array_declaration = _parse_array_decl_lhs(tokens)
        if array_declaration is not None:
            name, type_tokens, dimensions = array_declaration
            target = self._declare_variable(name, type_tokens, None)
            self._var_containers[target] = "vector"
            return [f"{target} = {self._translate_array_initializer(dimensions, None)}"]
        declaration = _parse_decl_lhs(tokens)
        if declaration is not None:
            name, type_tokens = declaration
            if _is_pointer_like_type(type_tokens):
                target = self._declare_variable(name, type_tokens, None)
                self._pointer_targets[target] = "None"
                return [f"{target} = None"]
            target = self._declare_variable(name, type_tokens, None)
            initializer = self._default_initializer(type_tokens)
            plain = _default_plain(type_tokens)
            if plain is not None and plain != initializer:
                return [f"{target} = {plain}; {target} = {initializer}"]
            return [f"{target} = {initializer}"]
        expression = self._translate_expr(tokens)
        return [expression] if expression else []

    def _wrap_typed_value(self, expression: str, type_tokens: list[CppToken]) -> str:
        category = _type_category(type_tokens)
        if category == "char":
            return _rt_call("_hywpy_char", expression)
        if category == "string":
            return _rt_call("_hywpy_string", expression)
        return expression

    def _translate_multi_declaration(self, tokens: list[CppToken]) -> list[str] | None:
        parts = _split_top_level(tokens, ",", angle_aware=True)
        if len(parts) < 2:
            return None
        first_part = parts[0]
        first_assignment = _find_top_level_assignment(first_part)
        if first_assignment is not None:
            first_lhs, first_operator, first_rhs = first_assignment
            if first_operator != "=":
                return None
        else:
            first_lhs, first_rhs = first_part, None
        declaration = _parse_decl_lhs(first_lhs)
        if declaration is None:
            return None
        type_tokens = first_lhs[:-1]
        lines: list[str] = []
        segments: list[tuple[str, list[CppToken] | None]] = []
        name, _ = declaration
        segments.append((name, first_rhs))
        for part in parts[1:]:
            if not part:
                continue
            assignment = _find_top_level_assignment(part)
            if assignment is not None:
                lhs, operator, rhs = assignment
                if operator != "=" or len(lhs) != 1 or lhs[0].kind != "id":
                    return None
                segments.append((lhs[0].text, rhs))
            else:
                if len(part) != 1 or part[0].kind != "id":
                    return None
                segments.append((part[0].text, None))
        for segment_name, rhs in segments:
            target = self._declare_variable(segment_name, type_tokens, rhs)
            if rhs is None:
                initializer = self._default_initializer(type_tokens)
                plain = _default_plain(type_tokens)
            else:
                initializer = self._translate_initializer(rhs, type_tokens=type_tokens)
                plain = self._translate_container_plain(rhs, type_tokens)
            if plain is not None and plain != initializer:
                lines.append(f"{target} = {plain}; {target} = {initializer}")
            else:
                lines.append(f"{target} = {initializer}")
        return lines

    def _record_stream_if_needed(self, target: str, type_tokens: list[CppToken]) -> None:
        kind = _container_kind(type_tokens)
        if kind in {
            "ifstream",
            "ofstream",
            "fstream",
            "istringstream",
            "ostringstream",
            "stringstream",
        }:
            self._stream_vars[target] = kind
        else:
            self._stream_vars.pop(target, None)

    def _priority_queue_call(
        self,
        type_tokens: list[CppToken],
        *,
        items: str | None = None,
        args: list[str] | None = None,
    ) -> str:
        min_heap = _priority_queue_min_heap(type_tokens)
        comparator = self._priority_queue_comparator_expr(type_tokens)
        if args is not None:
            if comparator is not None:
                if args:
                    comparator = args[0]
                if len(args) >= 2:
                    items = args[1]
            elif not items and args:
                items = args[0]
        return _rt_call(
            "_hywpy_priority_queue",
            items or "None",
            "True" if min_heap else "False",
            comparator or "None",
        )

    def _priority_queue_comparator_expr(self, type_tokens: list[CppToken]) -> str | None:
        comparator = _priority_queue_comparator_tokens(type_tokens)
        if comparator is None or _priority_queue_builtin_comparator(type_tokens) is not None:
            return None
        if len(comparator) >= 2 and comparator[0].text == "std" and comparator[1].text == "::":
            comparator = comparator[2:]
        if len(comparator) >= 3 and comparator[0].text == "decltype" and comparator[1].text == "(":
            close = _find_matching(comparator, 1, "(", ")")
            if close is not None:
                comparator = comparator[2:close]
        if comparator and comparator[0].text == "&":
            comparator = comparator[1:]
        if not comparator:
            return None
        return self._translate_expr(comparator)

    def _default_initializer(self, type_tokens: list[CppToken]) -> str:
        kind = _container_kind(type_tokens)
        if kind in _STREAM_KINDS:
            return _rt_call(f"_hywpy_{kind}")
        if kind == "tuple":
            return _rt_call("_hywpy_tuple")
        factory = _CONTAINER_FACTORY.get(kind)
        if factory is not None:
            if kind == "array":
                size = self._array_type_size(type_tokens)
                if size is not None:
                    return _rt_call("_hywpy_array", f"[{size}]")
            if kind == "priority_queue":
                return self._priority_queue_call(type_tokens)
            if kind == "bitset":
                size = next((token.text for token in type_tokens if token.kind == "num"), "64")
                return _rt_call(factory, size, "0")
            return _rt_call(factory)
        if _is_random_type(type_tokens):
            return _rt_call(_random_factory(type_tokens))
        category = _type_category(type_tokens)
        if category == "char":
            return _rt_call("_hywpy_char", "0")
        if category == "string":
            return _rt_call("_hywpy_string")
        return _default_value(type_tokens)

    def _array_type_size(self, type_tokens: list[CppToken]) -> str | None:
        for index, token in enumerate(type_tokens[:-1]):
            if token.kind != "id" or token.text != "array" or type_tokens[index + 1].text != "<":
                continue
            depth = 0
            cursor = index + 1
            close: int | None = None
            while cursor < len(type_tokens):
                text = type_tokens[cursor].text
                if text == "<":
                    depth += 1
                elif text == ">":
                    depth -= 1
                elif text == ">>":
                    depth -= 2
                if depth <= 0:
                    close = cursor
                    break
                cursor += 1
            end = close if close is not None else len(type_tokens)
            parts = _split_top_level(type_tokens[index + 2 : end], ",", angle_aware=True)
            if len(parts) >= 2 and parts[1]:
                size_tokens = parts[1]
                if len(size_tokens) == 1 and size_tokens[0].kind == "num":
                    text = size_tokens[0].text.rstrip("uUlL")
                    try:
                        return str(max(0, int(float(text))))
                    except ValueError:
                        pass
                return self._translate_expr(size_tokens)
        return None

    def _translate_constructor(
        self,
        type_tokens: list[CppToken],
        arg_tokens: list[CppToken],
    ) -> str:
        kind = _container_kind(type_tokens)
        parts = _split_top_level(arg_tokens, ",") if arg_tokens else []
        args = [self._translate_expr(part) for part in parts if part]
        if kind in {
            "ifstream",
            "ofstream",
            "fstream",
            "istringstream",
            "ostringstream",
            "stringstream",
        }:
            factory = f"_hywpy_{kind}"
            return _rt_call(factory, *args) if args else _rt_call(factory)
        if kind == "array":
            size = self._array_type_size(type_tokens)
            if size is not None:
                initial = args[0] if args else "None"
                return _rt_call("_hywpy_array", f"[{size}]", initial)
        if kind == "priority_queue":
            return self._priority_queue_call(type_tokens, args=args)
        if kind == "bitset":
            size = next((token.text for token in type_tokens if token.kind == "num"), "64")
            if args:
                return _rt_call("_hywpy_bitset", size, args[0])
            return _rt_call("_hywpy_bitset", size)
        if kind == "pair":
            return _rt_call("_hywpy_pair", *(args + ["None", "None"])[:2])
        if kind == "tuple":
            return _rt_call("_hywpy_tuple", *args)
        if kind in {
            "vector",
            "deque",
            "list",
            "set",
            "unordered_set",
            "multiset",
            "unordered_multiset",
            "map",
            "unordered_map",
            "multimap",
            "queue",
            "stack",
        }:
            factory = _CONTAINER_FACTORY.get(kind, "_hywpy_vec")
            if kind in {
                "set",
                "unordered_set",
                "multiset",
                "unordered_multiset",
                "map",
                "unordered_map",
                "multimap",
            }:
                if args:
                    return _rt_call(factory, args[0])
                return _rt_call(factory)
            return _rt_call(factory, *args)
        if _is_random_type(type_tokens):
            return _rt_call(_random_factory(type_tokens), *args)
        if args:
            return args[0]
        return '""' if _type_category(type_tokens) == "string" else "None"

    def _translate_initializer(
        self,
        tokens: list[CppToken],
        *,
        type_tokens: list[CppToken] | None = None,
    ) -> str:
        kind = _container_kind(type_tokens or [])
        if kind in {
            "ifstream",
            "ofstream",
            "fstream",
            "istringstream",
            "ostringstream",
            "stringstream",
        }:
            return self._translate_expr(tokens)
        if (
            tokens
            and tokens[0].text == "{"
            and _find_matching(tokens, 0, "{", "}") == len(tokens) - 1
        ):
            if kind == "bitset":
                inner = tokens[1:-1]
                if inner:
                    return _rt_call("_hywpy_bitset", self._translate_expr(inner))
                return _rt_call("_hywpy_bitset")
            brace_kind = kind
            if kind in {"vector", "deque", "list"} and any(
                token.kind == "id" and token.text == "pair" for token in (type_tokens or [])
            ):
                brace_kind = "vector_pair"
            rendered = self._translate_container_braces(tokens[1:-1], brace_kind)
            factory = _CONTAINER_FACTORY.get(kind)
            if kind == "array":
                size = self._array_type_size(type_tokens or [])
                if size is not None:
                    return _rt_call("_hywpy_array", f"[{size}]", rendered)
            if kind in {"pair", "tuple"}:
                return rendered
            if factory is not None:
                if kind in {
                    "set",
                    "unordered_set",
                    "multiset",
                    "unordered_multiset",
                    "map",
                    "unordered_map",
                    "multimap",
                }:
                    return _rt_call(factory, rendered)
                if kind == "priority_queue":
                    return self._priority_queue_call(type_tokens or [], items=rendered)
                if kind in {"queue", "stack"}:
                    return _rt_call(factory, rendered)
                return _rt_call(factory, rendered)
            return rendered
        expression = self._translate_expr(tokens)
        factory = _CONTAINER_FACTORY.get(kind)
        if kind == "array":
            size = self._array_type_size(type_tokens or [])
            if size is not None:
                return _rt_call("_hywpy_array", f"[{size}]", expression)
        if kind in {"pair", "tuple"}:
            return expression
        if factory is not None:
            if kind in {
                "set",
                "unordered_set",
                "multiset",
                "unordered_multiset",
                "map",
                "unordered_map",
                "multimap",
            }:
                return _rt_call(factory, expression)
            if kind == "priority_queue":
                return self._priority_queue_call(type_tokens or [], items=expression)
            return _rt_call(factory, expression)
        if _is_random_type(type_tokens or []):
            return self._translate_expr(tokens)
        return self._wrap_typed_value(expression, type_tokens or [])

    def _translate_container_plain(
        self,
        tokens: list[CppToken],
        type_tokens: list[CppToken],
    ) -> str | None:
        kind = _container_kind(type_tokens)
        if not kind:
            return None
        if kind in {
            "ifstream",
            "ofstream",
            "fstream",
            "istringstream",
            "ostringstream",
            "stringstream",
        }:
            return None
        if kind in {"vector", "deque", "list"} and any(
            token.kind == "id" and token.text == "pair" for token in type_tokens
        ):
            return None
        if (
            tokens
            and tokens[0].text == "{"
            and _find_matching(tokens, 0, "{", "}") == len(tokens) - 1
        ):
            return self._translate_container_braces(tokens[1:-1], kind)
        if kind in {"map", "unordered_map", "multimap"}:
            return "{}"
        if kind in {"set", "unordered_set", "unordered_multiset"}:
            return "set()"
        if kind in {"pair", "tuple", "bitset", "array"}:
            return None
        if kind in {"queue", "stack", "priority_queue"}:
            return None
        return "[]"

    def _translate_container_braces(self, tokens: list[CppToken], kind: str) -> str:
        parts = _split_top_level(tokens, ",")
        if parts == [[]] or not parts:
            parts = []
        if kind in {"map", "unordered_map", "multimap"}:
            pairs: list[str] = []
            for part in parts:
                if (
                    part
                    and part[0].text == "{"
                    and _find_matching(part, 0, "{", "}") == len(part) - 1
                ):
                    inner = _split_top_level(part[1:-1], ",")
                    if len(inner) >= 2:
                        pairs.append(
                            f"({self._translate_expr(inner[0])}, {self._translate_expr(inner[1])})"
                        )
                        continue
                if part and part[0].text == "make_pair" and len(part) >= 3:
                    close = _find_matching(part, 1, "(", ")")
                    if close == len(part) - 1:
                        inner = _split_top_level(part[2:close], ",")
                        if len(inner) == 2:
                            left = self._translate_expr(inner[0])
                            right = self._translate_expr(inner[1])
                            pairs.append(f"({left}, {right})")
                            continue
                pairs.append(self._translate_expr(part))
            return "[" + ", ".join(pairs) + "]"
        if kind == "pair":
            if len(parts) == 2:
                return _rt_call(
                    "_hywpy_pair",
                    self._translate_expr(parts[0]),
                    self._translate_expr(parts[1]),
                )
            if len(parts) == 1:
                return _rt_call("_hywpy_pair", self._translate_expr(parts[0]), "None")
            return _rt_call("_hywpy_pair")
        if kind == "tuple":
            return _rt_call("_hywpy_tuple", *(self._translate_expr(part) for part in parts))
        rendered: list[str] = []
        for part in parts:
            if (
                kind == "vector_pair"
                and part
                and part[0].text == "{"
                and _find_matching(part, 0, "{", "}") == len(part) - 1
            ):
                inner_parts = _split_top_level(part[1:-1], ",")
                if len(inner_parts) == 2:
                    rendered.append(
                        _rt_call(
                            "_hywpy_pair",
                            self._translate_expr(inner_parts[0]),
                            self._translate_expr(inner_parts[1]),
                        )
                    )
                    continue
            if (
                kind in {"vector", "deque", "list", "array"}
                and part
                and part[0].text == "{"
                and _find_matching(part, 0, "{", "}") == len(part) - 1
            ):
                nested = self._translate_container_braces(part[1:-1], "vector")
                rendered.append(_rt_call("_hywpy_vec", nested))
            else:
                rendered.append(self._translate_expr(part))
        return "[" + ", ".join(rendered) + "]"

    def _translate_brace_list(self, tokens: list[CppToken]) -> str:
        parts = _split_top_level(tokens, ",")
        if parts == [[]] or not parts:
            return "[]"
        return "[" + ", ".join(self._translate_expr(part) for part in parts) + "]"

    def _stream_receiver(self, tokens: list[CppToken]) -> str | None:
        if not tokens:
            return None
        if tokens[0].kind != "id":
            return None
        if [token.text for token in tokens[:3]] == ["std", "::", "cin"] and len(tokens) == 3:
            return "_hywpy_cin"
        if len(tokens) == 1:
            name = tokens[0].text
            if name == "cin":
                return "_hywpy_cin"
            resolved = self._resolve_name(name)
            if name in self._stream_vars:
                return resolved
            if resolved in self._stream_vars:
                return resolved
        return None

    def _stream_variable_start(self, tokens: list[CppToken]) -> tuple[str, str, int] | None:
        if not tokens or tokens[0].kind != "id":
            return None
        resolved = self._resolve_name(tokens[0].text)
        kind = self._stream_vars.get(tokens[0].text) or self._stream_vars.get(resolved)
        if kind is None:
            return None
        if len(tokens) < 2 or tokens[1].text not in {"<<", ">>"}:
            return None
        return resolved, kind, 1

    def _ensure_cin_import(self, lines: list[str]) -> None:
        if not self._cin_imported:
            lines.append("from hywpy.runtime import cin as _hywpy_cin")
            self._cin_imported = True

    def _split_stream_operands(
        self,
        tokens: list[CppToken],
        operator: str,
    ) -> list[list[CppToken]]:
        operands: list[list[CppToken]] = []
        current: list[CppToken] = []
        depth = 0
        for token in tokens:
            if token.text in {"(", "[", "{"}:
                depth += 1
            elif token.text in {")", "]", "}"}:
                depth -= 1
            if depth == 0 and token.text == operator:
                if current:
                    operands.append(current)
                current = []
                continue
            current.append(token)
        if current:
            operands.append(current)
        return operands

    def _manipulator_expression(self, tokens: list[CppToken]) -> tuple[str, str] | None:
        texts = [token.text for token in tokens]
        if texts in (["fixed"], ["std", "::", "fixed"]):
            return "state", _rt_call("_hywpy_fixed")
        if texts in (["scientific"], ["std", "::", "scientific"]):
            return "state", _rt_call("_hywpy_scientific")
        if texts in (["defaultfloat"], ["std", "::", "defaultfloat"]):
            return "state", _rt_call("_hywpy_defaultfloat")
        if texts in (["hex"], ["std", "::", "hex"]):
            return "state", _rt_call("_hywpy_hex")
        if texts in (["oct"], ["std", "::", "oct"]):
            return "state", _rt_call("_hywpy_oct")
        if texts in (["dec"], ["std", "::", "dec"]):
            return "state", _rt_call("_hywpy_dec")
        if texts in (["boolalpha"], ["std", "::", "boolalpha"]):
            return "state", _rt_call("_hywpy_boolalpha")
        if texts in (["noboolalpha"], ["std", "::", "noboolalpha"]):
            return "state", _rt_call("_hywpy_noboolalpha")
        if texts in (["flush"], ["std", "::", "flush"], ["ends"], ["std", "::", "ends"]):
            return "ignore", ""
        start = 0
        if len(texts) >= 2 and texts[0] == "std" and texts[1] == "::":
            start = 2
        if (
            len(texts) > start + 2
            and texts[start] in {"setprecision", "setw"}
            and texts[start + 1] == "("
            and texts[-1] == ")"
        ):
            inner = self._translate_expr(tokens[start + 2 : -1])
            helper = "_hywpy_setprecision" if texts[start] == "setprecision" else "_hywpy_setw"
            return "state", _rt_call(helper, inner)
        if (
            len(texts) > start + 2
            and texts[start] == "setfill"
            and texts[start + 1] == "("
            and texts[-1] == ")"
        ):
            inner = self._translate_expr(tokens[start + 2 : -1])
            return "state", _rt_call("_hywpy_setfill", inner)
        return None

    def _translate_stream_out(
        self,
        stream_name: str,
        tokens: list[CppToken],
        owner: CppToken,
    ) -> list[str]:
        if not tokens or tokens[0].text != "<<":
            raise self._error(owner, f"{owner.text} 后缺少 '<<'")
        operands = self._split_stream_operands(tokens, "<<")
        lines: list[str] = []
        for operand in operands:
            manipulator = self._manipulator_expression(operand)
            if manipulator is not None:
                kind, expression = manipulator
                if kind == "state":
                    lines.append(expression)
                continue
            if _is_endl(operand):
                lines.append(f"{stream_name}.put_newline()")
                continue
            lines.append(f"{stream_name}.write({self._translate_expr(operand)})")
        return lines

    def _translate_stream_in(
        self,
        stream_name: str,
        tokens: list[CppToken],
        owner: CppToken,
    ) -> list[str]:
        if not tokens or tokens[0].text != ">>":
            raise self._error(owner, f"{owner.text} 后缺少 '>>'")
        targets = self._split_stream_operands(tokens, ">>")
        lines: list[str] = []
        for target in targets:
            target_text = self._translate_expr(target)
            category = self._var_types.get(target_text) if len(target) == 1 else None
            if category is None and len(target) == 1:
                category = self._var_types.get(self._resolve_name(target[0].text))
            method = {
                "int": "read_int()",
                "float": "read_float()",
                "bool": "read_bool()",
            }.get(category or "", "read_token()")
            if category == "char":
                lines.append(
                    f"{target_text} = {_rt_call('_hywpy_char', f'{stream_name}.{method}')}"
                )
            elif category == "string":
                lines.append(
                    f"{target_text} = {_rt_call('_hywpy_string', f'{stream_name}.{method}')}"
                )
            else:
                lines.append(f"{target_text} = {stream_name}.{method}")
        return lines

    def _translate_getline_statement(self, tokens: list[CppToken]) -> list[str] | None:
        start = 0
        if len(tokens) >= 2 and tokens[0].text == "std" and tokens[1].text == "::":
            start = 2
        if (
            start >= len(tokens)
            or tokens[start].text != "getline"
            or start + 3 >= len(tokens)
            or tokens[start + 1].text != "("
        ):
            return None
        close = _find_matching(tokens, start + 1, "(", ")")
        if close != len(tokens) - 1:
            return None
        parts = _split_top_level(tokens[start + 2 : close], ",")
        if len(parts) < 2:
            return None
        receiver = self._stream_receiver(parts[0])
        if receiver is None:
            return None
        lines: list[str] = []
        if receiver == "_hywpy_cin":
            self._ensure_cin_import(lines)
        target = self._translate_expr(parts[1])
        method = "getline()"
        if len(parts) >= 3:
            method = f"getline({self._translate_expr(parts[2])})"
        call = f"{receiver}.{method}"
        category = (
            self._var_types.get(self._resolve_name(parts[1][0].text))
            if len(parts[1]) == 1
            else None
        )
        if category == "string":
            call = _rt_call("_hywpy_string", call)
        lines.append(f"{target} = {call}")
        return lines

    def _translate_scanf_statement(
        self,
        tokens: list[CppToken],
        *,
        in_function: bool,
    ) -> list[str] | None:
        name = tokens[0].text
        if name not in {"scanf", "sscanf", "fscanf"} or len(tokens) < 4 or tokens[1].text != "(":
            return None
        close = _find_matching(tokens, 1, "(", ")")
        if close != len(tokens) - 1:
            return None
        parts = _split_top_level(tokens[2:close], ",")
        if len(parts) < 2:
            return None
        format_index = 0 if name == "scanf" else 1
        if len(parts) <= format_index:
            return None
        format_tokens = parts[format_index]
        if len(format_tokens) != 1 or format_tokens[0].kind != "str":
            return None
        fmt = _unquote(format_tokens[0].text)
        conversions = re.findall(r"%(?!%)(?:[*0-9]+)?(?:hh|h|ll|l|L|z)?([diuoxXfFeEgGcsp])", fmt)
        targets = parts[format_index + 1 :]
        lines: list[str] = []
        if name == "scanf":
            self._ensure_cin_import(lines)
            receiver = "_hywpy_cin"
        elif name == "fscanf":
            receiver = self._translate_expr(parts[0])
        else:
            temp = self._fresh_name("_hywpy_ss")
            lines.append(
                f"{temp} = {_rt_call('_hywpy_istringstream', self._translate_expr(parts[0]))}"
            )
            receiver = temp
        count = min(len(conversions), len(targets))
        for index in range(count):
            conversion = conversions[index]
            target_tokens = list(targets[index])
            while target_tokens and target_tokens[0].text in {"&", "*"}:
                target_tokens = target_tokens[1:]
            target_text = self._translate_expr(target_tokens)
            if conversion in {"d", "i", "u"}:
                method = "read_int()"
            elif conversion in {"x", "X", "o"}:
                method = "read_int()"
            elif conversion in {"f", "F", "e", "E", "g", "G"}:
                method = "read_float()"
            elif conversion == "c":
                lines.append(
                    f"{target_text} = {_rt_call('_hywpy_char', f'{receiver}.read_char()')}"
                )
                continue
            elif conversion == "p":
                method = "read_int()"
            else:
                method = "read_token()"
            lines.append(f"{target_text} = {receiver}.{method}")
        return lines

    def _translate_stdlib_statement(self, tokens: list[CppToken]) -> list[str] | None:
        name = tokens[0].text
        if len(tokens) < 3 or tokens[1].text != "(":
            return None
        close = _find_matching(tokens, 1, "(", ")")
        if close != len(tokens) - 1:
            return None
        parts = _split_top_level(tokens[2:close], ",")
        if name in {"strcpy", "strncpy", "strcat"}:
            if len(parts) < 2:
                return None
            dest = self._translate_expr(parts[0])
            helper = "_hywpy_" + name
            return [
                f"{dest} = {_rt_call(helper, dest, *[self._translate_expr(p) for p in parts[1:]])}"
            ]
        if name == "sprintf":
            if len(parts) < 2:
                return None
            dest = self._translate_expr(parts[0])
            call_args = ", ".join(self._translate_expr(part) for part in parts[1:])
            return [f"{dest} = {_rt_call('_hywpy_sprintf', call_args)}"]
        if name == "snprintf":
            if len(parts) < 3:
                return None
            dest = self._translate_expr(parts[0])
            call_args = ", ".join(self._translate_expr(part) for part in parts[2:])
            return [f"{dest} = {_rt_call('_hywpy_sprintf', call_args)}"]
        if name == "fgets":
            if len(parts) < 3:
                return None
            dest = self._translate_expr(parts[0])
            args = ", ".join([self._translate_expr(parts[2]), self._translate_expr(parts[1])])
            return [f"{dest} = {_rt_call('_hywpy_fgets', args)}"]
        if name == "gets":
            if not parts:
                return None
            dest = self._translate_expr(parts[0])
            return [f"{dest} = {_rt_call('_hywpy_gets')}"]
        return None

    def _translate_cout(self, tokens: list[CppToken], owner: CppToken) -> list[str]:
        if not tokens or tokens[0].text != "<<":
            raise self._error(owner, "std::cout 后缺少 '<<'")
        operands = self._split_stream_operands(tokens, "<<")
        lines: list[str] = []
        args: list[str] = []
        print_name = _builtin_attr("print") if "print" in self._shadowed_builtins else "print"
        force_fmt = any(
            (self._manipulator_expression(operand) or ("", ""))[0] == "state"
            for operand in operands
        )

        def flush_args(*, newline: bool) -> None:
            nonlocal args
            if args:
                lines.append(_print_call(args, newline=newline, print_name=print_name))
                args = []

        for operand in operands:
            manipulator = self._manipulator_expression(operand)
            if manipulator is not None:
                kind, expression = manipulator
                if kind == "state":
                    flush_args(newline=False)
                    lines.append(expression)
                continue
            if _is_endl(operand):
                if args:
                    flush_args(newline=True)
                else:
                    lines.append(_print_call([], newline=True, print_name=print_name))
                continue
            args.append(self._translate_cout_operand(operand, force_fmt=force_fmt))
        if args:
            flush_args(newline=False)
        return lines

    def _translate_cout_operand(self, tokens: list[CppToken], *, force_fmt: bool = False) -> str:
        expression = self._translate_expr(tokens)
        if force_fmt:
            return _rt_call("_hywpy_fmt", expression)
        if not tokens:
            return expression
        if len(tokens) == 1:
            token = tokens[0]
            if token.kind == "str":
                return expression
            if token.kind == "num" and "." not in token.text and "e" not in token.text.lower():
                return expression
            if token.kind == "id":
                if token.text in {"true", "false"}:
                    return _rt_call("_hywpy_fmt", expression)
                category = self._var_types.get(self._resolve_name(token.text))
                if category in {"int", "char", "string"}:
                    return expression
                if category in {"bool", "float"}:
                    return _rt_call("_hywpy_fmt", expression)
        return _rt_call("_hywpy_fmt", expression)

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
            if category == "char":
                lines.append(f"{target_text} = {_rt_call('_hywpy_char', f'_hywpy_cin.{method}')}")
            else:
                lines.append(f"{target_text} = _hywpy_cin.{method}")
        return lines

    # ------------------------------------------------------------- type hints
    def _record_declared_type(
        self,
        name: str,
        type_tokens: list[CppToken],
        rhs: list[CppToken] | None,
    ) -> None:
        kind = _container_kind(type_tokens)
        if kind in _STREAM_KINDS:
            self._stream_vars[name] = kind
        else:
            self._stream_vars.pop(name, None)
        if kind:
            self._var_containers[name] = kind
        else:
            self._var_containers.pop(name, None)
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
    def _subscript_lvalue(
        self,
        tokens: list[CppToken],
        index: int,
    ) -> tuple[list[CppToken], list[list[CppToken]], int] | None:
        if index < 0 or index >= len(tokens):
            return None
        if tokens[index].kind != "id" or index + 1 >= len(tokens) or tokens[index + 1].text != "[":
            return None
        keys: list[list[CppToken]] = []
        cursor = index + 1
        while cursor < len(tokens) and tokens[cursor].text == "[":
            close = _find_matching(tokens, cursor, "[", "]")
            if close is None:
                return None
            keys.append(tokens[cursor + 1 : close])
            cursor = close + 1
        if not keys:
            return None
        return tokens[index : index + 1], keys, cursor

    def _emit_subscript_inc(
        self,
        root_tokens: list[CppToken],
        key_groups: list[list[CppToken]],
        delta: str,
        *,
        postfix: bool,
    ) -> str:
        base = self._translate_expr(root_tokens)
        keys = [self._translate_expr(group) for group in key_groups]
        if len(keys) == 1:
            helper = "_hywpy_post_inc" if postfix else "_hywpy_pre_inc"
            return _rt_call(helper, base, keys[0], delta)
        helper = "_hywpy_post_inc_path" if postfix else "_hywpy_pre_inc_path"
        key_list = "[" + ", ".join(keys) + "]"
        return _rt_call(helper, base, key_list, delta)

    def _algorithm_receiver(
        self,
        left: list[CppToken],
        right: list[CppToken],
    ) -> tuple[str, list[CppToken]] | None:
        def prefix(part: list[CppToken], expected: str) -> list[CppToken] | None:
            if (
                len(part) >= 4
                and part[-4].text == "."
                and part[-3].text == expected
                and part[-2].text == "("
                and part[-1].text == ")"
            ):
                return part[:-4]
            return None

        left_prefix = prefix(left, "begin")
        right_prefix = prefix(right, "end")
        if left_prefix is None or right_prefix is None:
            return None
        if [token.text for token in left_prefix] != [token.text for token in right_prefix]:
            return None
        return self._translate_expr(left_prefix), left_prefix

    def _iterator_offset(self, tokens: list[CppToken]) -> str | None:
        while (
            len(tokens) >= 2
            and tokens[0].text == "("
            and _find_matching(tokens, 0, "(", ")") == len(tokens) - 1
        ):
            tokens = tokens[1:-1]
        if not tokens:
            return None
        plus = _find_top_level_token(tokens, "+")
        if plus is not None:
            left = tokens[:plus]
            right = tokens[plus + 1 :]
            if (
                len(left) >= 4
                and left[-4].text == "."
                and left[-3].text == "begin"
                and left[-2].text == "("
                and left[-1].text == ")"
                and right
            ):
                return self._translate_expr(right)
            if (
                len(right) >= 4
                and right[-4].text == "."
                and right[-3].text == "begin"
                and right[-2].text == "("
                and right[-1].text == ")"
                and left
            ):
                return self._translate_expr(left)
        return self._translate_expr(tokens)

    def _back_inserter_target(self, tokens: list[CppToken]) -> str | None:
        if not tokens:
            return None
        index = 0
        if len(tokens) >= 2 and tokens[0].text == "std" and tokens[1].text == "::":
            index = 2
        if index >= len(tokens) or tokens[index].kind != "id":
            return None
        name = tokens[index].text
        index += 1
        if name == "back_insert_iterator":
            if index >= len(tokens) or tokens[index].text != "<":
                return None
            after_template = _skip_template_args(tokens, index)
            if after_template is None:
                return None
            index = after_template
        elif name != "back_inserter":
            return None
        if index >= len(tokens) or tokens[index].text != "(":
            return None
        close = _find_matching(tokens, index, "(", ")")
        if close is None or close != len(tokens) - 1 or close == index + 1:
            return None
        return self._translate_expr(tokens[index + 1 : close])

    def _translate_algorithm_deref(
        self,
        tokens: list[CppToken],
        star_index: int,
    ) -> tuple[str, int] | None:
        start = star_index + 1
        if (
            start + 1 < len(tokens)
            and tokens[start].text == "std"
            and tokens[start + 1].text == "::"
        ):
            start += 2
        if (
            start + 1 >= len(tokens)
            or tokens[start].text
            not in {"max_element", "min_element", "lower_bound", "upper_bound", "find"}
            or tokens[start + 1].text != "("
        ):
            return None
        open_index = start + 1
        close = _find_matching(tokens, open_index, "(", ")")
        if close is None:
            return None
        algorithm = self._algorithm_call(tokens[start : close + 1])
        if algorithm is None:
            return None
        args = _split_top_level(tokens[open_index + 1 : close], ",")
        if len(args) < 2:
            return None
        receiver = self._algorithm_receiver(args[0], args[1])
        if receiver is None:
            return None
        return _rt_call("_hywpy_iter_deref", receiver[0], algorithm), close + 1

    def _algorithm_call(self, tokens: list[CppToken]) -> str | None:
        if not tokens:
            return None
        start = 0
        if len(tokens) >= 2 and tokens[0].text == "std" and tokens[1].text == "::":
            start = 2
        if start + 1 >= len(tokens) or tokens[start].kind != "id":
            return None
        name = tokens[start].text
        if name not in _ALGORITHM_CALLS or tokens[start + 1].text != "(":
            return None
        open_index = start + 1
        close = _find_matching(tokens, open_index, "(", ")")
        if close is None:
            return None
        suffix = tokens[close + 1 :]
        if suffix:
            if not (
                name
                in {
                    "lower_bound",
                    "upper_bound",
                    "find",
                    "count",
                    "unique",
                    "max_element",
                    "min_element",
                }
                and len(suffix) >= 6
                and suffix[0].text == "-"
                and suffix[1].kind == "id"
                and suffix[2].text == "."
                and suffix[3].text == "begin"
                and suffix[4].text == "("
                and suffix[5].text == ")"
            ):
                return None
        args = _split_top_level(tokens[open_index + 1 : close], ",")
        helper = _ALGORITHM_CALLS[name]

        if name in {"lower_bound", "upper_bound", "count", "find"}:
            if len(args) < 3:
                return None
            receiver = self._algorithm_receiver(args[0], args[1])
            if receiver is None:
                return None
            value = self._translate_expr(args[2])
            return _rt_call(helper, receiver[0], value)
        if name in {"max_element", "min_element"}:
            if len(args) < 2:
                return None
            receiver = self._algorithm_receiver(args[0], args[1])
            if receiver is None:
                return None
            if len(args) >= 3:
                comparator = self._translate_expr(args[2])
                return _rt_call(helper, receiver[0], comparator)
            return _rt_call(helper, receiver[0])
        if name in {"accumulate", "fill", "iota"}:
            if len(args) < 3:
                return None
            receiver = self._algorithm_receiver(args[0], args[1])
            if receiver is None:
                return None
            return _rt_call(helper, receiver[0], self._translate_expr(args[2]))
        if name in {"reverse", "unique", "next_permutation", "prev_permutation"}:
            if len(args) < 2:
                return None
            receiver = self._algorithm_receiver(args[0], args[1])
            if receiver is None:
                return None
            return _rt_call(helper, receiver[0])
        if name in {"rotate", "nth_element", "partial_sort", "inplace_merge"}:
            if len(args) < 3:
                return None
            receiver = self._algorithm_receiver(args[0], args[2])
            if receiver is None:
                return None
            offset = self._iterator_offset(args[1])
            if offset is None:
                return None
            if len(args) >= 4:
                comparator = self._translate_expr(args[3])
                return _rt_call(helper, receiver[0], offset, comparator)
            return _rt_call(helper, receiver[0], offset)
        if name == "merge":
            if len(args) >= 5:
                left = self._algorithm_receiver(args[0], args[1])
                right = self._algorithm_receiver(args[2], args[3])
                destination = self._back_inserter_target(args[4])
                if left is None or right is None or destination is None:
                    return None
                if len(args) >= 6:
                    comparator = self._translate_expr(args[5])
                    return _rt_call("_hywpy_merge_into", left[0], right[0], destination, comparator)
                return _rt_call("_hywpy_merge_into", left[0], right[0], destination)
            if len(args) == 4:
                left = self._algorithm_receiver(args[0], args[1])
                right = self._algorithm_receiver(args[2], args[3])
                if left is None or right is None:
                    return None
                return _rt_call(helper, left[0], right[0])
            return None
        return None

    def _sleep_for_call(self, tokens: list[CppToken]) -> str | None:
        texts = [token.text for token in tokens]
        prefixes = (
            ["std", "::", "this_thread", "::", "sleep_for"],
            ["this_thread", "::", "sleep_for"],
            ["std", "::", "sleep_for"],
            ["sleep_for"],
        )
        open_index: int | None = None
        for prefix in prefixes:
            if (
                texts[: len(prefix)] == prefix
                and len(tokens) > len(prefix)
                and tokens[len(prefix)].text == "("
            ):
                open_index = len(prefix)
                break
        if open_index is None:
            return None
        close = _find_matching(tokens, open_index, "(", ")")
        if close is None:
            return None
        inner = tokens[open_index + 1 : close]
        unit_helpers = {
            "nanoseconds": "_hywpy_sleep_ms",
            "microseconds": "_hywpy_sleep_us",
            "milliseconds": "_hywpy_sleep_ms",
            "seconds": "_hywpy_sleep_seconds",
            "minutes": "_hywpy_sleep_seconds",
            "hours": "_hywpy_sleep_seconds",
        }
        unit_scale = {
            "nanoseconds": ("/ 1000000", "_hywpy_sleep_ms"),
            "microseconds": (None, "_hywpy_sleep_us"),
            "milliseconds": (None, "_hywpy_sleep_ms"),
            "seconds": (None, "_hywpy_sleep_seconds"),
            "minutes": ("* 60", "_hywpy_sleep_seconds"),
            "hours": ("* 3600", "_hywpy_sleep_seconds"),
        }
        start = 0
        if len(inner) >= 2 and inner[0].text == "std" and inner[1].text == "::":
            start = 2
        if (
            start < len(inner)
            and inner[start].text == "chrono"
            and start + 1 < len(inner)
            and inner[start + 1].text == "::"
        ):
            start += 2
        if start < len(inner) and inner[start].text in unit_helpers:
            unit = inner[start].text
            if start + 1 < len(inner) and inner[start + 1].text == "(":
                unit_close = _find_matching(inner, start + 1, "(", ")")
                if unit_close is not None:
                    value = self._translate_expr(inner[start + 2 : unit_close])
                    scale, helper = unit_scale[unit]
                    if scale:
                        value = f"({value}) {scale}"
                    return _rt_call(helper, value)
        if len(inner) >= 2 and inner[-1].kind == "id" and inner[-2].kind == "num":
            short_units = {
                "ns": "nanoseconds",
                "us": "microseconds",
                "ms": "milliseconds",
                "s": "seconds",
                "min": "minutes",
                "h": "hours",
            }
            if inner[-1].text in short_units:
                unit = short_units[inner[-1].text]
                value = self._translate_expr(inner[:-1])
                scale, helper = unit_scale[unit]
                if scale:
                    value = f"({value}) {scale}"
                return _rt_call(helper, value)
        return None

    def _translate_mid_chrono_call(
        self,
        tokens: list[CppToken],
        index: int,
    ) -> tuple[str, int] | None:
        cursor = index
        if (
            cursor + 1 < len(tokens)
            and tokens[cursor].text == "std"
            and tokens[cursor + 1].text == "::"
        ):
            cursor += 2
        if (
            cursor + 1 >= len(tokens)
            or tokens[cursor].text != "chrono"
            or tokens[cursor + 1].text != "::"
        ):
            return None
        cursor += 2
        if cursor >= len(tokens):
            return None
        head = tokens[cursor].text
        end: int | None = None
        if head == "duration_cast" and cursor + 1 < len(tokens) and tokens[cursor + 1].text == "<":
            template_end = _skip_template_args(tokens, cursor + 1)
            if template_end < len(tokens) and tokens[template_end].text == "(":
                close = _find_matching(tokens, template_end, "(", ")")
                if close is not None:
                    end = close + 1
        elif (
            head
            in {
                "nanoseconds",
                "microseconds",
                "milliseconds",
                "seconds",
                "minutes",
                "hours",
            }
            and cursor + 1 < len(tokens)
            and tokens[cursor + 1].text == "("
        ):
            close = _find_matching(tokens, cursor + 1, "(", ")")
            if close is not None:
                end = close + 1
        elif head in {"steady_clock", "system_clock", "high_resolution_clock"}:
            if (
                cursor + 4 < len(tokens)
                and tokens[cursor + 1].text == "::"
                and tokens[cursor + 2].text == "now"
                and tokens[cursor + 3].text == "("
                and tokens[cursor + 4].text == ")"
            ):
                end = cursor + 5
                chain = [
                    ".",
                    "time_since_epoch",
                    "(",
                    ")",
                    ".",
                    "count",
                    "(",
                    ")",
                ]
                if (
                    end + len(chain) <= len(tokens)
                    and [token.text for token in tokens[end : end + len(chain)]] == chain
                ):
                    end += len(chain)
        if end is None:
            return None
        translation = self._chrono_call(tokens[index:end])
        if translation is None:
            return None
        return translation, end

    def _chrono_call(self, tokens: list[CppToken]) -> str | None:
        if not tokens:
            return None
        texts = [token.text for token in tokens]
        for prefix in (
            ["std", "::", "chrono", "::", "steady_clock", "::", "now", "(", ")"],
            ["std", "::", "chrono", "::", "system_clock", "::", "now", "(", ")"],
            [
                "std",
                "::",
                "chrono",
                "::",
                "high_resolution_clock",
                "::",
                "now",
                "(",
                ")",
            ],
            ["chrono", "::", "steady_clock", "::", "now", "(", ")"],
            ["chrono", "::", "system_clock", "::", "now", "(", ")"],
            ["chrono", "::", "high_resolution_clock", "::", "now", "(", ")"],
            ["steady_clock", "::", "now", "(", ")"],
            ["system_clock", "::", "now", "(", ")"],
        ):
            if texts[: len(prefix)] == prefix:
                result = _rt_call("_hywpy_steady_now")
                rest = texts[len(prefix) :]
                if rest == [".", "time_since_epoch", "(", ")", ".", "count", "(", ")"]:
                    return result + ".time_since_epoch().count()"
                return result
        unit_names = {
            "nanoseconds": "ns",
            "microseconds": "us",
            "milliseconds": "ms",
            "seconds": "s",
            "minutes": "min",
            "hours": "h",
        }
        start = 0
        if texts[:2] == ["std", "::"]:
            start = 2
        if (
            start + 1 < len(tokens)
            and tokens[start].text == "chrono"
            and tokens[start + 1].text == "::"
        ):
            start += 2
        if start >= len(tokens):
            return None
        if (
            tokens[start].text == "duration_cast"
            and start + 1 < len(tokens)
            and tokens[start + 1].text == "<"
        ):
            end = _skip_template_args(tokens, start + 1)
            if end is not None and end < len(tokens) and tokens[end].text == "(":
                close = _find_matching(tokens, end, "(", ")")
                unit_tokens = tokens[start + 2 : end - 1]
                unit_name = next(
                    (unit_names[token.text] for token in unit_tokens if token.text in unit_names),
                    None,
                )
                if close is not None and unit_name is not None and close == len(tokens) - 1:
                    value = self._translate_expr(tokens[end + 1 : close])
                    return _rt_call("_hywpy_duration_cast", value, repr(unit_name))
        if (
            tokens[start].text in unit_names
            and start + 1 < len(tokens)
            and tokens[start + 1].text == "("
        ):
            close = _find_matching(tokens, start + 1, "(", ")")
            if close is not None and close == len(tokens) - 1:
                value = self._translate_expr(tokens[start + 2 : close])
                return _rt_call("_hywpy_duration_cast", value, repr(unit_names[tokens[start].text]))
        return None

    def _translate_get_call(
        self,
        tokens: list[CppToken],
        index: int,
    ) -> tuple[str, int] | None:
        if index + 1 >= len(tokens) or tokens[index + 1].text != "<":
            return None
        template_end = _skip_template_args(tokens, index + 1)
        if template_end is None or template_end >= len(tokens) or tokens[template_end].text != "(":
            return None
        index_token = next(
            (token for token in tokens[index + 2 : template_end - 1] if token.kind == "num"),
            None,
        )
        if index_token is None:
            return None
        close = _find_matching(tokens, template_end, "(", ")")
        if close is None:
            return None
        subject = self._translate_expr(tokens[template_end + 1 : close])
        return f"{subject}[{int(index_token.text)}]", close + 1

    def _translate_function_call(
        self,
        tokens: list[CppToken],
        index: int,
    ) -> tuple[str, int] | None:
        token = tokens[index]
        if token.kind != "id" or index + 1 >= len(tokens) or tokens[index + 1].text != "(":
            return None
        if index > 0 and tokens[index - 1].text in {".", "->", "::"}:
            return None
        name = token.text
        close = _find_matching(tokens, index + 1, "(", ")")
        if close is None:
            return None
        arg_tokens = tokens[index + 2 : close]
        args = _split_top_level(arg_tokens, ",") if arg_tokens else []
        end = close + 1
        if name == "getline":
            if len(args) < 2:
                return None
            receiver = self._stream_receiver(args[0])
            if receiver is None:
                return None
            if receiver == "_hywpy_cin":
                receiver = _rt_attr("cin")
            target = self._translate_expr(args[1])
            method = "getline()"
            if len(args) >= 3:
                method = f"getline({self._translate_expr(args[2])})"
            return f"({target} := {receiver}.{method})", end
        if name == "freopen":
            if len(args) < 3:
                return None
            third = [item.text for item in args[2]]
            target_name = (
                third[-1] if third and third[-1] in {"stdin", "stdout", "stderr"} else None
            )
            if target_name is None:
                target_expr = self._translate_expr(args[2])
            else:
                target_expr = repr(target_name)
            return (
                _rt_call(
                    "_hywpy_freopen",
                    self._translate_expr(args[0]),
                    self._translate_expr(args[1]),
                    target_expr,
                ),
                end,
            )
        if name == "make_pair" and len(args) == 2:
            return _rt_call(
                "_hywpy_make_pair", self._translate_expr(args[0]), self._translate_expr(args[1])
            ), end
        if name in {"lower_bound", "upper_bound", "count", "find"} and len(args) == 3:
            left = args[0]
            right = args[1]
            if (
                len(left) >= 4
                and len(right) >= 4
                and left[-4].text == "."
                and left[-3].text == "begin"
                and left[-2].text == "("
                and left[-1].text == ")"
                and right[-4].text == "."
                and right[-3].text == "end"
                and right[-2].text == "("
                and right[-1].text == ")"
                and [item.text for item in left[:-4]] == [item.text for item in right[:-4]]
            ):
                container = self._translate_expr(left[:-4])
                value = self._translate_expr(args[2])
                return _rt_call(_ALGORITHM_CALLS[name], container, value), end
        if name in _MATH_FUNCTIONS and _MATH_FUNCTIONS[name] is not None:
            arg_text = ", ".join(self._translate_expr(arg) for arg in args)
            return f"{_math_attr(_MATH_FUNCTIONS[name])}({arg_text})", end
        if name in _STD_RUNTIME_FUNCTIONS and _STD_RUNTIME_FUNCTIONS[name] is not None:
            helper = _STD_RUNTIME_FUNCTIONS[name]
            arg_text = ", ".join(self._translate_expr(arg) for arg in args)
            if name in {"fopen", "fclose", "fprintf", "fputs", "fgets"}:
                return f"{_rt_attr(helper)}({arg_text})", end
            return f"{_rt_attr(helper)}({arg_text})", end
        return None

    def _translate_stream_extraction_expression(self, tokens: list[CppToken]) -> str | None:
        texts = [token.text for token in tokens]
        receiver: str | None = None
        rest: list[CppToken] = []
        if texts[:4] == ["std", "::", "cin", ">>"]:
            receiver = _rt_attr("cin")
            rest = tokens[4:]
        elif texts[:2] == ["cin", ">>"]:
            receiver = _rt_attr("cin")
            rest = tokens[2:]
        elif (
            len(tokens) >= 3
            and tokens[0].kind == "id"
            and tokens[1].text == ">>"
            and (
                tokens[0].text in self._stream_vars
                or self._resolve_name(tokens[0].text) in self._stream_vars
            )
        ):
            receiver = self._resolve_name(tokens[0].text)
            rest = tokens[2:]
        if receiver is None:
            return None
        targets = (
            _split_top_level(rest, ">>") if any(token.text == ">>" for token in rest) else [rest]
        )
        checks: list[str] = []
        for target in targets:
            if not target:
                continue
            target_text = self._translate_expr(target)
            category = (
                self._var_types.get(self._resolve_name(target[0].text))
                if len(target) == 1
                else None
            )
            method = {
                "int": "read_int_or_none()",
                "float": "read_float_or_none()",
                "bool": "read_bool_or_none()",
            }.get(category or "", "read_token_or_none()")
            checks.append(f"(({target_text} := {receiver}.{method}) is not None)")
        if not checks:
            return None
        return " and ".join(checks) if len(checks) > 1 else checks[0]

    def _translate_sizeof(self, tokens: list[CppToken]) -> str:
        names = [token.text for token in tokens if token.kind == "id"]
        if any(token.text == "*" for token in tokens):
            return "8"
        if "long" in names and "double" in names:
            return "16"
        if "double" in names:
            return "8"
        if "long" in names:
            return "8"
        if "short" in names:
            return "2"
        if any(name in names for name in {"char", "bool", "int8_t", "uint8_t"}):
            return "1"
        if any(name in names for name in {"int", "float", "int32_t", "uint32_t"}):
            return "4"
        if any(name in names for name in {"size_t", "int64_t", "uint64_t"}):
            return "8"
        if _is_type_spec(tokens):
            return "4"
        return _rt_call("_hywpy_sizeof", self._translate_expr(tokens))

    def _hoist_multistatement_lambda(
        self,
        param_tokens: list[CppToken],
        params: list[str],
        body_tokens: list[CppToken],
        lambda_token: CppToken,
    ) -> str:
        name = self._fresh_name("_hywpy_lambda")
        segments = _split_top_level(param_tokens, ",", angle_aware=True) if param_tokens else []
        param_decls: list[str] = []
        for position, param_name in enumerate(params):
            default_expr: str | None = None
            if position < len(segments):
                assignment = _find_top_level_assignment(segments[position])
                if assignment is not None and assignment[1] == "=":
                    default_expr = self._translate_expr(assignment[2])
            if default_expr is not None:
                param_decls.append(f"{param_name}={default_expr}")
            else:
                param_decls.append(param_name)
        body_parts: list[str] = []
        previous_line: int | None = None
        for token in body_tokens:
            if previous_line is not None and token.line != previous_line:
                body_parts.append("\n")
            elif body_parts:
                body_parts.append(" ")
            body_parts.append(token.text)
            previous_line = token.line
        body_source = "".join(body_parts)
        synthetic_source = f"void {name}({', '.join(param_decls)}) {{\n{body_source}\n}}"
        synthetic_tokens = tokenize_cpp(synthetic_source)
        sub = _Transpiler(self._module, synthetic_tokens, [])
        sub._known_classes = set(self._known_classes)
        sub._enum_names = set(self._enum_names)
        sub._var_types = dict(self._var_types)
        sub._var_containers = dict(self._var_containers)
        sub._stream_vars = dict(self._stream_vars)
        sub._pointer_targets = {
            key: value for key, value in self._pointer_targets.items() if key not in params
        }
        sub._iterator_targets = {
            key: value for key, value in self._iterator_targets.items() if key not in params
        }
        sub._field_scopes = list(self._field_scopes)
        sub._local_name_scopes = list(self._local_name_scopes)
        sub._scope_aliases = [dict(self._scope_aliases[-1])]
        for param_name in params:
            sub._scope_aliases[-1].pop(param_name, None)
        generated = sub.run().source
        for line in generated.splitlines():
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip(" "))
            relative_level = indent // 4
            self._pending_lambda_preludes.append((relative_level, line[indent:], lambda_token.line))
        return name

    def _translate_lambda_expression(
        self,
        tokens: list[CppToken],
        index: int,
    ) -> tuple[str, int] | None:
        if index > 0:
            previous = tokens[index - 1].text
            if previous not in {
                "=",
                "(",
                "[",
                "{",
                ",",
                ";",
                ":",
                "?",
                "return",
                "case",
                "throw",
                "&&",
                "||",
                "!",
                "+",
                "-",
                "*",
                "/",
                "%",
                "&",
                "|",
                "^",
                "~",
                "==",
                "!=",
                "<",
                ">",
                "<=",
                ">=",
                "<<",
                ">>",
                "+=",
                "-=",
                "*=",
                "/=",
                "%=",
                "&=",
                "|=",
                "^=",
            }:
                return None
        close_capture = _find_matching(tokens, index, "[", "]")
        if close_capture is None:
            return None
        cursor = close_capture + 1
        if cursor >= len(tokens) or tokens[cursor].text not in {
            "(",
            "{",
            "mutable",
            "noexcept",
            "->",
        }:
            return None
        params: list[str] = []
        param_tokens: list[CppToken] = []
        if tokens[cursor].text == "(":
            close_params = _find_matching(tokens, cursor, "(", ")")
            if close_params is None:
                return None
            param_tokens = tokens[cursor + 1 : close_params]
            params = self._lambda_param_names(param_tokens)
            cursor = close_params + 1
        while cursor < len(tokens) and tokens[cursor].text != "{":
            text = tokens[cursor].text
            if text in {"mutable", "noexcept"}:
                cursor += 1
                if cursor < len(tokens) and tokens[cursor].text == "(":
                    close_spec = _find_matching(tokens, cursor, "(", ")")
                    if close_spec is None:
                        return None
                    cursor = close_spec + 1
                continue
            if text == "->":
                cursor += 1
                while cursor < len(tokens) and tokens[cursor].text != "{":
                    cursor += 1
                continue
            return None
        if cursor >= len(tokens) or tokens[cursor].text != "{":
            return None
        close_body = _find_matching(tokens, cursor, "{", "}")
        if close_body is None:
            return None
        body_tokens = tokens[cursor + 1 : close_body]
        trimmed = list(body_tokens)
        while trimmed and trimmed[-1].text == ";":
            trimmed = trimmed[:-1]
        segments = [segment for segment in _split_top_level(trimmed, ";") if segment]
        simple_body = not trimmed or (len(segments) == 1 and segments[0][0].text == "return")
        if simple_body:
            prelude_count = len(self._pending_lambda_preludes)
            body_expr = self._translate_lambda_body(body_tokens, params, tokens[index])
            if body_expr is not None and len(self._pending_lambda_preludes) == prelude_count:
                params_text = ", ".join(params)
                lambda_text = (
                    f"(lambda {params_text}: {body_expr})"
                    if params_text
                    else f"(lambda: {body_expr})"
                )
                return lambda_text, close_body + 1
            del self._pending_lambda_preludes[prelude_count:]
            return (
                self._hoist_multistatement_lambda(param_tokens, params, body_tokens, tokens[index]),
                close_body + 1,
            )
        name = self._hoist_multistatement_lambda(param_tokens, params, body_tokens, tokens[index])
        return name, close_body + 1

    def _lambda_param_names(self, tokens: list[CppToken]) -> list[str]:
        if not tokens or (len(tokens) == 1 and tokens[0].text == "void"):
            return []
        names: list[str] = []
        for position, segment in enumerate(_split_top_level(tokens, ",", angle_aware=True)):
            if not segment:
                continue
            split = _find_top_level_assignment(segment)
            if split is not None and split[1] == "=":
                segment = split[0]
            if not segment:
                continue
            if _is_type_spec(segment):
                names.append(self._fresh_name(f"_hywpy_arg{position}"))
                continue
            name = _declarator_name(segment)
            if name is None:
                names.append(self._fresh_name(f"_hywpy_arg{position}"))
            else:
                names.append(name)
        return names

    def _translate_lambda_body(
        self,
        body_tokens: list[CppToken],
        params: list[str],
        lambda_token: CppToken,
    ) -> str | None:
        while body_tokens and body_tokens[-1].text == ";":
            body_tokens = body_tokens[:-1]
        if not body_tokens:
            return "None"
        segments = [segment for segment in _split_top_level(body_tokens, ";") if segment]
        if len(segments) == 1 and segments[0][0].text == "return":
            expression_tokens = segments[0][1:]
            if not expression_tokens:
                return "None"
            self._scope_aliases.append({name: name for name in params})
            saved_pointers = {
                name: self._pointer_targets.pop(name)
                for name in params
                if name in self._pointer_targets
            }
            try:
                return self._translate_expr(expression_tokens)
            finally:
                self._scope_aliases.pop()
                self._pointer_targets.update(saved_pointers)
        raise self._error(
            lambda_token,
            "暂不支持多语句 Lambda 体",
            hint="请先把 Lambda 写成单个 return 表达式，或改写为命名函数/标准 C++ 原生编译",
        )

    def _translate_expr(self, tokens: list[CppToken]) -> str:
        if not tokens:
            return ""
        if tokens[0].text in {"std", "ios"} and len(tokens) >= 4:
            flag_start = 2 if tokens[0].text == "std" else 0
            if (
                tokens[flag_start].text == "ios"
                and tokens[flag_start + 1].text == "::"
                and tokens[flag_start + 2].kind == "id"
            ):
                flag = tokens[flag_start + 2].text
                flag_expression = _ios_flag_expression(flag)
                if flag_expression is not None:
                    if len(tokens) == flag_start + 3:
                        return flag_expression
                    rest = self._translate_expr(tokens[flag_start + 3 :])
                    return f"{flag_expression} {rest}" if rest else flag_expression
        extraction = self._translate_stream_extraction_expression(tokens)
        if extraction is not None:
            return extraction
        algorithm = self._algorithm_call(tokens)
        if algorithm is not None:
            return algorithm
        if (
            tokens[0].text == "std"
            or tokens[0].text in {"this_thread", "chrono"}
            or tokens[0].text == "sleep_for"
        ):
            sleep_call = self._sleep_for_call(tokens)
            if sleep_call is not None:
                return sleep_call
            chrono_call = self._chrono_call(tokens)
            if chrono_call is not None:
                return chrono_call
        if tokens[0].text in {"this_thread", "sleep_for", "chrono"}:
            sleep_call = self._sleep_for_call(tokens)
            if sleep_call is not None:
                return sleep_call
            chrono_call = self._chrono_call(tokens)
            if chrono_call is not None:
                return chrono_call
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
            if text == "[":
                lambda_result = self._translate_lambda_expression(tokens, index)
                if lambda_result is not None:
                    lambda_text, end = lambda_result
                    pieces.append(lambda_text)
                    index = end
                    continue
            if text in {"++", "--"} and index + 1 < count:
                lv = self._subscript_lvalue(tokens, index + 1)
                if lv is not None:
                    base_tokens, key_groups, end = lv
                    delta = "1" if text == "++" else "-1"
                    pieces.append(
                        self._emit_subscript_inc(
                            base_tokens,
                            key_groups,
                            delta,
                            postfix=False,
                        )
                    )
                    index = end
                    continue
            if text == "*" and index + 1 < count and tokens[index + 1].kind == "id":
                previous_text = tokens[index - 1].text if index > 0 else None
                unary_context = previous_text is None or previous_text in {
                    "(",
                    "[",
                    "{",
                    ",",
                    "=",
                    "+=",
                    "-=",
                    "*=",
                    "/=",
                    "%=",
                    "!",
                    "&&",
                    "||",
                    "?",
                    ":",
                    "return",
                    "<<",
                    ">>",
                    "+",
                    "-",
                    "*",
                    "/",
                    "%",
                    "==",
                    "!=",
                    "<",
                    ">",
                    "<=",
                    ">=",
                }
                if unary_context:
                    algorithm_deref = self._translate_algorithm_deref(tokens, index)
                    if algorithm_deref is not None:
                        pieces.append(algorithm_deref[0])
                        index = algorithm_deref[1]
                        continue
                    pointer_name = tokens[index + 1].text
                    resolved_pointer = self._resolve_name(pointer_name)
                    pointer_expr = self._pointer_targets.get(pointer_name)
                    if pointer_expr is None:
                        pointer_expr = self._pointer_targets.get(resolved_pointer)
                    if pointer_expr is not None:
                        pieces.append(pointer_expr)
                        index += 2
                        continue
                    iterator_container = self._iterator_targets.get(pointer_name)
                    if iterator_container is None:
                        iterator_container = self._iterator_targets.get(resolved_pointer)
                    if iterator_container is not None:
                        pieces.append(f"{iterator_container}[{resolved_pointer}]")
                        index += 2
                        continue
                    if index + 2 >= count or tokens[index + 2].text not in {".", "->", "[", "("}:
                        operand = self._translate_expr(tokens[index + 1 : index + 2])
                        pieces.append(_rt_call("_hywpy_deref", operand))
                        index += 2
                        continue
            lv = self._subscript_lvalue(tokens, index)
            if lv is not None:
                base_tokens, key_groups, end = lv
                if end < count and tokens[end].text in {"++", "--"}:
                    delta = "1" if tokens[end].text == "++" else "-1"
                    pieces.append(
                        self._emit_subscript_inc(
                            base_tokens,
                            key_groups,
                            delta,
                            postfix=True,
                        )
                    )
                    index = end + 1
                    continue
            if token.kind == "str" and text.startswith("'"):
                pieces.append(_rt_call("_hywpy_char", text))
                index += 1
                continue
            if (
                token.kind == "id"
                and text == "string"
                and index + 2 < count
                and tokens[index + 1].text == "::"
                and tokens[index + 2].text == "npos"
            ):
                pieces.append("-1")
                index += 3
                continue
            if text == "(":
                close = _find_matching(tokens, index, "(", ")")
                if close is not None:
                    inside = tokens[index + 1 : close]
                    if close + 1 < count and inside and _is_type_spec(inside):
                        operand_end = _cast_operand_end(tokens, close + 1)
                        if operand_end is not None and operand_end > close + 1:
                            cast_function = _cast_function(inside)
                            operand = self._translate_expr(tokens[close + 1 : operand_end])
                            pieces.append(f"{cast_function}({operand})")
                            index = operand_end
                            continue
                    pieces.append(f"( {self._translate_expr(inside)} )")
                    index = close + 1
                    continue
            if (
                token.kind == "id"
                and text == "printf"
                and index + 1 < count
                and tokens[index + 1].text == "("
            ):
                close = _find_matching(tokens, index + 1, "(", ")")
                if close is not None:
                    inner = self._translate_expr(tokens[index + 2 : close])
                    pieces.append(
                        _rt_call("_hywpy_printf", inner) if inner else _rt_call("_hywpy_printf")
                    )
                    index = close + 1
                    continue
            if text in {"true", "false", "NULL", "nullptr"} and token.kind == "id":
                pieces.append(
                    {"true": "True", "false": "False", "NULL": "None", "nullptr": "None"}[text]
                )
                index += 1
                continue
            if (
                token.kind == "id"
                and text in {"cin", "cout", "cerr", "clog"}
                and index + 1 < count
                and tokens[index + 1].text in {".", "->"}
            ):
                pieces.append(_rt_attr(text))
                index += 1
                continue
            if (
                token.kind == "id"
                and text == "ios"
                and index + 2 < count
                and tokens[index + 1].text == "::"
                and tokens[index + 2].kind == "id"
            ):
                flag_expression = _ios_flag_expression(tokens[index + 2].text)
                if flag_expression is not None:
                    pieces.append(flag_expression)
                    index += 3
                    continue
            if token.kind == "id" and not (
                index > 0 and tokens[index - 1].text in {".", "->", "::"}
            ):
                if text in self._macros:
                    pieces.append(self._expand_macro(text))
                    index += 1
                    continue
                constant_call = _BUILTIN_CONSTANTS.get(text)
                if constant_call is not None:
                    pieces.append(constant_call)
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
                pieces.append(f"{_builtin_attr('len')}({self._resolve_name(text)})")
                index += 5
                continue
            if (
                token.kind == "id"
                and index + 4 < count
                and tokens[index + 1].text == "."
                and tokens[index + 2].text == "begin"
                and tokens[index + 3].text == "("
                and tokens[index + 4].text == ")"
                and not self._is_map_container(text)
            ):
                pieces.append("0")
                index += 5
                continue
            if (
                token.kind == "id"
                and index + 4 < count
                and tokens[index + 1].text == "."
                and tokens[index + 2].text == "end"
                and tokens[index + 3].text == "("
                and tokens[index + 4].text == ")"
                and not self._is_map_container(text)
            ):
                pieces.append(f"{_builtin_attr('len')}({self._resolve_name(text)})")
                index += 5
                continue
            if token.kind == "id" and (
                (text == "chrono" and index + 1 < count and tokens[index + 1].text == "::")
                or (
                    text == "std"
                    and index + 3 < count
                    and tokens[index + 1].text == "::"
                    and tokens[index + 2].text == "chrono"
                    and tokens[index + 3].text == "::"
                )
            ):
                chrono_call = self._translate_mid_chrono_call(tokens, index)
                if chrono_call is not None:
                    pieces.append(chrono_call[0])
                    index = chrono_call[1]
                    continue
            if (
                token.kind == "id"
                and text == "sizeof"
                and index + 1 < count
                and tokens[index + 1].text == "("
            ):
                close = _find_matching(tokens, index + 1, "(", ")")
                if close is not None:
                    pieces.append(self._translate_sizeof(tokens[index + 2 : close]))
                    index = close + 1
                    continue
            if (
                token.kind == "id"
                and text == "get"
                and (index == 0 or tokens[index - 1].text not in {".", "->", "::"})
            ):
                get_call = self._translate_get_call(tokens, index)
                if get_call is not None:
                    pieces.append(get_call[0])
                    index = get_call[1]
                    continue
            call = self._translate_function_call(tokens, index)
            if call is not None:
                pieces.append(call[0])
                index = call[1]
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
                if member == "get":
                    get_call = self._translate_get_call(tokens, index + 2)
                    if get_call is not None:
                        pieces.append(get_call[0])
                        index = get_call[1]
                        continue
                if (
                    member == "string"
                    and index + 4 < count
                    and tokens[index + 3].text == "::"
                    and tokens[index + 4].text == "npos"
                ):
                    pieces.append("-1")
                    index += 5
                    continue
                cursor = index + 3
                template_end = cursor
                if cursor < count and tokens[cursor].text == "<":
                    end = _skip_template_args(tokens, cursor)
                    if end is not None:
                        template_end = end
                if (
                    member
                    in {
                        "vector",
                        "deque",
                        "list",
                        "array",
                        "set",
                        "unordered_set",
                        "unordered_multiset",
                        "multimap",
                    }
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
                if member in {"abs", "max", "min"}:
                    pieces.append(_builtin_attr(member))
                    index += 3
                    continue
                if member == "to_string":
                    pieces.append(_builtin_attr("str"))
                    index += 3
                    continue
                if member in {"string", "string_view"}:
                    helper = "_hywpy_string_view" if member == "string_view" else "_hywpy_string"
                    pieces.append(_rt_attr(helper))
                    index += 3
                    continue
                if member in _MATH_FUNCTIONS and _MATH_FUNCTIONS[member] is not None:
                    pieces.append(_math_attr(_MATH_FUNCTIONS[member]))
                    index += 3
                    continue
                if member in _STD_RUNTIME_FUNCTIONS and _STD_RUNTIME_FUNCTIONS[member] is not None:
                    pieces.append(_rt_attr(_STD_RUNTIME_FUNCTIONS[member]))
                    index += 3
                    continue
                if member in {"cin", "cout", "cerr", "clog"}:
                    pieces.append(_rt_attr(member))
                    index += 3
                    continue
                if (
                    member == "ios"
                    and index + 4 < count
                    and tokens[index + 3].text == "::"
                    and tokens[index + 4].kind == "id"
                ):
                    flag = tokens[index + 4].text
                    if flag in {"beg", "cur", "end"}:
                        pieces.append({"beg": "0", "cur": "1", "end": "2"}[flag])
                        index += 5
                        continue
                    if flag in {"in", "out", "app", "ate", "trunc", "binary"}:
                        pieces.append(_rt_call("_hywpy_ios_flag", repr(flag)))
                        index += 5
                        continue
                if member == "getline" and index + 3 < count and tokens[index + 3].text == "(":
                    close = _find_matching(tokens, index + 3, "(", ")")
                    if close is not None:
                        parts = _split_top_level(tokens[index + 4 : close], ",")
                        if len(parts) >= 2:
                            receiver = self._stream_receiver(parts[0])
                            if receiver == "_hywpy_cin":
                                receiver = _rt_attr("cin")
                            if receiver is not None:
                                target = self._translate_expr(parts[1])
                                method = "getline()"
                                if len(parts) >= 3:
                                    method = f"getline({self._translate_expr(parts[2])})"
                                pieces.append(f"({target} := {receiver}.{method})")
                                index = close + 1
                                continue
                if (
                    member
                    in {
                        "pair",
                        "tuple",
                        "vector",
                        "deque",
                        "list",
                        "set",
                        "multiset",
                        "unordered_multiset",
                        "unordered_set",
                        "map",
                        "unordered_map",
                        "multimap",
                        "queue",
                        "stack",
                        "priority_queue",
                        "bitset",
                    }
                    and template_end < count
                    and tokens[template_end].text == "("
                ):
                    close = _find_matching(tokens, template_end, "(", ")")
                    if close is not None:
                        args = _split_top_level(tokens[template_end + 1 : close], ",")
                        if member == "pair" and len(args) == 2:
                            pieces.append(
                                _rt_call(
                                    "_hywpy_pair",
                                    self._translate_expr(args[0]),
                                    self._translate_expr(args[1]),
                                )
                            )
                        elif member == "tuple":
                            pieces.append(
                                _rt_call(
                                    "_hywpy_tuple",
                                    *(self._translate_expr(arg) for arg in args if arg),
                                )
                            )
                        else:
                            factory = _CONTAINER_FACTORY.get(member)
                            if factory is not None:
                                arg_text = ", ".join(self._translate_expr(arg) for arg in args)
                                if member == "priority_queue":
                                    pieces.append(
                                        self._priority_queue_call(
                                            tokens[index:template_end],
                                            args=[self._translate_expr(arg) for arg in args if arg],
                                        )
                                    )
                                elif member == "bitset":
                                    size = next(
                                        (
                                            item.text
                                            for item in tokens[index:template_end]
                                            if item.kind == "num"
                                        ),
                                        "64",
                                    )
                                    if arg_text:
                                        pieces.append(f"{_rt_attr(factory)}({size}, {arg_text})")
                                    else:
                                        pieces.append(f"{_rt_attr(factory)}({size})")
                                else:
                                    pieces.append(f"{_rt_attr(factory)}({arg_text})")
                        index = close + 1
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
                name = self._resolve_name(tokens[index + 1].text)
                sign = "+" if text == "++" else "-"
                pieces.append(f"({name} := {name} {sign} 1)")
                index += 2
                continue
            if token.kind == "id" and index + 1 < count and tokens[index + 1].text in {"++", "--"}:
                operator = tokens[index + 1].text
                sign = "+" if operator == "++" else "-"
                inverse = "-" if operator == "++" else "+"
                name = self._resolve_name(text)
                pieces.append(f"({name} := {name} {sign} 1) {inverse} 1")
                index += 2
                continue
            if (
                token.kind == "id"
                and text == "this"
                and index + 2 < count
                and tokens[index + 1].text in {"->", "."}
                and tokens[index + 2].kind == "id"
            ):
                pieces.append(f"self.{tokens[index + 2].text}")
                index += 3
                continue
            if token.kind == "id":
                if index > 0 and tokens[index - 1].text in {".", "->", "::"}:
                    pieces.append({"->": ".", "::": "."}.get(text, text))
                    index += 1
                    continue
                resolved = self._resolve_name(text)
                iterator_container = self._iterator_targets.get(text)
                if iterator_container is None:
                    iterator_container = self._iterator_targets.get(resolved)
                if (
                    iterator_container is not None
                    and index + 1 < count
                    and tokens[index + 1].text == "->"
                ):
                    pieces.append(f"{iterator_container}[{resolved}]")
                    index += 1
                    continue
                pointer_expr = self._pointer_targets.get(text)
                if pointer_expr is None:
                    pointer_expr = self._pointer_targets.get(resolved)
                if pointer_expr is not None:
                    pieces.append(pointer_expr)
                    index += 1
                    continue
                if resolved != text:
                    pieces.append(resolved)
                    index += 1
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
def _is_lvalue(tokens: list[CppToken]) -> bool:
    if len(tokens) == 2 and tokens[0].text == "*" and tokens[1].kind == "id":
        return True
    if not tokens or tokens[0].kind != "id":
        return False
    index = 1
    while index < len(tokens):
        text = tokens[index].text
        if text == "[":
            close = _find_matching(tokens, index, "[", "]")
            if close is None:
                return False
            index = close + 1
        elif text == "." and index + 1 < len(tokens) and tokens[index + 1].kind == "id":
            index += 2
        else:
            return False
    return True


def _qualified_call(tokens: list[CppToken], name: str) -> list[CppToken] | None:
    start = 0
    if len(tokens) >= 2 and tokens[0].text == "std" and tokens[1].text == "::":
        start = 2
    if start + 2 > len(tokens):
        return None
    if tokens[start].text != name or tokens[start + 1].text != "(":
        return None
    close = _find_matching(tokens, start + 1, "(", ")")
    if close != len(tokens) - 1:
        return None
    return tokens[start + 2 : close]


def _begin_end_receiver(begin: list[CppToken], end: list[CppToken]) -> str | None:
    def receiver(part: list[CppToken], method: str) -> str | None:
        if (
            len(part) >= 5
            and part[-4].text == "."
            and part[-3].text == method
            and part[-2].text == "("
            and part[-1].text == ")"
        ):
            prefix = part[:-4]
            if prefix and all(t.kind == "id" or t.text in {"[", "]", "."} for t in prefix):
                return "".join(t.text for t in prefix)
        return None

    left = receiver(begin, "begin")
    right = receiver(end, "end")
    if left is not None and left == right:
        return left
    return None


def _sort_comparator(tokens: list[CppToken]) -> bool | None:
    if not tokens:
        return None
    index = 0
    if len(tokens) >= 2 and tokens[0].text == "std" and tokens[1].text == "::":
        index = 2
    if index >= len(tokens) or tokens[index].kind != "id":
        return None
    name = tokens[index].text
    if name not in {"greater", "greater_equal", "less", "less_equal"}:
        return None
    index += 1
    if index < len(tokens) and tokens[index].text == "<":
        end = _skip_template_args(tokens, index)
        if end is None:
            return None
        index = end
    if index + 2 != len(tokens) or tokens[index].text != "(" or tokens[index + 1].text != ")":
        return None
    return name in {"greater", "greater_equal"}


def _cast_function(type_tokens: list[CppToken]) -> str:
    names = {token.text for token in type_tokens if token.kind == "id"}
    if "string" in names:
        return _rt_attr("_hywpy_string")
    if names & {"float", "double"}:
        return _builtin_attr("float")
    if "bool" in names:
        return _builtin_attr("bool")
    if "char" in names:
        return _rt_attr("_hywpy_char")
    return _builtin_attr("int")


def _cast_operand_end(tokens: list[CppToken], start: int) -> int | None:
    if start >= len(tokens):
        return None
    index = start
    token = tokens[index]
    if token.kind in {"num", "str"}:
        index += 1
    elif token.text == "(":
        close = _find_matching(tokens, index, "(", ")")
        if close is None:
            return None
        index = close + 1
    elif token.kind == "id":
        index += 1
    else:
        return None
    while index < len(tokens):
        if tokens[index].text == "[":
            close = _find_matching(tokens, index, "[", "]")
            if close is None:
                return index
            index = close + 1
        elif tokens[index].text == "." and index + 1 < len(tokens):
            index += 2
            if index < len(tokens) and tokens[index].text == "(":
                close = _find_matching(tokens, index, "(", ")")
                if close is not None:
                    index = close + 1
        else:
            break
    return index


def _plain_assignment_target(text: str) -> str | None:
    """Return the target name of a plain assignment line, if any."""
    match = re.match(
        r"^([A-Za-z_]\w*)\s*(?:\+|-|\*|/|%|<<|>>|&|\||\^)?=(?!=)",
        text,
    )
    if match is None:
        return None
    return match.group(1)


def _strip_method_modifiers(tokens: list[CppToken]) -> list[CppToken]:
    index = 0
    while index < len(tokens) and tokens[index].text in _METHOD_MODIFIERS:
        index += 1
    return tokens[index:]


_OPERATOR_METHOD_MAP = {
    "+": "__add__",
    "-": "__sub__",
    "*": "__mul__",
    "/": "__truediv__",
    "%": "__mod__",
    "==": "__eq__",
    "!=": "__ne__",
    "<": "__lt__",
    "<=": "__le__",
    ">": "__gt__",
    ">=": "__ge__",
    "[]": "__getitem__",
    "()": "__call__",
    "<<": "__lshift__",
    ">>": "__rshift__",
    "&": "__and__",
    "|": "__or__",
    "^": "__xor__",
    "~": "__invert__",
    "+=": "__iadd__",
    "-=": "__isub__",
    "*=": "__imul__",
    "/=": "__itruediv__",
    "%=": "__imod__",
    "bool": "__bool__",
    "int": "__int__",
    "double": "__float__",
}


def _operator_method_name(tokens: list[CppToken]) -> str | None:
    symbol = "".join(token.text for token in tokens)
    return _OPERATOR_METHOD_MAP.get(symbol)


def _class_header_is_method(header: list[CppToken], class_name: str) -> bool:
    if not header:
        return False
    if header[0].text in {"def", "~"}:
        return True
    stripped = _strip_method_modifiers(header)
    if not stripped:
        return False
    if any(token.kind == "id" and token.text == "operator" for token in stripped):
        return _class_method_name(stripped, class_name) is not None
    for index, token in enumerate(stripped):
        if token.text == "(":
            close = _find_matching(stripped, index, "(", ")")
            if close is None:
                return False
            before = stripped[:index]
            if not before or before[-1].kind != "id":
                return False
            if any(item.text == "=" for item in before):
                return False
            if len(before) == 1 and before[-1].text != class_name:
                return False
            return True
    return False


def _class_method_name(header: list[CppToken], class_name: str) -> str | None:
    stripped = _strip_method_modifiers(header)
    if not stripped:
        return None
    if stripped[0].text == "def":
        if len(stripped) >= 2 and stripped[1].kind == "id":
            return stripped[1].text
        return None
    if stripped[0].text == "~":
        return "__del__"
    for index, token in enumerate(stripped):
        if token.kind == "id" and token.text == "operator":
            symbol_tokens = stripped[index + 1 :]
            if (
                len(symbol_tokens) >= 2
                and symbol_tokens[0].text == "("
                and symbol_tokens[1].text == ")"
            ):
                return _OPERATOR_METHOD_MAP.get("()")
            if (
                len(symbol_tokens) >= 2
                and symbol_tokens[0].text == "["
                and symbol_tokens[1].text == "]"
            ):
                return _OPERATOR_METHOD_MAP.get("[]")
            until_params = []
            for item in symbol_tokens:
                if item.text == "(":
                    break
                until_params.append(item)
            return _operator_method_name(until_params)
        if token.text == "(":
            before = stripped[:index]
            if not before or before[-1].kind != "id":
                return None
            name = before[-1].text
            if len(before) == 1 and name == class_name:
                return "__init__"
            return name
    return None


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


class _RawFunctionAssignmentVisitor(ast.NodeVisitor):
    """Collect names assigned in a function body without entering nested scopes."""

    def __init__(self) -> None:
        self.assigned: set[str] = set()
        self.declared_global: set[str] = set()
        self.loop_targets: set[str] = set()

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Store) and node.id not in self.loop_targets:
            self.assigned.add(node.id)

    def visit_Global(self, node: ast.Global) -> None:
        self.declared_global.update(node.names)

    def _visit_for(self, node: ast.For | ast.AsyncFor) -> None:
        # Loop targets are local to the generated function unless explicitly
        # initialized/assigned as globals elsewhere; don't globalize them here.
        targets = {child.id for child in ast.walk(node.target) if isinstance(child, ast.Name)}
        added = targets - self.loop_targets
        self.loop_targets.update(targets)
        try:
            self.visit(node.iter)
            for statement in node.body:
                self.visit(statement)
            for statement in node.orelse:
                self.visit(statement)
        finally:
            self.loop_targets.difference_update(added)

    def visit_For(self, node: ast.For) -> None:
        self._visit_for(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._visit_for(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        return

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        return

    def visit_Lambda(self, node: ast.Lambda) -> None:
        return

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        return

    def visit_ListComp(self, node: ast.ListComp) -> None:
        return

    def visit_SetComp(self, node: ast.SetComp) -> None:
        return

    def visit_DictComp(self, node: ast.DictComp) -> None:
        return

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        return


def _split_def_header(line: str) -> tuple[str, str | None]:
    """Split ``def f(): suite`` into its header and optional inline suite."""
    depth = 0
    quote: str | None = None
    escaped = False
    for index, char in enumerate(line):
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in {"'", '"'}:
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        elif char == ":" and depth == 0:
            header = line[: index + 1]
            suite = line[index + 1 :].strip()
            return header, suite or None
    return line, None


def _is_mutable_reference(tokens: list[CppToken]) -> bool:
    if not tokens:
        return False
    type_tokens = tokens[:-1] if tokens[-1].kind == "id" else tokens
    texts = [token.text for token in type_tokens]
    if "&" not in texts and "&&" not in texts:
        return False
    return "const" not in texts


def _declared_names(tokens: list[CppToken]) -> tuple[str, ...]:
    if not tokens:
        return ()
    assignment = _find_top_level_assignment(tokens)
    if assignment is not None:
        lhs, operator, _rhs = assignment
        if operator == "=":
            structured = _parse_structured_binding_lhs(lhs)
            if structured is not None:
                return structured[0]
            declaration = _parse_decl_lhs(lhs)
            if declaration is not None:
                return (declaration[0],)
    structured = _parse_structured_binding_lhs(tokens)
    if structured is not None:
        return structured[0]
    constructor = _parse_ctor_decl(tokens)
    if constructor is not None:
        return (constructor[0],)
    declaration = _parse_decl_lhs(tokens)
    if declaration is not None:
        return (declaration[0],)
    return ()


def _parse_ctor_decl(
    tokens: list[CppToken],
) -> tuple[str, list[CppToken], list[CppToken]] | None:
    if len(tokens) < 4:
        return None
    open_index: int | None = None
    depth = 0
    for index, token in enumerate(tokens):
        if token.text == "<":
            depth += 1
        elif token.text == ">":
            depth = max(0, depth - 1)
        elif token.text == ">>":
            depth = max(0, depth - 2)
        elif token.text == "(" and depth == 0:
            open_index = index
            break
        elif token.text in {";", "=", "{", "}"} and depth == 0:
            return None
    if open_index is None or open_index < 2:
        return None
    close = _find_matching(tokens, open_index, "(", ")")
    if close != len(tokens) - 1:
        return None
    before = tokens[:open_index]
    name_token = before[-1]
    if name_token.kind != "id" or not _is_type_spec(before[:-1]):
        return None
    return name_token.text, before[:-1], tokens[open_index + 1 : close]


def _container_kind(tokens: list[CppToken]) -> str:
    known = {
        "vector",
        "deque",
        "list",
        "array",
        "set",
        "unordered_set",
        "multiset",
        "unordered_multiset",
        "map",
        "unordered_map",
        "multimap",
        "priority_queue",
        "queue",
        "stack",
        "bitset",
        "pair",
        "tuple",
        "optional",
        "ifstream",
        "ofstream",
        "fstream",
        "istringstream",
        "ostringstream",
        "stringstream",
    }
    for index, token in enumerate(tokens[:-1]):
        if (
            token.text == "::"
            and tokens[index + 1].kind == "id"
            and tokens[index + 1].text
            in {
                "iterator",
                "const_iterator",
                "reverse_iterator",
                "const_reverse_iterator",
                "value_type",
                "size_type",
            }
        ):
            return ""
    for token in tokens:
        if token.kind == "id" and token.text in known:
            return token.text
    return ""


def _is_stream_type(tokens: list[CppToken]) -> bool:
    return _container_kind(tokens) in {
        "ifstream",
        "ofstream",
        "fstream",
        "istringstream",
        "ostringstream",
        "stringstream",
    }


def _priority_queue_comparator_tokens(tokens: list[CppToken]) -> list[CppToken] | None:
    for index, token in enumerate(tokens[:-1]):
        if token.kind != "id" or token.text != "priority_queue" or tokens[index + 1].text != "<":
            continue
        depth = 0
        cursor = index + 1
        inner_start = cursor + 1
        while cursor < len(tokens):
            text = tokens[cursor].text
            if text == "<":
                depth += 1
            elif text == ">":
                depth -= 1
            elif text == ">>":
                depth -= 2
            if depth <= 0:
                break
            cursor += 1
        inner = tokens[inner_start:cursor]
        parts = _split_top_level(inner, ",", angle_aware=True)
        if len(parts) >= 3 and parts[2]:
            return parts[2]
        return None
    return None


def _priority_queue_builtin_comparator(tokens: list[CppToken]) -> str | None:
    comparator = _priority_queue_comparator_tokens(tokens)
    if not comparator:
        return None
    cursor = 0
    if len(comparator) >= 2 and comparator[0].text == "std" and comparator[1].text == "::":
        cursor = 2
    if cursor < len(comparator) and comparator[cursor].kind == "id":
        name = comparator[cursor].text
        if name in {"greater", "greater_equal", "less", "less_equal"}:
            return name
    return None


def _priority_queue_min_heap(tokens: list[CppToken]) -> bool:
    if _priority_queue_builtin_comparator(tokens) in {"greater", "greater_equal"}:
        return True
    if _priority_queue_builtin_comparator(tokens) is not None:
        return False
    return any(
        token.kind == "id" and token.text in {"greater", "greater_equal"} for token in tokens
    )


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


def _split_macro_arguments(tokens: list[CppToken]) -> list[list[CppToken]]:
    if not tokens:
        return []
    parts: list[list[CppToken]] = []
    current: list[CppToken] = []
    depth = 0
    for token in tokens:
        text = token.text
        if text in {"(", "[", "{"}:
            depth += 1
        elif text in {")", "]", "}"}:
            depth = max(0, depth - 1)
        if depth == 0 and text == ",":
            parts.append(current)
            current = []
        else:
            current.append(token)
    parts.append(current)
    return parts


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
            if text in {"long", "short", "unsigned", "signed"}:
                saw_type = True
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
        while (
            index + 1 < count
            and tokens[index].text == "::"
            and tokens[index + 1].kind == "id"
            and tokens[index + 1].text
            in {
                "iterator",
                "const_iterator",
                "reverse_iterator",
                "const_reverse_iterator",
                "value_type",
                "size_type",
            }
        ):
            index += 2
            saw_type = True
    return saw_type


def _catch_type_kind(tokens: list[CppToken]) -> str:
    texts = {token.text for token in tokens if token.kind == "id"}
    if texts & {
        "exception",
        "runtime_error",
        "logic_error",
        "out_of_range",
        "invalid_argument",
        "overflow_error",
        "underflow_error",
        "domain_error",
        "length_error",
        "range_error",
    }:
        return "error"
    if "string" in texts or "string_view" in texts:
        return "string"
    if "char" in texts and any(token.text == "*" for token in tokens):
        return "string"
    if "char" in texts:
        return "char"
    if texts & {"float", "double"}:
        return "float"
    if texts & {"int", "long", "short", "unsigned", "signed", "size_t"}:
        return "int"
    return "any"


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


def _parse_array_decl_lhs(
    tokens: list[CppToken],
) -> tuple[str, list[CppToken], list[list[CppToken]]] | None:
    if len(tokens) < 4:
        return None
    name_index: int | None = None
    for index in range(1, len(tokens) - 1):
        if tokens[index].kind == "id" and tokens[index + 1].text == "[":
            name_index = index
            break
    if name_index is None:
        return None
    type_tokens = tokens[:name_index]
    if not _is_type_spec(type_tokens):
        return None
    dimensions: list[list[CppToken]] = []
    cursor = name_index + 1
    while cursor < len(tokens):
        if tokens[cursor].text != "[":
            return None
        close = _find_matching(tokens, cursor, "[", "]")
        if close is None:
            return None
        dimensions.append(list(tokens[cursor + 1 : close]))
        cursor = close + 1
    if not dimensions:
        return None
    return tokens[name_index].text, type_tokens, dimensions


def _parse_structured_binding_lhs(
    tokens: list[CppToken],
) -> tuple[tuple[str, ...], list[CppToken]] | None:
    if len(tokens) < 5 or tokens[-1].text != "]":
        return None
    open_index: int | None = None
    for index, token in enumerate(tokens):
        if token.text == "[":
            open_index = index
            break
    if open_index is None or open_index == 0:
        return None
    if _find_matching(tokens, open_index, "[", "]") != len(tokens) - 1:
        return None
    type_tokens = tokens[:open_index]
    if not _is_type_spec(type_tokens):
        return None
    inner = tokens[open_index + 1 : -1]
    names: list[str] = []
    for part in _split_top_level(inner, ","):
        if len(part) != 1 or part[0].kind != "id":
            return None
        names.append(part[0].text)
    if len(names) < 2:
        return None
    return tuple(names), type_tokens


def _is_pointer_like_type(tokens: list[CppToken]) -> bool:
    return any(token.text in {"*", "&", "&&"} for token in tokens)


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
    if "string" in names or "string_view" in names:
        return "string"
    if names & _PYTHON_INT_TYPES:
        return "int"
    if "char" in names:
        return "char"
    if "auto" in names:
        return "auto"
    return "other"


def _default_plain(type_tokens: list[CppToken]) -> str | None:
    kind = _container_kind(type_tokens)
    if kind == "vector":
        return "[]"
    if kind == "set":
        return "set()"
    if kind in {"map", "multimap"}:
        return "{}"
    if kind == "unordered_multiset":
        return "set()"
    return None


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
    if names & {"map", "unordered_map", "multimap", "set", "unordered_set", "unordered_multiset"}:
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
) -> tuple[list[CppToken], bool] | None:
    if len(condition) < 3 or condition[0].text != name:
        return None
    operator = condition[1].text
    rhs = condition[2:]
    if operator not in {"<", "<=", ">", ">=", "!="}:
        return None
    if operator in {"<", "!=", ">"}:
        return rhs, False
    return rhs, True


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


def _print_call(args: list[str], *, newline: bool, print_name: str = "print") -> str:
    if not args:
        return f"{print_name}()"
    if newline:
        if len(args) == 1:
            return f"{print_name}({args[0]})"
        return f'{print_name}({", ".join(args)}, sep="")'
    if len(args) == 1:
        return f'{print_name}({args[0]}, end="")'
    return f'{print_name}({", ".join(args)}, sep="", end="")'


def _unquote(text: str) -> str:
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        return text[1:-1]
    return text


def _as_load(node: ast.AST) -> ast.AST:
    cloned = copy.deepcopy(node)
    for child in ast.walk(cloned):
        if hasattr(child, "ctx"):
            child.ctx = ast.Load()  # type: ignore[attr-defined]
    return cloned


def _rt_ast_call(name: str, args: list[ast.expr]) -> ast.Call:
    func = ast.Attribute(
        value=ast.Call(
            func=ast.Name(id="__import__", ctx=ast.Load()),
            args=[
                ast.Constant(value="hywpy.runtime"),
                ast.Constant(value=0),
                ast.Constant(value=None),
                ast.Constant(value=(name,)),
            ],
            keywords=[],
        ),
        attr=name,
        ctx=ast.Load(),
    )
    return ast.Call(func=func, args=args, keywords=[])


def _builtin_ast_attr(name: str) -> ast.expr:
    return ast.Attribute(
        value=ast.Call(
            func=ast.Name(id="__import__", ctx=ast.Load()),
            args=[ast.Constant(value="builtins")],
            keywords=[],
        ),
        attr=name,
        ctx=ast.Load(),
    )


class _LineSemanticTransformer(ast.NodeTransformer):
    def __init__(self) -> None:
        self.changed = False

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        left = self.visit(node.left)
        right = self.visit(node.right)
        if isinstance(node.op, ast.Div):
            self.changed = True
            return _rt_ast_call("_hywpy_div", [left, right])
        if isinstance(node.op, ast.Mod):
            self.changed = True
            return _rt_ast_call("_hywpy_mod", [left, right])
        node.left = left
        node.right = right
        return node

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.AST:
        if isinstance(node.op, (ast.Div, ast.Mod)):
            self.changed = True
            value = self.visit(node.value)
            helper = "_hywpy_div" if isinstance(node.op, ast.Div) else "_hywpy_mod"
            call = _rt_ast_call(helper, [_as_load(node.target), value])
            return ast.Assign(targets=[node.target], value=call)
        node.value = self.visit(node.value)
        return node

    def visit_Call(self, node: ast.Call) -> ast.AST:
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "empty" and not node.args:
            self.changed = True
            return _rt_ast_call("_hywpy_empty", [self.visit(func.value)])
        if isinstance(func, ast.Attribute) and func.attr == "substr":
            self.changed = True
            args = [self.visit(func.value), *(self.visit(arg) for arg in node.args)]
            return _rt_ast_call("_hywpy_substr", args)
        if isinstance(func, ast.Attribute) and func.attr in {"size", "length"} and not node.args:
            self.changed = True
            return ast.Call(
                func=_builtin_ast_attr("len"),
                args=[self.visit(func.value)],
                keywords=[],
            )
        if isinstance(func, ast.Name) and func.id == "printf":
            self.changed = True
            args = [self.visit(arg) for arg in node.args]
            return _rt_ast_call("_hywpy_printf", args)
        return self.generic_visit(node)


def _rewrite_line_semantics(text: str) -> str:
    parser = _LineSemanticTransformer()
    try:
        tree = ast.parse(text)
        updated = parser.visit(tree)
        if parser.changed:
            ast.fix_missing_locations(updated)
            return ast.unparse(updated)
        return text
    except SyntaxError:
        pass
    if text.rstrip().endswith(":"):
        try:
            tree = ast.parse(text + "\n    pass")
            updated = parser.visit(tree)
            if parser.changed:
                ast.fix_missing_locations(updated)
                first = ast.unparse(updated).splitlines()[0]
                return first
        except SyntaxError:
            pass
    return text


__all__ = [
    "CppToken",
    "tokenize_cpp",
    "transpile_cpp_host",
]
