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
    ExecutableResult,
    build_compile_command,
    build_executable_command,
    build_native_command,
    check_cpp_source,
    check_source_file,
    compile_executable,
    compile_extension,
    compile_source_file,
    cpp_backend,
    executable_suffix,
    extension_suffix,
    syntax_check_command,
)
from hywpy.bridge import generate_bindings, generate_embedded_executable
from hywpy.config import CppConfig
from hywpy.errors import HywpyError
from hywpy.frontend import interpolate_module, parse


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


def test_executable_suffix_depends_on_platform() -> None:
    assert executable_suffix("win32") == ".exe"
    assert executable_suffix("linux") == ""
    assert executable_suffix("darwin") == ""


def test_build_executable_command_windows_links_python(tmp_path: Path) -> None:
    config = CppConfig(
        standard="c++20",
        compiler="g++",
        flags=("-O0", "-Wall"),
        includes=("./include",),
    )
    source = tmp_path / "prog.cpp"
    output = tmp_path / "prog.exe"
    command = build_executable_command(
        source,
        output,
        compiler="g++",
        cpp=config,
        base_dir=tmp_path,
        pybind11_include="/pb/include",
        python_include="/py/include",
        platform="win32",
    )
    assert command[:2] == ["g++", "-std=c++20"]
    assert "-shared" not in command
    assert "-fPIC" not in command
    assert command.index("-O0") < command.index(str(source))
    assert command.index("-Wall") < command.index(str(source))
    assert command[command.index("/pb/include") - 1] == "-I"
    assert command[command.index("/py/include") - 1] == "-I"
    include_dir = str((tmp_path / "include").resolve())
    assert command[command.index(include_dir) - 1] == "-I"
    assert command.index("-static") < command.index(str(source))
    assert command[command.index(str(source)) + 1 : command.index(str(source)) + 3] == [
        "-o",
        str(output),
    ]
    assert command[-1] == f"-lpython{sys.version_info.major}{sys.version_info.minor}"


def test_build_executable_command_non_windows_has_no_static(tmp_path: Path) -> None:
    command = build_executable_command(
        tmp_path / "prog.cpp",
        tmp_path / "prog",
        compiler="g++",
        pybind11_include="/pb/include",
        python_include="/py/include",
        platform="linux",
    )
    assert "-static" not in command
    assert command[-1] == f"-lpython{sys.version_info.major}{sys.version_info.minor}"


def test_compile_executable_missing_compiler_raises_e5002(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: None)
    with pytest.raises(HywpyError) as excinfo:
        compile_executable(
            "int main() { return 0; }",
            program_name="prog",
            output_dir=tmp_path,
            cpp=CppConfig(compiler="nope++"),
        )
    assert excinfo.value.code == "E5002"
    assert "找不到 C++ 编译器: nope++" in excinfo.value.message
    assert not (tmp_path / "prog.cpp").exists()


def test_compile_executable_records_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(command)
        Path(command[command.index("-o") + 1]).write_bytes(b"fake-exe")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cpp_backend.subprocess, "run", fake_run)
    result = compile_executable(
        "// program\n",
        program_name="demo_prog",
        output_dir=tmp_path,
        base_dir=tmp_path,
    )
    assert isinstance(result, ExecutableResult)
    assert result.program_name == "demo_prog"
    assert result.source_path == (tmp_path / "demo_prog.cpp").resolve()
    assert result.output_path == (tmp_path / f"demo_prog{executable_suffix()}").resolve()
    assert result.source_path.read_text(encoding="utf-8") == "// program\n"
    assert result.command == tuple(seen[0])
    assert result.command[0] == "/usr/bin/g++"


