"""C++ compiler backend for building generated pybind11 extensions."""

from __future__ import annotations

import shutil
import subprocess
import sys
import sysconfig
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pybind11

from hywpy.config import CppConfig
from hywpy.errors import HywpyError
from hywpy.toolchain import bundled_python_include_dir, ensure_bundled_toolchain

COMPILER_HINT = "请安装 g++ 并加入 PATH，或在 .hyproj 的 [cpp] compiler 中指定编译器路径"


@dataclass(frozen=True)
class CompileResult:
    """Artifacts and compiler invocation from a successful extension build."""

    module_name: str
    source_path: Path
    output_path: Path
    command: tuple[str, ...]


@dataclass(frozen=True)
class ExecutableResult:
    """Artifacts and compiler invocation from a successful executable build."""

    program_name: str
    source_path: Path
    output_path: Path
    command: tuple[str, ...]


def extension_suffix() -> str:
    """Return the platform extension suffix for compiled Python modules."""
    suffix = sysconfig.get_config_var("EXT_SUFFIX")
    if suffix:
        return str(suffix)
    return ".pyd" if sys.platform == "win32" else ".so"


def executable_suffix(platform_name: str | None = None) -> str:
    """Return the platform suffix for native executables."""
    current = sys.platform if platform_name is None else platform_name
    return ".exe" if current == "win32" else ""


def _include_flags(
    cpp_config: CppConfig,
    *,
    base: Path,
    pybind11_include: str | None,
    python_include: str | None,
) -> list[str]:
    include = pybind11.get_include() if pybind11_include is None else pybind11_include
    if python_include is not None:
        python_inc = python_include
    else:
        bundled_include = bundled_python_include_dir()
        python_inc = (
            str(bundled_include) if bundled_include is not None else sysconfig.get_path("include")
        )
    flags = ["-I", include, "-I", python_inc]
    for include_dir in cpp_config.includes:
        path = Path(include_dir)
        if not path.is_absolute():
            path = base / path
        flags.extend(["-I", str(path.resolve())])
    return flags


def _python_link_flags(platform_name: str, *, version: str | None = None) -> list[str]:
    version_text = (
        f"{sys.version_info.major}{sys.version_info.minor}" if version is None else version
    )
    flags: list[str] = []
    if platform_name == "win32":
        libs_dir = Path(sys.base_prefix) / "libs"
        if libs_dir.is_dir():
            flags.extend(["-L", str(libs_dir)])
    else:
        lib_dir = sysconfig.get_config_var("LIBDIR")
        if lib_dir and Path(str(lib_dir)).is_dir():
            flags.extend(["-L", str(lib_dir)])
    flags.append(f"-lpython{version_text}")
    return flags


def build_compile_command(
    source_path: Path | str,
    output_path: Path | str,
    *,
    compiler: str,
    cpp: CppConfig | None = None,
    base_dir: Path | str | None = None,
    pybind11_include: str | None = None,
    python_include: str | None = None,
    platform: str | None = None,
) -> list[str]:
    """Build the compiler command line for a pybind11 extension module."""
    cpp_config = cpp or CppConfig()
    platform_name = sys.platform if platform is None else platform
    base = Path(base_dir) if base_dir is not None else Path.cwd()

    command: list[str] = [compiler, "-shared"]
    if platform_name != "win32":
        command.append("-fPIC")
        if platform_name == "darwin":
            command.extend(["-undefined", "dynamic_lookup"])
    command.append(f"-std={cpp_config.standard}")
    command.extend(cpp_config.flags)
    command.extend(
        _include_flags(
            cpp_config,
            base=base,
            pybind11_include=pybind11_include,
            python_include=python_include,
        )
    )
    if platform_name == "win32":
        command.append("-static")
    command.extend([str(source_path), "-o", str(output_path)])
    if platform_name == "win32":
        command.extend(_python_link_flags(platform_name))
    return command


def build_executable_command(
    source_path: Path | str,
    output_path: Path | str,
    *,
    compiler: str,
    cpp: CppConfig | None = None,
    base_dir: Path | str | None = None,
    pybind11_include: str | None = None,
    python_include: str | None = None,
    platform: str | None = None,
) -> list[str]:
    """Build the compiler command line for an executable embedding Python."""
    cpp_config = cpp or CppConfig()
    platform_name = sys.platform if platform is None else platform
    base = Path(base_dir) if base_dir is not None else Path.cwd()

    command: list[str] = [compiler, f"-std={cpp_config.standard}"]
    command.extend(cpp_config.flags)
    command.extend(
        _include_flags(
            cpp_config,
            base=base,
            pybind11_include=pybind11_include,
            python_include=python_include,
        )
    )
    if platform_name == "win32":
        command.append("-static")
    command.extend([str(source_path), "-o", str(output_path)])
    command.extend(_python_link_flags(platform_name))
    return command


