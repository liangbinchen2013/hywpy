"""Tests for generating C++ executables that embed a Python entry script."""

from __future__ import annotations

from hywpy.bridge import script_embed_gen
from hywpy.bridge.script_embed_gen import generate_script_executable


def test_generate_script_executable_embeds_script_and_runtime() -> None:
    script = "def answer():\n    return 42\nprint(answer())\n"

    result = generate_script_executable(script)

    assert result.script == script
    assert "py::exec(" in result.cpp_source
    assert 'py::module_::import("__main__")' in result.cpp_source
    assert 'modules["hywpy.runtime"] = runtime;' in result.cpp_source
    assert 'sys.attr("argv") = arguments;' in result.cpp_source
    assert "def answer():" in result.cpp_source
    assert "class _Cin:" in result.cpp_source
    assert "py::handle(PyExc_SystemExit)" in result.cpp_source


def test_generate_script_executable_reads_runtime_io_source(tmp_path, monkeypatch) -> None:
    runtime_file = tmp_path / "runtime_io.py"
    runtime_file.write_text("class _Cin:\n    pass\ncin = _Cin()\n", encoding="utf-8")
    monkeypatch.setattr(script_embed_gen, "RUNTIME_IO_SOURCE", runtime_file)

    result = generate_script_executable("print('hi')\n")

    assert "class _Cin:" in result.cpp_source
    assert "cin = _Cin()" in result.cpp_source


def test_generate_script_executable_handles_raw_delimiter_conflict() -> None:
    script = 'text = ")HYWPY_PY"\nprint(text)\n'

    result = generate_script_executable(script)

    assert 'R"HYWPY_PY(' in result.cpp_source
    assert 'R"HYWPY_PY_(' in result.cpp_source
    assert 'text = ")HYWPY_PY"' in result.cpp_source


def test_generate_script_executable_formats_python_runtime_errors() -> None:
    result = generate_script_executable("raise ValueError('boom')\n")

    assert "error[E6001]: Python 运行时错误: " in result.cpp_source
    assert 'value.attr("__class__").attr("__name__")' in result.cpp_source
    assert "std::string message = py::str(value).cast<std::string>();" in result.cpp_source
    assert "运行期错误不会输出内部堆栈" in result.cpp_source
    assert "hywpy_console_text" in result.cpp_source
    assert "WideCharToMultiByte" in result.cpp_source