def test_compile_executable_failure_raises_e5001(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="prog.cpp:1: error: nope")

    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: "/usr/bin/g++")
    monkeypatch.setattr(cpp_backend.subprocess, "run", fake_run)
    with pytest.raises(HywpyError) as excinfo:
        compile_executable("bad", program_name="bad", output_dir=tmp_path)
    error = excinfo.value
    assert error.code == "E5001"
    assert "C++ 编译失败（退出码 1）" in error.message
    assert "prog.cpp:1: error: nope" in error.message
    assert error.hint is not None and "bad.cpp" in error.hint


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ is not available")
def test_compiles_and_runs_generated_embed_executable(tmp_path: Path) -> None:
    program_name = f"hywpy_embed_{uuid.uuid4().hex[:8]}"
    source = (
        "#include <iostream>\n"
        "#include <string>\n"
        "#include <vector>\n"
        "python '''\n"
        "def process(data):\n"
        "    return sorted(data, reverse=True)\n"
        "def scale(x):\n"
        "    return x * $N\n"
        "def boom():\n"
        "    raise ValueError('kaboom')\n"
        "'''\n"
        "const int N = 10;\n"
        "int main(int argc, char** argv) {\n"
        '    auto result = py::call("process", std::vector<int>{3, 1, 4, 1, 5});\n'
        '    for (int x : result) std::cout << x << " ";\n'
        "    std::cout << std::endl;\n"
        '    std::cout << py::call("scale", 5).cast<int>() << std::endl;\n'
        '    if (argc > 1 && std::string(argv[1]) == "--fail") py::call("boom");\n'
        "    if (argc > 1) std::cout << argv[1] << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )
    module = parse(source, host="cpp", filename="embed.hywpy")
    embed = generate_embedded_executable(
        module,
        block_codes=interpolate_module(module),
    )
    result = compile_executable(
        embed.cpp_source,
        program_name=program_name,
        output_dir=tmp_path,
        base_dir=tmp_path,
    )
    assert result.output_path.exists()

    normal = subprocess.run(
        [str(result.output_path), "hello"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert normal.returncode == 0, normal.stderr
    assert normal.stdout.splitlines() == ["5 4 3 1 1 ", "50", "hello"]

    failing = subprocess.run(
        [str(result.output_path), "--fail"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert failing.returncode == 1
    assert "ValueError" in failing.stderr
    assert "kaboom" in failing.stderr


def test_build_native_command_has_no_python_dependency(tmp_path: Path) -> None:
    config = CppConfig(
        standard="c++20",
        compiler="g++",
        flags=("-O0", "-Wall"),
        includes=("./include", str(tmp_path / "abs")),
    )
    source = tmp_path / "prog.cpp"
    output = tmp_path / "prog.exe"
    command = build_native_command(
        source,
        output,
        compiler="g++",
        cpp=config,
        base_dir=tmp_path,
        platform="win32",
    )
    assert command[:2] == ["g++", "-std=c++20"]
    assert "-shared" not in command
    assert "-fPIC" not in command
    assert command[command.index(str((tmp_path / "include").resolve())) - 1] == "-I"
    assert command[command.index(str((tmp_path / "abs").resolve())) - 1] == "-I"
    assert command.index("-static") < command.index(str(source))
    assert command[command.index(str(source)) + 1 :] == ["-o", str(output)]
    assert not any(part.startswith("-lpython") for part in command)
    assert "-fsyntax-only" not in command

    linux = build_native_command(
        source,
        output,
        compiler="g++",
        cpp=config,
        base_dir=tmp_path,
        platform="linux",
    )
    assert "-static" not in linux
    assert not any("pybind11" in part for part in linux)


def test_syntax_check_command(tmp_path: Path) -> None:
    command = syntax_check_command(
        tmp_path / "prog.cpp",
        compiler="/usr/bin/g++",
        cpp=CppConfig(includes=("./include",)),
        base_dir=tmp_path,
    )
    assert command[0] == "/usr/bin/g++"
    assert command[-2:] == ["-fsyntax-only", str(tmp_path / "prog.cpp")]
    assert command[command.index(str((tmp_path / "include").resolve())) - 1] == "-I"
    assert not any(part.startswith("-lpython") for part in command)


def test_compile_source_file_records_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(command)
        Path(command[command.index("-o") + 1]).write_bytes(b"native-exe")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cpp_backend.subprocess, "run", fake_run)
    source = tmp_path / "hello.cpp"
    source.write_text("int main() { return 0; }\n", encoding="utf-8")

    result = compile_source_file(source, output_dir=tmp_path / "out", base_dir=tmp_path)

    assert isinstance(result, ExecutableResult)
    assert result.program_name == "hello"
    assert result.source_path == source.resolve()
    assert result.output_path == (tmp_path / "out" / f"hello{executable_suffix()}").resolve()
    assert result.output_path.read_bytes() == b"native-exe"
    assert source.read_text(encoding="utf-8") == "int main() { return 0; }\n"
    assert result.command == tuple(seen[0])
    assert seen[0][0] == "/usr/bin/g++"


def test_check_source_file_invokes_syntax_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: "/usr/bin/g++")
    monkeypatch.setattr(cpp_backend.subprocess, "run", fake_run)
    source = tmp_path / "prog.cpp"
    source.write_text("int main() { return 0; }\n", encoding="utf-8")

    command = check_source_file(source, base_dir=tmp_path)

    assert command == tuple(seen[0])
    assert "-fsyntax-only" in seen[0]
    assert not (tmp_path / f"prog{executable_suffix()}").exists()


def test_compile_source_file_missing_compiler_raises_e5002(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: None)
    source = tmp_path / "prog.cpp"
    source.write_text("int main() { return 0; }\n", encoding="utf-8")

    with pytest.raises(HywpyError) as excinfo:
        compile_source_file(
            source,
            output_dir=tmp_path / "out",
            cpp=CppConfig(compiler="nope++"),
        )

    assert excinfo.value.code == "E5002"
    assert not (tmp_path / "out").exists()


def test_check_source_file_failure_raises_e5001(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="prog.cpp:1: error: boom")

    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: "/usr/bin/g++")
    monkeypatch.setattr(cpp_backend.subprocess, "run", fake_run)
    source = tmp_path / "prog.cpp"
    source.write_text("int main() { return 0; }\n", encoding="utf-8")

    with pytest.raises(HywpyError) as excinfo:
        check_source_file(source, base_dir=tmp_path)

    assert excinfo.value.code == "E5001"
    assert "prog.cpp:1: error: boom" in excinfo.value.message


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ is not available")
def test_gpp_checks_compiles_and_runs_pure_cpp(tmp_path: Path) -> None:
    includes = tmp_path / "include"
    includes.mkdir()
    (includes / "answer.hpp").write_text("inline int answer() { return 42; }\n", encoding="utf-8")
    source = tmp_path / "native.cpp"
    source.write_text(
        '#include <iostream>\n#include "answer.hpp"\n'
        "int main(int argc, char** argv) {\n"
        '    std::cout << answer() << (argc > 1 ? argv[1] : "") << std::endl;\n'
        "    return 0;\n}\n",
        encoding="utf-8",
    )
    config = CppConfig(flags=("-O0", "-Wall"), includes=("./include",))

    checked = check_source_file(source, cpp=config, base_dir=tmp_path)
    assert "-fsyntax-only" in checked
    assert not (tmp_path / f"native{executable_suffix()}").exists()

    result = compile_source_file(source, output_dir=tmp_path / "out", cpp=config, base_dir=tmp_path)
    assert result.output_path.exists()
    run = subprocess.run(
        [str(result.output_path), "!"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "42!"

    broken = tmp_path / "broken.cpp"
    broken.write_text("int main() { return missing_name; }\n", encoding="utf-8")
    with pytest.raises(HywpyError) as excinfo:
        check_source_file(broken, base_dir=tmp_path)
    assert excinfo.value.code == "E5001"
    assert "C++ 编译失败" in excinfo.value.message


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ is not available")
def test_gpp_checks_generated_pybind_source(tmp_path: Path) -> None:
    command = check_cpp_source("#include <pybind11/pybind11.h>\nint ok() { return 1; }\n")
    assert "-fsyntax-only" in command

    with pytest.raises(HywpyError) as excinfo:
        check_cpp_source("int broken() { return missing_name; }\n", base_dir=tmp_path)
    assert excinfo.value.code == "E5001"
    assert "missing_name" in excinfo.value.message


def test_native_commands_force_cpp_language_for_hywpy_inputs(tmp_path: Path) -> None:
    source = tmp_path / "main.hywpy"
    output = tmp_path / "main.exe"

    build = build_native_command(source, output, compiler="g++")
    check = syntax_check_command(source, compiler="g++")

    source_index = build.index(str(source))
    assert build[source_index - 2 : source_index] == ["-x", "c++"]
    assert build[source_index + 1 :] == ["-o", str(output)]
    assert check[-4:] == ["-x", "c++", "-fsyntax-only", str(source)]
