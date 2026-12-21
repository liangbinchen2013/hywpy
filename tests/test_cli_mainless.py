"""Tests for headerless and main-less hywpy C++-dialect scripts."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
from contextlib import redirect_stdout

import pytest

from hywpy.frontend import parse, transpile_cpp_host
from hywpy.frontend.interpolation import interpolate_module
from hywpy.runtime import cin

requires_gpp = pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")


def _transpile(source: str, *, filename: str = "script.hywpy"):
    module = parse(source, host="cpp", filename=filename)
    interpolated = interpolate_module(module)
    return transpile_cpp_host(module, block_codes=interpolated)


def _execute(generated, *, stdin: str = "") -> str:
    stdout = io.StringIO()
    old_stdin = sys.stdin
    cin._buffer.clear()
    sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(stdout):
            exec(compile(generated.source, "<generated>", "exec"), {"__name__": "__main__"})
    finally:
        sys.stdin = old_stdin
        cin._buffer.clear()
    return stdout.getvalue()


def _run_cli(cwd, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-m", "hywpy", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=cwd,
        env=env,
    )


def test_transpile_headerless_mainless_script() -> None:
    generated = _transpile(
        "def add(a, b):\n"
        "    return a + b\n"
        "a = 0\n"
        "a++\n"
        "a--\n"
        "a++\n"
        "std::cout << add(a, 5) << std::endl\n"
    )

    assert "#include" not in generated.source
    assert "int main" not in generated.source
    assert "def add(a, b):" in generated.source
    assert _execute(generated) == "6\n"


def test_transpile_headerless_mainless_stdin_class_and_loop() -> None:
    generated = _transpile(
        "struct Edge {\n"
        "    int to\n"
        "    int cap\n"
        "}\n"
        "e = Edge(2, 3)\n"
        "total = 0\n"
        "for (int i = 1; i <= 3; i++) {\n"
        "    total = total + i\n"
        "}\n"
        "x = 0\n"
        "std::cin >> x\n"
        "std::cout << e.to + e.cap + total + x << std::endl\n"
    )

    assert _execute(generated, stdin="4\n") == "15\n"


def test_transpile_mainless_function_declared_after_top_level_call() -> None:
    generated = _transpile(
        "result = add(2, 3)\n"
        "std::cout << result << std::endl\n"
        "def add(a, b) {\n"
        "    return a + b\n"
        "}\n"
    )

    assert _execute(generated) == "5\n"


def test_transpile_headerless_mainless_raw_python_block() -> None:
    generated = _transpile(
        "python '''\nfor value in range(3):\n    print(value, end=' ')\n'''\n"
        "std::cout << std::endl\n"
    )

    assert _execute(generated) == "0 1 2 \n"


def test_unpinned_headerless_mainless_hywpy_runs_as_cpp_dialect(tmp_path, capsys) -> None:
    from hywpy.cli import main

    source = tmp_path / "script.hywpy"
    source.write_text(
        "a = 0\na++\na++\nstd::cout << a << std::endl\n",
        encoding="utf-8",
    )

    assert main(["check", str(source)]) == 0
    assert "C++ 已转译为" in capsys.readouterr().out

    result = _run_cli(tmp_path, "run", str(source))
    assert result.returncode == 0, result.stderr
    assert result.stdout == "2\n"
    assert not (tmp_path / ".hywpycache").exists()


def test_unpinned_typed_unqualified_cout_mainless_hywpy(tmp_path, capsys) -> None:
    from hywpy.cli import main

    source = tmp_path / "typed.hywpy"
    source.write_text(
        "int a = 0\na++\ncout << a << endl\n",
        encoding="utf-8",
    )

    assert main(["check", str(source)]) == 0
    assert "C++ 已转译为" in capsys.readouterr().out
    result = _run_cli(tmp_path, "run", str(source))
    assert result.returncode == 0, result.stderr
    assert result.stdout == "1\n"


def test_unpinned_headerless_class_script_runs(tmp_path) -> None:
    source = tmp_path / "edge.hywpy"
    source.write_text(
        "class Edge {\n"
        "    def __init__(self, value) {\n"
        "        self.value = value\n"
        "    }\n"
        "}\n"
        "e = Edge(7)\n"
        "std::cout << e.value\n",
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "run", str(source))
    assert result.returncode == 0, result.stderr
    assert result.stdout == "7"


def test_cpp_file_headerless_mainless_dialect_is_autodetected(tmp_path) -> None:
    source = tmp_path / "script.cpp"
    source.write_text(
        "a = 0\na++\nstd::cout << a << std::endl\n",
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "run", str(source))
    assert result.returncode == 0, result.stderr
    assert result.stdout == "1\n"


@requires_gpp
def test_compile_headerless_mainless_script_to_exe(tmp_path) -> None:
    source = tmp_path / "script.hywpy"
    source.write_text(
        "def add(a, b):\n"
        "    return a + b\n"
        "x = 0\n"
        "std::cin >> x\n"
        "std::cout << add(x, 5) << std::endl\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"

    built = _run_cli(tmp_path, "compile", "--host", "cpp", str(source), "-o", str(out))
    assert built.returncode == 0, built.stderr
    executable = out / f"{source.stem}{'.exe' if sys.platform == 'win32' else ''}"
    assert executable.is_file()
    completed = subprocess.run(
        [str(executable)],
        input="7\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "12\n"
