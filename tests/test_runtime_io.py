"""Tests for the C++ iostream compatibility runtime."""

from __future__ import annotations

import io
import sys

import pytest

from hywpy.runtime.io import _Cin, _Cout, cin, cout, endl, ends, flush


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
