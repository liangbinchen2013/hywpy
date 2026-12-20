"""Tests for the C++ iostream compatibility runtime."""

from __future__ import annotations

import io
import sys

import pytest

from hywpy.runtime.io import (
    _Cin,
    _Cout,
    _CppChar,
    _CppString,
    _hywpy_char,
    _hywpy_div,
    _hywpy_empty,
    _hywpy_map,
    _hywpy_mod,
    _hywpy_post_inc,
    _hywpy_post_inc_path,
    _hywpy_pre_inc,
    _hywpy_pre_inc_path,
    _hywpy_printf,
    _hywpy_set,
    _hywpy_string,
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


def test_cpp_char_arithmetic_increment_and_casts() -> None:
    first = _hywpy_char("B")
    second = _hywpy_char("A")
    assert first - second == 1
    assert int(_hywpy_char("A")) == 65
    assert _hywpy_char("A") + 2 == 67
    assert 2 + _hywpy_char("A") == 67
    assert _hywpy_char("C") - 1 == 66
    assert _hywpy_char("A") + _hywpy_char("B") == 131
    assert _hywpy_char("A") * 2 == 130
    assert 2 * _hywpy_char("A") == 130
    assert first - 1 == 65
    assert int(_hywpy_char("B")) == 66
    assert _hywpy_char("A") == "A"
    assert _hywpy_char("A") < _hywpy_char("B")
    assert _hywpy_div(_hywpy_char("G"), 2) == 35
    assert _hywpy_mod(_hywpy_char("G"), 4) == 3
    assert _hywpy_char("G") / 2 == 35
    value = _hywpy_char("A")
    assert value + 1 == 66
    assert isinstance(value, _CppChar)
    value += 1
    assert isinstance(value, _CppChar)
    assert str(value) == "B"
    value *= 1
    assert isinstance(value, _CppChar)
    assert str(value) == "B"
    value -= 2
    assert isinstance(value, _CppChar)
    assert str(value) == "@"

    container = ["A"]
    container[0] = _hywpy_char(container[0])
    old = _hywpy_post_inc(container, 0)
    assert str(old) == "A"
    assert str(container[0]) == "B"
    new = _hywpy_pre_inc(container, 0)
    assert str(new) == "C"
    assert _hywpy_post_inc(container, 0, -1) == _CppChar("C")
    assert str(container[0]) == "B"


def test_cpp_string_mutation_find_npos_and_methods() -> None:
    text = _hywpy_string("abc")
    assert isinstance(text, _CppString)
    assert text[1] == "b"
    text[1] = "Z"
    assert str(text) == "aZc"
    assert text.substr(1) == "Zc"
    assert text.substr(0, 2) == "aZ"
    assert not text.empty()
    assert text.size() == 3
    assert text.find("Z") == 1
    assert text.find("z") == _CppString.npos == -1
    text += "!"
    assert str(text) == "aZc!"
    assert str(text + " end") == "aZc! end"
    assert str("pre " + text) == "pre aZc!"
    assert str(text * 2) == "aZc!aZc!"
    assert text < "b"
    assert "Zc" in text
    assert str(_hywpy_string("x", 3)) == "xxx"
    assert str(_hywpy_string(3, _CppChar("x"))) == "xxx"
    assert str(_hywpy_substr(text, 1, 2)) == "Zc"
    assert str(_hywpy_string(text)) == "aZc!"
    copy = _hywpy_string(text)
    copy[0] = "X"
    assert str(text) == "aZc!"
    assert str(copy) == "XZc!"


def test_post_and_pre_increment_helpers_support_lists_and_dicts() -> None:
    values = [1, 2]
    assert _hywpy_post_inc(values, 0) == 1
    assert values[0] == 2
    assert _hywpy_pre_inc(values, 1) == 3
    assert values[1] == 3
    mapping = {"a": 5}
    assert _hywpy_post_inc(mapping, "a", -1) == 5
    assert mapping["a"] == 4


def test_post_and_pre_increment_path_helpers_handle_nested_containers() -> None:
    matrix = [[1, 2], [3, 4]]
    assert _hywpy_post_inc_path(matrix, [0, 1]) == 2
    assert matrix[0][1] == 3
    assert _hywpy_pre_inc_path(matrix, [1, 0], -1) == 2
    assert matrix[1][0] == 2

    chars = [[_CppChar("A")]]
    old = _hywpy_post_inc_path(chars, [0, 0])
    assert str(old) == "A"
    assert str(chars[0][0]) == "B"
    new = _hywpy_pre_inc_path(chars, [0, 0])
    assert str(new) == "C"
    assert str(chars[0][0]) == "C"
