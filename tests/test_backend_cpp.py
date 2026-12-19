"""Tests for the C++ compiler backend."""

from __future__ import annotations

import importlib
import shutil
import subprocess
import sys
import sysconfig
import uuid
from pathlib import Path

import pytest

from hywpy.backends import (
    CompileResult,
    build_compile_command,
    compile_extension,
    cpp_backend,
    extension_suffix,
)
from hywpy.bridge import generate_bindings
from hywpy.config import CppConfig
from hywpy.errors import HywpyError
from hywpy.frontend import parse


def test_extension_suffix_matches_python() -> None:
    suffix = extension_suffix()
    assert suffix == sysconfig.get_config_var("EXT_SUFFIX")
    if sys.platform == "win32":
        assert suffix.endswith(".pyd")
    else:
        assert suffix.endswith(".so")


def test_build_compile_command_includes_flags_and_includes(tmp_path: Path) -> None:
    config = CppConfig(
        standard="c++20",
        compiler="g++",
        flags=("-O0", "-Wall"),
        includes=("./include", str(tmp_path / "abs")),
    )
    source = tmp_path / "mod.cpp"
    output = tmp_path / "mod.so"
    command = build_compile_command(
        source,
        output,
        compiler="g++",
        cpp=config,
        base_dir=tmp_path,
        pybind11_include="/pb/include",
        python_include="/py/include",
        platform="linux",
    )
    assert command[:3] == ["g++", "-shared", "-fPIC"]
    assert "-std=c++20" in command
    assert command.index("-O0") < command.index(str(source))
    assert command.index("-Wall") < command.index(str(source))
    assert ["-I", "/pb/include"][0] == command[command.index("/pb/include") - 1]
    assert command[command.index("/py/include") - 1] == "-I"
    assert command[command.index(str((tmp_path / "include").resolve())) - 1] == "-I"
    assert command[command.index(str((tmp_path / "abs").resolve())) - 1] == "-I"
    assert command[command.index(str(source)) + 1 : command.index(str(source)) + 3] == [
        "-o",
        str(output),
    ]
    assert "-static" not in command
    assert not any(part.startswith("-lpython") for part in command)


def test_build_compile_command_windows_links_python() -> None:
    source = Path("mod.cpp")
    output = Path("mod.pyd")
    command = build_compile_command(
        source,
        output,
        compiler="g++",
        pybind11_include="/pb",
        python_include="/py",
        platform="win32",
    )
    assert "-fPIC" not in command
    assert "-static" in command
    assert command.index("-static") < command.index(str(source))
    assert command[command.index("/pb") - 1] == "-I"
    assert command[command.index("/py") - 1] == "-I"
    assert f"-lpython{sys.version_info.major}{sys.version_info.minor}" in command
    assert command[command.index(str(source)) + 1 : command.index(str(source)) + 3] == [
        "-o",
        str(output),
    ]


def test_missing_compiler_raises_e5002(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: None)
    with pytest.raises(HywpyError) as excinfo:
        compile_extension(
            "int x;", module_name="m", output_dir=tmp_path, cpp=CppConfig(compiler="nope++")
        )
    error = excinfo.value
    assert error.code == "E5002"
    assert "找不到 C++ 编译器: nope++" in error.message
    assert error.hint is not None and "compiler" in error.hint
    assert not (tmp_path / "m.cpp").exists()


def test_successful_compile_records_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(command)
        output = Path(command[command.index("-o") + 1])
        output.write_bytes(b"fake")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cpp_backend.subprocess, "run", fake_run)
    result = compile_extension(
        "// source\n",
        module_name="demo",
        output_dir=tmp_path,
        base_dir=tmp_path,
    )
    assert isinstance(result, CompileResult)
    assert result.module_name == "demo"
    assert result.source_path == (tmp_path / "demo.cpp").resolve()
    assert result.output_path == (tmp_path / f"demo{extension_suffix()}").resolve()
    assert result.source_path.read_text(encoding="utf-8") == "// source\n"
    assert result.command == tuple(seen[0])
    assert result.command[0] == "/usr/bin/g++"


def test_compile_failure_raises_e5001_with_compiler_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="demo.cpp:1: error: boom")

    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: "/usr/bin/g++")
    monkeypatch.setattr(cpp_backend.subprocess, "run", fake_run)
    with pytest.raises(HywpyError) as excinfo:
        compile_extension("bad", module_name="bad", output_dir=tmp_path)
    error = excinfo.value
    assert error.code == "E5001"
    assert "C++ 编译失败（退出码 1）" in error.message
    assert "demo.cpp:1: error: boom" in error.message
    assert error.hint is not None and "bad.cpp" in error.hint


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ is not available")
def test_compiles_and_imports_generated_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module_name = f"hywpy_ext_{uuid.uuid4().hex[:8]}"
    module = parse(
        "cpp '''\n"
        "int add(int a, int b) { return a + b; }\n"
        "std::vector<int> repeat(int value, int count) {\n"
        "    return std::vector<int>(count, value);\n"
        "}\n"
        "'''\n",
        filename="demo.hywpy",
    )
    bindings = generate_bindings(module, module_name=module_name)
    result = compile_extension(
        bindings.cpp_source,
        module_name=module_name,
        output_dir=tmp_path,
        base_dir=tmp_path,
    )

    assert result.output_path.exists()
    assert result.source_path.exists()
    monkeypatch.syspath_prepend(str(tmp_path))
    loaded = importlib.import_module(module_name)
    try:
        assert loaded.add(2, 3) == 5
        assert loaded.repeat(7, 3) == [7, 7, 7]
    finally:
        sys.modules.pop(module_name, None)