def _pure_include_flags(cpp_config: CppConfig, *, base: Path) -> list[str]:
    flags: list[str] = []
    for include_dir in cpp_config.includes:
        path = Path(include_dir)
        if not path.is_absolute():
            path = base / path
        flags.extend(["-I", str(path.resolve())])
    return flags


def build_native_command(
    source_path: Path | str,
    output_path: Path | str,
    *,
    compiler: str,
    cpp: CppConfig | None = None,
    base_dir: Path | str | None = None,
    platform: str | None = None,
) -> list[str]:
    """Build the compiler command line for a pure C++ program."""
    cpp_config = cpp or CppConfig()
    platform_name = sys.platform if platform is None else platform
    base = Path(base_dir) if base_dir is not None else Path.cwd()

    command: list[str] = [compiler, f"-std={cpp_config.standard}"]
    command.extend(cpp_config.flags)
    command.extend(_pure_include_flags(cpp_config, base=base))
    if platform_name == "win32":
        command.append("-static")
    command.extend(["-x", "c++", str(source_path), "-o", str(output_path)])
    return command


def syntax_check_command(
    source_path: Path | str,
    *,
    compiler: str,
    cpp: CppConfig | None = None,
    base_dir: Path | str | None = None,
) -> list[str]:
    """Build the compiler command line for a pure C++ syntax check."""
    cpp_config = cpp or CppConfig()
    base = Path(base_dir) if base_dir is not None else Path.cwd()
    command: list[str] = [compiler, f"-std={cpp_config.standard}"]
    command.extend(cpp_config.flags)
    command.extend(_pure_include_flags(cpp_config, base=base))
    command.extend(["-x", "c++", "-fsyntax-only", str(source_path)])
    return command


def check_cpp_source(
    cpp_source: str,
    *,
    cpp: CppConfig | None = None,
    base_dir: Path | str | None = None,
    platform: str | None = None,
) -> tuple[str, ...]:
    """Syntax-check generated pybind11 C++ source without keeping artifacts."""
    cpp_config = cpp or CppConfig()
    platform_name = sys.platform if platform is None else platform
    base = Path(base_dir) if base_dir is not None else Path.cwd()
    compiler = _require_compiler(cpp_config)
    with tempfile.TemporaryDirectory(prefix="hywpy-check-") as temp_dir:
        source_path = Path(temp_dir) / "generated.cpp"
        source_path.write_text(cpp_source, encoding="utf-8")
        command: list[str] = [compiler, f"-std={cpp_config.standard}"]
        command.extend(cpp_config.flags)
        command.extend(
            _include_flags(cpp_config, base=base, pybind11_include=None, python_include=None)
        )
        if platform_name == "win32":
            command.append("-static")
        command.extend(["-fsyntax-only", str(source_path)])
        _run_compiler(
            command,
            compiler_name=cpp_config.compiler,
            source_path=source_path,
        )
    return tuple(command)


def _require_compiler(cpp_config: CppConfig) -> str:
    ensure_bundled_toolchain()
    compiler = shutil.which(cpp_config.compiler)
    if compiler is None:
        raise HywpyError(
            "E5002",
            f"找不到 C++ 编译器: {cpp_config.compiler}",
            hint=COMPILER_HINT,
        )
    return compiler


def _run_compiler(
    command: list[str],
    *,
    compiler_name: str,
    source_path: Path,
    output_path: Path | None = None,
) -> None:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise HywpyError(
            "E5002",
            f"无法启动 C++ 编译器 '{compiler_name}': {exc}",
            hint=COMPILER_HINT,
        ) from exc

    if completed.returncode != 0:
        details = (completed.stderr or "").strip() or (completed.stdout or "").strip()
        message = f"C++ 编译失败（退出码 {completed.returncode}）"
        if details:
            message = f"{message}\n{details}"
        raise HywpyError(
            "E5001",
            message,
            hint=f"请根据编译器输出修复 C++ 代码；生成的源码位于 {source_path}",
        )
    if output_path is not None and not output_path.exists():
        raise HywpyError(
            "E5001",
            f"C++ 编译未生成目标文件: {output_path}",
            hint=f"请检查编译器命令: {' '.join(command)}",
        )


