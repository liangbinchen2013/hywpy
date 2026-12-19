"""Tests for error types and diagnostic formatting."""

from __future__ import annotations

from hywpy.errors import HywpyError, SourceSpan, format_diagnostic


def test_format_error_with_span_and_hint() -> None:
    err = HywpyError(
        "E4001",
        "不支持的跨语言类型 'int*'",
        hint="指针类型需手动绑定，参见文档 8.4 节",
        span=SourceSpan(
            file="main.hywpy",
            line=12,
            column=5,
            length=15,
            source_line="cpp ''' int* p = get(); ... '''",
        ),
    )

    assert err.format() == (
        "error[E4001]: 不支持的跨语言类型 'int*'\n"
        "  --> main.hywpy:12:5\n"
        "   |\n"
        "12 | cpp ''' int* p = get(); ... '''\n"
        "   |     ^^^^^^^^^^^^^^^\n"
        "   |\n"
        "   = 提示: 指针类型需手动绑定，参见文档 8.4 节"
    )


def test_format_without_span_or_hint() -> None:
    err = HywpyError("E3001", "源文件不存在 'missing.hywpy'")

    assert err.format() == "error[E3001]: 源文件不存在 'missing.hywpy'"
    assert str(err) == "E3001: 源文件不存在 'missing.hywpy'"


def test_format_with_span_without_source_line() -> None:
    err = HywpyError(
        "E5001",
        "g++ 编译失败",
        hint="检查 C++ 代码",
        span=SourceSpan(file="main.hywpy", line=7, column=2),
    )

    assert err.format() == (
        "error[E5001]: g++ 编译失败\n  --> main.hywpy:7:2\n  = 提示: 检查 C++ 代码"
    )


def test_warning_severity_is_derived_from_code() -> None:
    assert format_diagnostic("W2001", "变量未声明类型") == "warning[W2001]: 变量未声明类型"
    assert HywpyError("E1001", "未预期的输入").severity == "error"
    assert HywpyError("W2001", "变量未声明类型").severity == "warning"


def test_caret_length_clamped_to_at_least_one() -> None:
    rendered = format_diagnostic(
        "E1001",
        "bad",
        span=SourceSpan(file="a.hywpy", line=1, column=1, length=0, source_line="x"),
    )

    assert rendered.splitlines()[4] == "  | ^"
