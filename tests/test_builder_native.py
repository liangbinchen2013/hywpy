"""Tests for the pure C++ build path."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from hywpy.backends.cpp_backend import executable_suffix
from hywpy.builder import build_native_cpp, check_native_cpp
from hywpy.config import CppConfig, ProjectConfig
from hywpy.errors import HywpyError

requires_gpp = pytest.mark.skipif(shutil.which("g++") is None, reason="g++ is not available")


def _run(exe: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(exe), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_check_native_cpp_missing_source(tmp_path: Path) -> None:
    with pytest.raises(HywpyError) as excinfo:
        check_native_cpp(tmp_path / "missing.cpp")
    assert excinfo.value.code == "E3001"
    assert "源文件不存在" in excinfo.value.message


def test_build_native_cpp_missing_source(tmp_path: Path) -> None:
    with pytest.raises(HywpyError) as excinfo:
        build_native_cpp(tmp_path / "missing.cpp", output_dir=tmp_path / "out")
    assert excinfo.value.code == "E3001"
    assert not (tmp_path / "out").exists()


@requires_gpp
def test_check_native_cpp_reports_syntax_errors(tmp_path: Path) -> None:
    good = tmp_path / "good.cpp"
    good.write_text("int main() { return 0; }\n", encoding="utf-8")
    result = check_native_cpp(good)
    assert "-fsyntax-only" in result.command
    assert not (tmp_path / f"good{executable_suffix()}").exists()

    bad = tmp_path / "bad.cpp"
    bad.write_text("int main() { return nope; }\n", encoding="utf-8")
    with pytest.raises(HywpyError) as excinfo:
        check_native_cpp(bad)
    error = excinfo.value
    assert error.code == "E5001"
    assert "C++ 编译失败" in error.message
    assert "nope" in error.message


@requires_gpp
def test_build_native_cpp_compiles_and_caches(tmp_path: Path) -> None:
    source = tmp_path / "hello.cpp"
    source.write_text(
        "#include <iostream>\n"
        "int main(int argc, char** argv) {\n"
        '    std::cout << 1 << " " << (argc > 1 ? argv[1] : "") << std::endl;\n'
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    cache = tmp_path / "cache"
    out_one = tmp_path / "out1"

    first = build_native_cpp(source, output_dir=out_one, cache_dir=cache)

    assert first.cache_hit is False
    assert first.compiled is not None
    assert first.cache_key is not None
    assert first.executable_path.is_file()
    assert _run(first.executable_path, "abc").stdout.strip() == "1 abc"

    out_two = tmp_path / "out2"
    second = build_native_cpp(source, output_dir=out_two, cache_dir=cache)

    assert second.cache_hit is True
    assert second.compiled is None
    assert second.cache_key == first.cache_key
    assert second.executable_path.is_file()
    assert _run(second.executable_path, "abc").stdout.strip() == "1 abc"

    source.write_text(
        "#include <iostream>\n"
        "int main(int argc, char** argv) {\n"
        '    std::cout << 2 << " " << (argc > 1 ? argv[1] : "") << std::endl;\n'
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    out_three = tmp_path / "out3"
    third = build_native_cpp(source, output_dir=out_three, cache_dir=cache)

    assert third.cache_hit is False
    assert third.cache_key != first.cache_key
    assert _run(third.executable_path, "abc").stdout.strip() == "2 abc"


@requires_gpp
def test_build_native_cpp_uses_project_includes(tmp_path: Path) -> None:
    include_dir = tmp_path / "include"
    include_dir.mkdir()
    (include_dir / "answer.hpp").write_text(
        "inline int answer() { return 42; }\n", encoding="utf-8"
    )
    source = tmp_path / "uses.cpp"
    source.write_text(
        '#include <iostream>\n#include "answer.hpp"\n'
        "int main() { std::cout << answer() << std::endl; return 0; }\n",
        encoding="utf-8",
    )
    config = ProjectConfig(
        cpp=CppConfig(flags=("-O0",), includes=("./include",)),
        root=tmp_path.resolve(),
    )
    out = tmp_path / "out"

    result = build_native_cpp(source, output_dir=out, config=config)

    assert result.executable_path.is_file()
    assert _run(result.executable_path).stdout.strip() == "42"
