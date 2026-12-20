"""Tests for the C++ iostream compatibility runtime."""

from __future__ import annotations

import io
import sys

import pytest

from hywpy.runtime.io import (
    _Cin,
    _Cout,
    _hywpy_div,
    _hywpy_empty,
    _hywpy_map,
    _hywpy_mod,
    _hywpy_printf,
    _hywpy_set,
    _hywpy_substr,
    _hywpy_vec,
    cin,
    cout,
    endl,
    ends,
    flush,
)


def test_cout_chains_and_flushes(capsys: pytest.CaptureFixture[str]) -> None:
    cout << "sum=" << 3 + 4 << endl
    assert capsys.readouterr().out == "sum=7\n"


def test_cout_formats_bool_like_cpp(capsys: pytest.CaptureFixture[str]) -> None:
    cout << True << " " << False << endl
    assert capsys.readouterr().out == "1 0\n"


def test_cout_handles_manipulators(capsys: pytest.CaptureFixture[str]) -> None:
    cout << "a" << flush << "b" << ends << "c"
    captured = capsys.readouterr().out
    assert captured == "ab\0c"


def test_cout_can_write_to_replaced_stdout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buffer = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buffer)

    _Cout() << "hello" << endl

    assert buffer.getvalue() == "hello\n"


def test_cin_reads_whitespace_separated_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("  3 1\n4\n  1 5 \n"))
    reader = _Cin()

    assert reader.read_int() == 3
    assert reader.read_tokens(2) == ["1", "4"]
    assert reader.read_float() == 1.0
    assert reader.read_token() == "5"


def test_cin_read_bool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("true 0 1 false\n"))
    reader = _Cin()

    assert reader.read_bool() is True
    assert reader.read_bool() is False
    assert reader.read_bool() is True
    assert reader.read_bool() is False


def test_cin_reports_token_on_bad_int(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("abc\n"))
    reader = _Cin()

    with pytest.raises(ValueError, match="无法将 'abc' 解析为 int"):
        reader.read_int()


def test_cin_raises_eof_when_input_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("1\n"))
    reader = _Cin()

    assert reader.read_int() == 1
    with pytest.raises(EOFError, match="输入提前结束"):
        reader.read_int()


def test_global_cin_uses_current_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("42\n"))
    cin._buffer.clear()

    assert cin.read_int() == 42


def test_to_str_formats_floats_like_cpp(capsys: pytest.CaptureFixture[str]) -> None:
    cout << 3.0 << " " << 0.0 << " " << 0.5 << " " << float("inf") << endl

    assert capsys.readouterr().out == "3 0 0.5 inf\n"


def test_div_and_mod_truncate_toward_zero() -> None:
    assert _hywpy_div(7, 2) == 3
    assert _hywpy_div(-7, 2) == -3
    assert _hywpy_div(7, -2) == -3
    assert _hywpy_mod(-7, 2) == -1
    assert _hywpy_mod(7, -2) == 1
    assert _hywpy_div(7.0, 2) == 3.5


def test_substr_and_empty_helpers() -> None:
    assert _hywpy_substr("hello world", 0, 5) == "hello"
    assert _hywpy_substr("hello", 2) == "llo"
    assert _hywpy_substr("hello", -2) == "lo"
    assert _hywpy_substr("hello", 2, 0) == ""
    assert _hywpy_empty([]) is True
    assert _hywpy_empty([1]) is False


def test_vector_set_and_map_helpers() -> None:
    zeros = _hywpy_vec(5)
    filled = _hywpy_vec(4, 7)
    values = _hywpy_vec([3, 1])
    values.push_back(4)
    assert list(zeros) == [0, 0, 0, 0, 0]
    assert list(filled) == [7, 7, 7, 7]
    assert values.front() == 3
    assert values.back() == 4
    assert values.pop_back() == 4
    assert values.size() == 2
    assert _hywpy_vec().empty() is True
    assert _hywpy_vec((1, 2)).size() == 2
    assert list(_hywpy_vec(5)) == [0] * 5
    assert list(_hywpy_vec(2, 9)) == [9, 9]
    assert list(_hywpy_vec(2, 9, 1)) == [2, 9, 1]
    assert list(_hywpy_vec(0)) == []

    items = _hywpy_set([3, 1, 3])
    items.insert(2)
    assert list(items) == [1, 2, 3]
    assert items.count(3) == 1
    assert items.count(9) == 0
    assert items.size() == 3
    assert items.empty() is False
    assert _hywpy_set().empty() is True

    mapping = _hywpy_map([("b", 2), ("a", 1)])
    assert list(mapping) == ["a", "b"]
    assert mapping["missing"] == 0
    mapping["c"] = 3
    assert mapping.count("a") == 1
    assert mapping.count("z") == 0
    assert mapping.size() == 3
    assert _hywpy_map({"x": 1}).size() == 1
    assert _hywpy_map().empty() is True


def test_printf_helper_formats_common_specifiers(capsys: pytest.CaptureFixture[str]) -> None:
    written = _hywpy_printf("%d %s %.2f %c %% %05d %x", 42, "hi", 1.5, 65, 7, 255)

    output = capsys.readouterr().out
    assert output == "42 hi 1.50 A % 00007 ff"
    assert written == len(output)
    written = _hywpy_printf("%d %d", 1)
    assert capsys.readouterr().out == "1 %d"
    assert written == 4
