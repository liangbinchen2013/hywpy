"""Tests for cross-language type validation and marshalling rules."""

from __future__ import annotations

import pytest

from hywpy.bridge import marshalling
from hywpy.errors import HywpyError, SourceSpan

SPAN = SourceSpan("demo.hywpy", 4, 5, 3, "int* p")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("int", "int"),
        ("  int   * ", "int*"),
        ("const  std :: vector < int > &", "const std::vector<int>&"),
        ("std::map<std::string, int>", "std::map<std::string,int>"),
        ("unsigned   long   long", "unsigned long long"),
        ("long double", "long double"),
        ("std::vector<std::vector<int>>", "std::vector<std::vector<int>>"),
    ],
)
def test_normalize_cpp_type(raw: str, expected: str) -> None:
    assert marshalling.normalize_cpp_type(raw) == expected


@pytest.mark.parametrize(
    ("inner", "expected"),
    [
        ("", []),
        ("int", ["int"]),
        ("int, double", ["int", " double"]),
        (
            "std::vector<int>, std::map<std::string, int>",
            ["std::vector<int>", " std::map<std::string, int>"],
        ),
    ],
)
def test_split_template_args(inner: str, expected: list[str]) -> None:
    assert marshalling.split_template_args(inner) == expected


@pytest.mark.parametrize("inner", ["int>", "<int", "std::vector<int"])
def test_split_template_args_rejects_unbalanced(inner: str) -> None:
    assert marshalling.split_template_args(inner) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("int", "int"),
        ("unsigned long long", "unsigned long long"),
        ("bool", "bool"),
        ("float", "float"),
        ("double", "double"),
        ("std::string", "std::string"),
        ("const std::string&", "std::string"),
        ("const std::vector<int>&", "std::vector<int>"),
        ("std::vector<std::vector<double>>", "std::vector<std::vector<double>>"),
        ("std::map<std::string, int>", "std::map<std::string,int>"),
        ("std::optional<int>", "std::optional<int>"),
        ("std::tuple<int, std::string, bool>", "std::tuple<int, std::string, bool>"),
    ],
)
def test_validate_param_type_accepts_supported(raw: str, expected: str) -> None:
    assert marshalling.validate_param_type(
        raw, context="函数 'f' 的参数"
    ) == marshalling.normalize_cpp_type(expected)


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        ("int*", "指针"),
        ("const std::string*", "指针"),
        ("int&", "非常量引用"),
        ("std::string&&", "右值引用"),
        ("const int&", None),
        ("Widget", "自定义"),
        ("std::set<int>", "不支持的模板"),
        ("std::vector<Widget>", "自定义"),
        ("std::map<std::vector<int>, int>", "键类型"),
        ("std::vector<int, int>", "恰好 1 个"),
        ("std::vector<int> const&", "非常量引用"),
        ("void", "void"),
        ("const", "类型"),
    ],
)
def test_validate_param_type_rejects(raw: str, fragment: str | None) -> None:
    if fragment is None:
        assert marshalling.validate_param_type(raw, context="参数") == "int"
        return
    with pytest.raises(HywpyError) as excinfo:
        marshalling.validate_param_type(raw, context="函数 'f' 的参数")
    error = excinfo.value
    assert error.code == "E4001"
    assert "不支持的跨语言类型" in error.message
    assert "函数 'f' 的参数" in error.message
    assert fragment in error.message or fragment in (error.hint or "")


def test_validate_param_type_attaches_span_and_hint() -> None:
    with pytest.raises(HywpyError) as excinfo:
        marshalling.validate_param_type("int*", context="函数 'f' 的参数", span=SPAN)
    error = excinfo.value
    assert error.span is SPAN
    assert error.hint is not None and "手动" in error.hint


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("void", "void"),
        ("int", "int"),
        ("const double", "double"),
        ("std::string", "std::string"),
        ("std::vector<int>", "std::vector<int>"),
        ("std::optional<std::string>", "std::optional<std::string>"),
    ],
)
def test_validate_return_type_accepts_supported(raw: str, expected: str) -> None:
    result = marshalling.validate_return_type(raw, context="函数 'f' 的返回类型")
    assert result == marshalling.normalize_cpp_type(expected)


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        ("int*", "指针"),
        ("const std::string*", "指针"),
        ("int&", "引用"),
        ("std::vector<int>&", "引用"),
        ("Widget", "自定义"),
        ("std::set<int>", "不支持的模板"),
    ],
)
def test_validate_return_type_rejects(raw: str, fragment: str) -> None:
    with pytest.raises(HywpyError) as excinfo:
        marshalling.validate_return_type(raw, context="函数 'f' 的返回类型")
    error = excinfo.value
    assert error.code == "E4001"
    assert fragment in error.message


@pytest.mark.parametrize(
    ("cpp_type", "expected"),
    [
        ("int", "int"),
        ("unsigned long", "int"),
        ("double", "float"),
        ("bool", "bool"),
        ("std::string", "str"),
        ("const std::string&", "str"),
        ("std::vector<int>", "list[int]"),
        ("std::vector<std::vector<double>>", "list[list[float]]"),
        ("std::map<std::string, int>", "dict[str, int]"),
        ("std::optional<int>", "int | None"),
        ("std::tuple<int, std::string, bool>", "tuple[int, str, bool]"),
    ],
)
def test_python_type_of(cpp_type: str, expected: str) -> None:
    assert marshalling.python_type_of(cpp_type) == expected


def test_python_type_of_rejects_unsupported() -> None:
    with pytest.raises(ValueError):
        marshalling.python_type_of("Widget")


def test_marshalling_table_covers_documented_types() -> None:
    cpp_types = " ".join(rule.cpp_type for rule in marshalling.MARSHALLING_TABLE)
    for keyword in ("int", "float", "double", "bool", "std::string", "std::vector", "std::map"):
        assert keyword in cpp_types


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("const char*", "std::string"),
        ("char", "char"),
        ("unsigned char", "unsigned char"),
        ("size_t", "size_t"),
        ("ssize_t", "ssize_t"),
        ("ptrdiff_t", "ptrdiff_t"),
        ("int64_t", "int64_t"),
        ("uint32_t", "uint32_t"),
    ],
)
def test_validate_param_type_accepts_char_and_size_types(raw: str, expected: str) -> None:
    assert marshalling.validate_param_type(raw, context="参数") == expected


@pytest.mark.parametrize("raw", ["const char*", "char", "size_t", "short"])
def test_validate_return_type_accepts_char_and_size_types(raw: str) -> None:
    result = marshalling.validate_return_type(raw, context="返回")
    assert result == marshalling.normalize_cpp_type("std::string" if raw == "const char*" else raw)


def test_python_type_of_char_and_const_char_pointer() -> None:
    assert marshalling.python_type_of("char") == "str"
    assert marshalling.python_type_of("const char*") == "str"
    assert marshalling.python_type_of("size_t") == "int"
