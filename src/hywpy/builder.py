"""High-level check and build orchestration for Python-host hywpy modules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hywpy.backends.cpp_backend import CompileResult, compile_extension
from hywpy.bridge.binding_gen import BindingResult, generate_bindings
from hywpy.codegen import GeneratedPython, dump_source_map, generate_python_entry
from hywpy.config import ProjectConfig
from hywpy.errors import HywpyError, SourceSpan
from hywpy.frontend.ast_nodes import EmbedBlock, Module
from hywpy.frontend.interpolation import interpolate_module
from hywpy.frontend.parser import parse_file


@dataclass(frozen=True)
class CheckResult:
    """Validated frontend/bridge/codegen state without writing build artifacts."""

    source_path: Path
    module: Module
    interpolated: Mapping[EmbedBlock, str]
    bindings: BindingResult
    generated: GeneratedPython


@dataclass(frozen=True)
class BuildResult:
    """Artifacts written to disk by :func:`build_module`."""

    source_path: Path
    output_dir: Path
    entry_path: Path
    source_map_path: Path
    check: CheckResult
    compiled: CompileResult | None


def check_module(source_path: str | Path) -> CheckResult:
    """Parse, validate and generate Python entry source without writing artifacts."""
    path = Path(source_path)
    module = parse_file(path, host="python")
    interpolated = interpolate_module(module)
    bindings = generate_bindings(module, block_codes=interpolated)
    generated = generate_python_entry(module, exported_names=bindings.exported_names)
    validate_python_entry(generated, source_path=path, source=module.source)
    return CheckResult(
        source_path=path,
        module=module,
        interpolated=interpolated,
        bindings=bindings,
        generated=generated,
    )


def build_module(
    source_path: str | Path,
    *,
    output_dir: str | Path,
    config: ProjectConfig | None = None,
) -> BuildResult:
    """Build a Python-host module: generate entry code and compile C++ if needed."""
    check = check_module(source_path)
    out_dir = Path(output_dir)
    compiled: CompileResult | None = None

    if check.bindings.cpp_source:
        base_dir = (
            config.root
            if config is not None and config.root is not None
            else Path(source_path).resolve().parent
        )
        compiled = compile_extension(
            check.bindings.cpp_source,
            module_name=check.bindings.module_name,
            output_dir=out_dir,
            cpp=config.cpp if config is not None else None,
            base_dir=base_dir,
        )
    else:
        out_dir.mkdir(parents=True, exist_ok=True)

    entry_path = out_dir / "main.py"
    source_map_path = out_dir / "main.py.map"
    entry_path.write_text(check.generated.source, encoding="utf-8", newline="\n")
    source_map_path.write_text(
        dump_source_map(check.generated, source_path=str(source_path)),
        encoding="utf-8",
        newline="\n",
    )
    return BuildResult(
        source_path=Path(source_path),
        output_dir=out_dir,
        entry_path=entry_path,
        source_map_path=source_map_path,
        check=check,
        compiled=compiled,
    )


def prepare_pure_python(source_path: str | Path) -> GeneratedPython:
    """Read a pure Python file and return its entry code with an identity map."""
    path = Path(source_path)
    source = read_python_source(path)
    generated = GeneratedPython(
        source=source,
        line_map=_identity_line_map(source),
        imported_names=(),
    )
    validate_python_entry(generated, source_path=path, source=source)
    return generated


def read_python_source(source_path: str | Path) -> str:
    """Read Python source with hywpy's ``E3001`` error semantics."""
    path = Path(source_path)
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise HywpyError(
            "E3001",
            f"源文件不存在: {path}",
            hint="请检查文件路径是否正确",
        ) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise HywpyError(
            "E3001",
            f"无法读取源文件 {path}: {exc}",
        ) from exc


def validate_python_entry(
    generated: GeneratedPython,
    *,
    source_path: str | Path,
    source: str,
) -> None:
    """Compile generated Python and map syntax errors back to the source file."""
    try:
        compile(generated.source, str(source_path), "exec")
    except SyntaxError as exc:
        generated_line = exc.lineno or 1
        original_line = generated.original_line(generated_line) or generated_line
        lines = source.splitlines()
        source_line = lines[original_line - 1] if 1 <= original_line <= len(lines) else None
        offset = exc.offset or 1
        length = 1
        if exc.end_offset is not None and exc.end_offset > offset:
            length = exc.end_offset - offset
        raise HywpyError(
            "E1002",
            f"Python 语法错误: {exc.msg}",
            hint="请检查 Python 代码的冒号、括号和缩进",
            span=SourceSpan(
                file=str(source_path),
                line=original_line,
                column=offset,
                length=length,
                source_line=source_line,
            ),
        ) from exc


def _identity_line_map(source: str) -> tuple[int, ...]:
    if not source:
        return ()
    line_count = source.count("\n") + (0 if source.endswith("\n") else 1)
    return tuple(range(1, line_count + 1))


__all__ = [
    "BuildResult",
    "CheckResult",
    "build_module",
    "check_module",
    "prepare_pure_python",
    "read_python_source",
    "validate_python_entry",
]
