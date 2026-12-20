"""Cross-language type marshalling rules and validation for the pybind11 bridge."""

from __future__ import annotations

import re
from dataclasses import dataclass

from hywpy.errors import HywpyError, SourceSpan

INT_TYPES = frozenset(
    {
        "short",
        "unsigned short",
        "int",
        "unsigned int",
        "long",
        "unsigned long",
        "long long",
        "unsigned long long",
        "char",
        "signed char",
        "unsigned char",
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
FLOAT_TYPES = frozenset({"float", "double"})
CHAR_TYPES = frozenset({"char", "signed char", "unsigned char"})

SUPPORTED_VALUE_HINT = (
    "当前支持标量、std::string、std::vector、std::map、std::optional、std::tuple；"
    "其他类型需手动编写 pybind11 绑定"
)
POINTER_HINT = (
    "仅支持 const char* 形式的字符串指针；其他指针类型无法自动编组，需手动编写 pybind11 绑定"
)
CUSTOM_TYPE_HINT = "自定义 class/struct 暂不支持自动绑定，可手动编写 pybind11 绑定"


@dataclass(frozen=True)
class MarshallingRule:
    cpp_type: str
    python_type: str
    mechanism: str


MARSHALLING_TABLE: tuple[MarshallingRule, ...] = (
    MarshallingRule("int / long / short 及 unsigned 变体", "int", "pybind11 内建"),
    MarshallingRule("float / double", "float", "pybind11 内建"),
    MarshallingRule("bool", "bool", "pybind11 内建"),
    MarshallingRule("std::string", "str", "pybind11 内建"),
    MarshallingRule("std::vector<T>", "list", "pybind11/stl.h"),
    MarshallingRule("std::map<K, V>", "dict", "pybind11/stl.h"),
    MarshallingRule("std::tuple<...>", "tuple", "pybind11/stl.h"),
    MarshallingRule("std::optional<T>", "T | None", "pybind11/stl.h"),
)

_TEMPLATE_RE = re.compile(r"^(std::[A-Za-z_]\w*)<(.*)>$")
_SUPPORTED_TEMPLATES = ("std::vector", "std::map", "std::optional", "std::tuple")
_MAP_KEY_TYPES = INT_TYPES | {"bool", "std::string"}


def normalize_cpp_type(text: str) -> str:
    """Normalize whitespace in a C++ type spelling."""
    normalized = re.sub(r"\s+", " ", text).strip()
    normalized = re.sub(r"\s*::\s*", "::", normalized)
    normalized = re.sub(r"\s*([<>,&*])\s*", r"\1", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def split_template_args(inner: str) -> list[str] | None:
    """Split template arguments at top-level commas; ``None`` if unbalanced."""
    if not inner.strip():
        return []
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(inner):
        if char == "<":
            depth += 1
        elif char == ">":
            depth -= 1
            if depth < 0:
                return None
        elif char == "," and depth == 0:
            parts.append(inner[start:index])
            start = index + 1
    if depth != 0:
        return None
    parts.append(inner[start:])
    return parts


def _check_value_type(type_text: str) -> tuple[bool, str | None, str | None]:
    """Return ``(supported, reason, hint)`` for a normalized value type."""
    if not type_text:
        return False, "类型为空", None
    if "*" in type_text or "&" in type_text or "const" in type_text.split():
        return False, "类型修饰符无法自动编组", None
    if type_text == "void":
        return False, "void 只能作为返回类型", None
    if (
        type_text in INT_TYPES
        or type_text in CHAR_TYPES
        or type_text in FLOAT_TYPES
        or type_text == "std::string"
    ):
        return True, None, None
    if type_text == "bool":
        return True, None, None

    template = _TEMPLATE_RE.match(type_text)
    if template is None:
        if type_text.startswith("std::"):
            return False, "不支持的标准库类型", SUPPORTED_VALUE_HINT
        return False, "自定义类型暂不支持自动绑定", CUSTOM_TYPE_HINT

    name, inner = template.groups()
    args = split_template_args(inner)
    if args is None:
        return False, "模板参数括号不匹配", None

    if name == "std::vector":
        if len(args) != 1:
            return False, "std::vector 需要恰好 1 个类型参数", None
        return _check_value_type(args[0])

    if name == "std::map":
        if len(args) != 2:
            return False, "std::map 需要恰好 2 个类型参数", None
        key, value = args
        if key not in _MAP_KEY_TYPES:
            return False, "std::map 的键类型仅支持整数、bool 或 std::string", SUPPORTED_VALUE_HINT
        return _check_value_type(value)

    if name == "std::optional":
        if len(args) != 1:
            return False, "std::optional 需要恰好 1 个类型参数", None
        if args[0] == "void":
            return False, "std::optional<void> 无效", None
        return _check_value_type(args[0])

    if name == "std::tuple":
        if not args:
            return False, "std::tuple 至少需要 1 个类型参数", None
        for arg in args:
            supported, reason, hint = _check_value_type(arg)
            if not supported:
                return False, reason, hint
        return True, None, None

    return False, f"不支持的模板类型 {name}<...>", SUPPORTED_VALUE_HINT


def _unsupported(
    raw: str,
    context: str,
    span: SourceSpan | None,
    reason: str | None,
    hint: str | None,
) -> HywpyError:
    message = f"不支持的跨语言类型 '{normalize_cpp_type(raw)}'（{context}）"
    if reason:
        message = f"{message}: {reason}"
    return HywpyError("E4001", message, hint=hint, span=span)


def validate_param_type(
    raw: str,
    *,
    context: str,
    span: SourceSpan | None = None,
) -> str:
    """Validate a C++ function parameter type, returning its underlying value type.

    Value types and ``const T&`` are accepted; pointers, rvalue references and
    non-const lvalue references are rejected with ``E4001``.
    """
    type_text = normalize_cpp_type(raw)
    reason: str | None = None
    hint: str | None = None

    if type_text == "const char*":
        return "std::string"
    if "*" in type_text:
        reason, hint = "指针类型无法自动编组", POINTER_HINT
    elif type_text.endswith("&&"):
        reason, hint = "右值引用参数无法自动编组", "请改为按值传递或 const 引用"
    elif type_text.endswith("&"):
        base = type_text[:-1].strip()
        if not base.startswith("const "):
            reason, hint = "非常量引用参数无法自动编组", "请改为按值传递或 const 引用"
        else:
            type_text = base[len("const ") :].strip()
    elif type_text.startswith("const "):
        type_text = type_text[len("const ") :].strip()

    if reason is None:
        supported, reason, hint = _check_value_type(type_text)
        if supported:
            return type_text

    assert reason is not None
    raise _unsupported(raw, context, span, reason, hint)


def validate_return_type(
    raw: str,
    *,
    context: str,
    span: SourceSpan | None = None,
) -> str:
    """Validate a C++ function return type; ``void`` and value types are allowed."""
    type_text = normalize_cpp_type(raw)
    if type_text == "void":
        return "void"

    reason: str | None = None
    hint: str | None = None

    if type_text == "const char*":
        return "std::string"
    if "*" in type_text:
        reason, hint = "指针返回类型无法自动编组", POINTER_HINT
    elif "&" in type_text:
        reason, hint = "引用返回类型无法安全编组", "请改为按值返回"
    else:
        if type_text.startswith("const "):
            type_text = type_text[len("const ") :].strip()
        supported, reason, hint = _check_value_type(type_text)
        if supported:
            return type_text

    assert reason is not None
    raise _unsupported(raw, context, span, reason, hint)


def python_type_of(cpp_type: str) -> str:
    """Describe the Python-side type for a supported C++ value type."""
    type_text = normalize_cpp_type(cpp_type)
    if type_text == "const char*":
        return "str"
    if type_text.startswith("const "):
        type_text = type_text[len("const ") :].strip()
    if type_text.endswith("&"):
        type_text = type_text[:-1].strip()

    if type_text in CHAR_TYPES:
        return "str"
    if type_text in INT_TYPES:
        return "int"
    if type_text in FLOAT_TYPES:
        return "float"
    if type_text == "bool":
        return "bool"
    if type_text == "std::string":
        return "str"
    if type_text == "void":
        return "None"

    template = _TEMPLATE_RE.match(type_text)
    if template is not None:
        name, inner = template.groups()
        args = split_template_args(inner) or []
        if name == "std::vector" and len(args) == 1:
            return f"list[{python_type_of(args[0])}]"
        if name == "std::map" and len(args) == 2:
            return f"dict[{python_type_of(args[0])}, {python_type_of(args[1])}]"
        if name == "std::optional" and len(args) == 1:
            return f"{python_type_of(args[0])} | None"
        if name == "std::tuple":
            return f"tuple[{', '.join(python_type_of(arg) for arg in args)}]"

    raise ValueError(f"不支持的跨语言类型: {cpp_type}")