def compile_source_file(
    source_path: Path | str,
    *,
    output_dir: Path | str,
    program_name: str | None = None,
    cpp: CppConfig | None = None,
    base_dir: Path | str | None = None,
) -> ExecutableResult:
    """Compile an existing pure C++ source file into a native executable."""
    cpp_config = cpp or CppConfig()
    source = Path(source_path).resolve()
    out_dir = Path(output_dir)
    base = Path(base_dir) if base_dir is not None else Path.cwd()
    name = program_name or source.stem or "hywpy_program"

    compiler = _require_compiler(cpp_config)
    out_dir.mkdir(parents=True, exist_ok=True)
    output_path = (out_dir / f"{name}{executable_suffix()}").resolve()

    command = build_native_command(
        source,
        output_path,
        compiler=compiler,
        cpp=cpp_config,
        base_dir=base,
    )
    _run_compiler(
        command,
        compiler_name=cpp_config.compiler,
        source_path=source,
        output_path=output_path,
    )
    return ExecutableResult(
        program_name=name,
        source_path=source,
        output_path=output_path,
        command=tuple(command),
    )


def check_source_file(
    source_path: Path | str,
    *,
    cpp: CppConfig | None = None,
    base_dir: Path | str | None = None,
) -> tuple[str, ...]:
    """Syntax-check an existing pure C++ source file without writing artifacts."""
    cpp_config = cpp or CppConfig()
    source = Path(source_path).resolve()
    base = Path(base_dir) if base_dir is not None else Path.cwd()
    compiler = _require_compiler(cpp_config)
    command = syntax_check_command(
        source,
        compiler=compiler,
        cpp=cpp_config,
        base_dir=base,
    )
    _run_compiler(
        command,
        compiler_name=cpp_config.compiler,
        source_path=source,
    )
    return tuple(command)


def compile_extension(
    cpp_source: str,
    *,
    module_name: str,
    output_dir: Path | str,
    cpp: CppConfig | None = None,
    base_dir: Path | str | None = None,
) -> CompileResult:
    """Write ``cpp_source`` and compile it into an importable extension module."""
    cpp_config = cpp or CppConfig()
    out_dir = Path(output_dir)
    base = Path(base_dir) if base_dir is not None else Path.cwd()

    compiler = _require_compiler(cpp_config)
    out_dir.mkdir(parents=True, exist_ok=True)
    source_path = (out_dir / f"{module_name}.cpp").resolve()
    output_path = (out_dir / f"{module_name}{extension_suffix()}").resolve()
    source_path.write_text(cpp_source, encoding="utf-8")

    command = build_compile_command(
        source_path,
        output_path,
        compiler=compiler,
        cpp=cpp_config,
        base_dir=base,
    )
    _run_compiler(
        command,
        compiler_name=cpp_config.compiler,
        source_path=source_path,
        output_path=output_path,
    )
    return CompileResult(
        module_name=module_name,
        source_path=source_path,
        output_path=output_path,
        command=tuple(command),
    )


def compile_executable(
    cpp_source: str,
    *,
    program_name: str,
    output_dir: Path | str,
    cpp: CppConfig | None = None,
    base_dir: Path | str | None = None,
) -> ExecutableResult:
    """Write ``cpp_source`` and compile it into a native executable."""
    cpp_config = cpp or CppConfig()
    out_dir = Path(output_dir)
    base = Path(base_dir) if base_dir is not None else Path.cwd()

    compiler = _require_compiler(cpp_config)
    out_dir.mkdir(parents=True, exist_ok=True)
    source_path = (out_dir / f"{program_name}.cpp").resolve()
    output_path = (out_dir / f"{program_name}{executable_suffix()}").resolve()
    source_path.write_text(cpp_source, encoding="utf-8")

    command = build_executable_command(
        source_path,
        output_path,
        compiler=compiler,
        cpp=cpp_config,
        base_dir=base,
    )
    _run_compiler(
        command,
        compiler_name=cpp_config.compiler,
        source_path=source_path,
        output_path=output_path,
    )
    return ExecutableResult(
        program_name=program_name,
        source_path=source_path,
        output_path=output_path,
        command=tuple(command),
    )


__all__ = [
    "COMPILER_HINT",
    "CompileResult",
    "ExecutableResult",
    "build_compile_command",
    "build_executable_command",
    "build_native_command",
    "check_cpp_source",
    "check_source_file",
    "compile_executable",
    "compile_extension",
    "compile_source_file",
    "executable_suffix",
    "extension_suffix",
    "syntax_check_command",
]
