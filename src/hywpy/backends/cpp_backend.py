"""C++ compiler backend for building generated pybind11 extensions."""

from __future__ import annotations

import shutil
import subprocess
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path

import pybind11

from hywpy.config import CppConfig
from hywpy.errors import HywpyError

COMPILER_HINT = "请安装 g++ 并加入 PATH，或在 .hyproj 的 [cpp] compiler 中指定编译器路径"


@dataclass(frozen=True)
class CompileResult:
    """Artifacts and compiler invocation from a successful build."""

    module_name: str
    source_path: Path
    output_path: Path
    command: tuple[str, ...]


def extension_suffix() -> str:
    """Return the platform extension suffix for compiled Python modules."""
    suffix = sysconfig.get_config_var("EXT_SUFFIX")
    if suffix:
        return str(suffix)
    return ".pyd" if sys.platform == "win32" else ".so"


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
    include = pybind11.get_include() if pybind11_include is None else pybind11_include
    python_inc = sysconfig.get_path("include") if python_include is None else python_include
    base = Path(base_dir) if base_dir is not None else Path.cwd()

    command: list[str] = [compiler, "-shared"]
    if platform_name != "win32":
        command.append("-fPIC")
        if platform_name == "darwin":
            command.extend(["-undefined", "dynamic_lookup"])
    command.append(f"-std={cpp_config.standard}")
    command.extend(cpp_config.flags)
    command.extend(["-I", include, "-I", python_inc])
    for include_dir in cpp_config.includes:
        path = Path(include_dir)
        if not path.is_absolute():
            path = base / path
        command.extend(["-I", str(path.resolve())])
    if platform_name == "win32":
        command.append("-static")
    command.extend([str(source_path), "-o", str(output_path)])
    if platform_name == "win32":
        libs_dir = Path(sys.base_prefix) / "libs"
        if libs_dir.is_dir():
            command.extend(["-L", str(libs_dir)])
        version = f"{sys.version_info.major}{sys.version_info.minor}"
        command.append(f"-lpython{version}")
    return command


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

    compiler = shutil.which(cpp_config.compiler)
    if compiler is None:
        raise HywpyError(
            "E5002",
            f"找不到 C++ 编译器: {cpp_config.compiler}",
            hint=COMPILER_HINT,
        )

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
            f"无法启动 C++ 编译器 '{cpp_config.compiler}': {exc}",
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
    if not output_path.exists():
        raise HywpyError(
            "E5001",
            f"C++ 编译未生成目标文件: {output_path}",
            hint=f"请检查编译器命令: {' '.join(command)}",
        )

    return CompileResult(
        module_name=module_name,
        source_path=source_path,
        output_path=output_path,
        command=tuple(command),
    )


__all__ = [
    "COMPILER_HINT",
    "CompileResult",
    "build_compile_command",
    "compile_extension",
    "extension_suffix",
]
