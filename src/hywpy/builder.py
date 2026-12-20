"""High-level check and build orchestration for Python-host hywpy modules."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hywpy import __version__
from hywpy.backends.cpp_backend import (
    CompileResult,
    ExecutableResult,
    check_cpp_source,
    check_source_file,
    compile_executable,
    compile_extension,
    compile_source_file,
)
from hywpy.bridge.binding_gen import BindingResult, generate_bindings
from hywpy.bridge.embed_gen import EmbedResult, generate_embedded_executable
from hywpy.bridge.script_embed_gen import generate_script_executable
from hywpy.cache import compute_cache_key, restore_build, store_build
from hywpy.codegen import GeneratedPython, dump_source_map, generate_python_entry
from hywpy.config import ProjectConfig
from hywpy.errors import HywpyError, SourceSpan
from hywpy.frontend.ast_nodes import EmbedBlock, Module
from hywpy.frontend.cpp_transpile import transpile_cpp_host
from hywpy.frontend.inline_python import InlinePythonFunction
from hywpy.frontend.interpolation import interpolate_module
from hywpy.frontend.parser import parse_file
from hywpy.runtime_bundle import stage_python_runtime

ENTRY_FILENAME = "main.py"
SOURCE_MAP_FILENAME = "main.py.map"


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
    generated: GeneratedPython
    exported_names: tuple[str, ...]
    extension_path: Path | None
    compiled: CompileResult | None
    cache_hit: bool
    cache_key: str | None
    check: CheckResult | None = None


@dataclass(frozen=True)
class CppCheckResult:
    """Validated C++-host frontend/embed state without writing artifacts."""

    source_path: Path
    module: Module
    interpolated: Mapping[EmbedBlock, str]
    embed: EmbedResult


@dataclass(frozen=True)
class CppBuildResult:
    """Artifacts written to disk by :func:`build_cpp_executable`."""

    source_path: Path
    output_dir: Path
    executable_path: Path
    cpp_source_path: Path
    embedded_script: str
    compiled: ExecutableResult | None
    cache_hit: bool
    cache_key: str | None
    check: CppCheckResult | None = None


@dataclass(frozen=True)
class CppTranspileCheckResult:
    """Validated C++-host module transpiled into Python source."""

    source_path: Path
    module: Module
    interpolated: Mapping[EmbedBlock, str]
    generated: GeneratedPython


@dataclass(frozen=True)
class CppTranspileBuildResult:
    """Artifacts written to disk by :func:`build_cpp_transpiled`."""

    source_path: Path
    output_dir: Path
    entry_path: Path
    source_map_path: Path
    generated: GeneratedPython
    cache_hit: bool
    cache_key: str | None
    check: CppTranspileCheckResult | None = None


@dataclass(frozen=True)
class CppCompileResult:
    """Executable compiled from a C++-host module transpiled to Python."""

    source_path: Path
    output_dir: Path
    executable_path: Path
    cpp_source_path: Path
    generated: GeneratedPython
    compiled: ExecutableResult | None
    cache_hit: bool
    cache_key: str | None
    check: CppTranspileCheckResult | None = None


@dataclass(frozen=True)
class NativeCheckResult:
    """Validated pure C++ source without writing artifacts."""

    source_path: Path
    command: tuple[str, ...]


@dataclass(frozen=True)
class NativeBuildResult:
    """Artifacts written to disk by :func:`build_native_cpp`."""

    source_path: Path
    output_dir: Path
    executable_path: Path
    compiled: ExecutableResult | None
    cache_hit: bool
    cache_key: str | None
    check: NativeCheckResult | None = None


def check_cpp_host(
    source_path: str | Path,
    *,
    config: ProjectConfig | None = None,
    verify_cpp: bool = False,
) -> CppCheckResult:
    """Parse, interpolate and validate a C++-host module's embedded Python."""
    path = Path(source_path)
    module = parse_file(path, host="cpp")
    interpolated = interpolate_module(module)
    embed = generate_embedded_executable(module, block_codes=interpolated)
    _validate_embedded_python(module, interpolated)
    _validate_inline_python(module, embed.inline_functions)
    if verify_cpp:
        base_dir = (
            config.root if config is not None and config.root is not None else path.resolve().parent
        )
        check_cpp_source(
            embed.cpp_source,
            cpp=config.cpp if config is not None else None,
            base_dir=base_dir,
        )
    return CppCheckResult(
        source_path=path,
        module=module,
        interpolated=interpolated,
        embed=embed,
    )


def build_cpp_executable(
    source_path: str | Path,
    *,
    output_dir: str | Path,
    config: ProjectConfig | None = None,
    cache_dir: str | Path | None = None,
) -> CppBuildResult:
    """Compile a C++-host module into an executable embedding Python blocks."""
    path = Path(source_path)
    out_dir = Path(output_dir)
    source_bytes = _read_source_bytes(path)
    base_dir = (
        config.root if config is not None and config.root is not None else path.resolve().parent
    )
    program_name = path.stem or "hywpy_program"
    cache_key: str | None = None
    if cache_dir is not None:
        cache_root = Path(cache_dir)
        cache_key = compute_cache_key(
            source_path=path,
            source_bytes=source_bytes,
            config=config,
            base_dir=base_dir,
            module_name=program_name,
            host="cpp",
        )
        cached = _restore_cached_cpp_build(cache_root, cache_key, out_dir, path, program_name)
        if cached is not None:
            return cached

    check = check_cpp_host(path)
    compiled = compile_executable(
        check.embed.cpp_source,
        program_name=program_name,
        output_dir=out_dir,
        cpp=config.cpp if config is not None else None,
        base_dir=base_dir,
    )
    result = CppBuildResult(
        source_path=path,
        output_dir=out_dir,
        executable_path=compiled.output_path,
        cpp_source_path=compiled.source_path,
        embedded_script=check.embed.embedded_script,
        compiled=compiled,
        cache_hit=False,
        cache_key=cache_key,
        check=check,
    )
    if cache_dir is not None and cache_key is not None:
        _store_cached_cpp_build(Path(cache_dir), cache_key, result)
    return result


def check_cpp_transpiled(source_path: str | Path) -> CppTranspileCheckResult:
    """Parse a C++-host module, transpile it to Python and validate the result."""
    path = Path(source_path)
    module = parse_file(path, host="cpp")
    interpolated = interpolate_module(module)
    generated = transpile_cpp_host(module, block_codes=interpolated)
    validate_python_entry(
        generated,
        source_path=path,
        source=module.source,
        hint="请检查 C++ 宿主代码转译为 Python 后的语法，或使用了不支持的 C++ 写法",
    )
    return CppTranspileCheckResult(
        source_path=path,
        module=module,
        interpolated=interpolated,
        generated=generated,
    )


def build_cpp_transpiled(
    source_path: str | Path,
    *,
    output_dir: str | Path,
    config: ProjectConfig | None = None,
    cache_dir: str | Path | None = None,
) -> CppTranspileBuildResult:
    """Transpile a C++-host module to ``main.py`` (+ source map) and cache it."""
    path = Path(source_path)
    out_dir = Path(output_dir)
    source_bytes = _read_source_bytes(path)
    base_dir = (
        config.root if config is not None and config.root is not None else path.resolve().parent
    )
    cache_key: str | None = None
    if cache_dir is not None:
        cache_root = Path(cache_dir)
        cache_key = compute_cache_key(
            source_path=path,
            source_bytes=source_bytes,
            config=config,
            base_dir=base_dir,
            module_name="main",
            host="cpp-transpile",
        )
        cached = _restore_cached_transpiled_build(cache_root, cache_key, out_dir, path)
        if cached is not None:
            return cached

    check = check_cpp_transpiled(path)
    entry_path = out_dir / ENTRY_FILENAME
    source_map_path = out_dir / SOURCE_MAP_FILENAME
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        entry_path.write_text(check.generated.source, encoding="utf-8", newline="\n")
        source_map_path.write_text(
            dump_source_map(check.generated, source_path=str(path)),
            encoding="utf-8",
            newline="\n",
        )
    except OSError as exc:
        raise HywpyError("E3005", f"无法写入构建产物到 {out_dir}: {exc}") from exc
    result = CppTranspileBuildResult(
        source_path=path,
        output_dir=out_dir,
        entry_path=entry_path,
        source_map_path=source_map_path,
        generated=check.generated,
        cache_hit=False,
        cache_key=cache_key,
        check=check,
    )
    if cache_dir is not None and cache_key is not None:
        _store_cached_transpiled_build(Path(cache_dir), cache_key, result)
    return result


def compile_cpp_transpiled(
    source_path: str | Path,
    *,
    output_dir: str | Path,
    config: ProjectConfig | None = None,
    cache_dir: str | Path | None = None,
) -> CppCompileResult:
    """Compile a transpiled C++-host module into a C++ executable.

    The generated executable embeds CPython and runs the transpiled Python
    script, so its behavior matches :func:`build_cpp_transpiled` while being
    launched as a native ``.exe``.
    """
    path = Path(source_path)
    out_dir = Path(output_dir)
    source_bytes = _read_source_bytes(path)
    base_dir = (
        config.root if config is not None and config.root is not None else path.resolve().parent
    )
    program_name = path.stem or "hywpy_program"
    cache_key: str | None = None
    if cache_dir is not None:
        cache_root = Path(cache_dir)
        cache_key = compute_cache_key(
            source_path=path,
            source_bytes=source_bytes,
            config=config,
            base_dir=base_dir,
            module_name=program_name,
            host="cpp-compile",
        )
        cached = _restore_cached_cpp_compile(
            cache_root,
            cache_key,
            out_dir,
            path,
            program_name,
        )
        if cached is not None:
            stage_python_runtime(out_dir)
            return cached

    check = check_cpp_transpiled(path)
    embed = generate_script_executable(check.generated.source)
    compiled = compile_executable(
        embed.cpp_source,
        program_name=program_name,
        output_dir=out_dir,
        cpp=config.cpp if config is not None else None,
        base_dir=base_dir,
    )
    result = CppCompileResult(
        source_path=path,
        output_dir=out_dir,
        executable_path=compiled.output_path,
        cpp_source_path=compiled.source_path,
        generated=check.generated,
        compiled=compiled,
        cache_hit=False,
        cache_key=cache_key,
        check=check,
    )
    if cache_dir is not None and cache_key is not None:
        _store_cached_cpp_compile(Path(cache_dir), cache_key, result)
    stage_python_runtime(out_dir)
    return result


def check_native_cpp(
    source_path: str | Path,
    *,
    config: ProjectConfig | None = None,
) -> NativeCheckResult:
    """Syntax-check a pure C++ source file through the configured compiler."""
    path = Path(source_path)
    _read_source_bytes(path)
    base_dir = (
        config.root if config is not None and config.root is not None else path.resolve().parent
    )
    command = check_source_file(
        path,
        cpp=config.cpp if config is not None else None,
        base_dir=base_dir,
    )
    return NativeCheckResult(source_path=path, command=command)


def build_native_cpp(
    source_path: str | Path,
    *,
    output_dir: str | Path,
    config: ProjectConfig | None = None,
    cache_dir: str | Path | None = None,
) -> NativeBuildResult:
    """Compile a pure C++ source file into a native executable."""
    path = Path(source_path)
    out_dir = Path(output_dir)
    source_bytes = _read_source_bytes(path)
    base_dir = (
        config.root if config is not None and config.root is not None else path.resolve().parent
    )
    program_name = path.stem or "hywpy_program"
    cache_key: str | None = None
    if cache_dir is not None:
        cache_root = Path(cache_dir)
        cache_key = compute_cache_key(
            source_path=path,
            source_bytes=source_bytes,
            config=config,
            base_dir=base_dir,
            module_name=program_name,
            host="cpp-native",
        )
        cached = _restore_cached_native_build(cache_root, cache_key, out_dir, path)
        if cached is not None:
            return cached

    compiled = compile_source_file(
        path,
        output_dir=out_dir,
        program_name=program_name,
        cpp=config.cpp if config is not None else None,
        base_dir=base_dir,
    )
    result = NativeBuildResult(
        source_path=path,
        output_dir=out_dir,
        executable_path=compiled.output_path,
        compiled=compiled,
        cache_hit=False,
        cache_key=cache_key,
        check=None,
    )
    if cache_dir is not None and cache_key is not None:
        _store_cached_native_build(Path(cache_dir), cache_key, result)
    return result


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
    cache_dir: str | Path | None = None,
) -> BuildResult:
    """Build a Python-host module: generate entry code and compile C++ if needed.

    When ``cache_dir`` is given, artifacts are looked up by a content hash of
    the source and effective configuration; a hit restores them without
    invoking the C++ compiler.
    """
    path = Path(source_path)
    out_dir = Path(output_dir)
    source_bytes = _read_source_bytes(path)
    base_dir = (
        config.root if config is not None and config.root is not None else path.resolve().parent
    )
    cache_key: str | None = None
    if cache_dir is not None:
        cache_root = Path(cache_dir)
        cache_key = compute_cache_key(
            source_path=path,
            source_bytes=source_bytes,
            config=config,
            base_dir=base_dir,
        )
        cached = _restore_cached_build(cache_root, cache_key, out_dir, path)
        if cached is not None:
            return cached

    check = check_module(path)
    compiled: CompileResult | None = None
    if check.bindings.cpp_source:
        compiled = compile_extension(
            check.bindings.cpp_source,
            module_name=check.bindings.module_name,
            output_dir=out_dir,
            cpp=config.cpp if config is not None else None,
            base_dir=base_dir,
        )
    else:
        out_dir.mkdir(parents=True, exist_ok=True)

    entry_path = out_dir / ENTRY_FILENAME
    source_map_path = out_dir / SOURCE_MAP_FILENAME
    entry_path.write_text(check.generated.source, encoding="utf-8", newline="\n")
    source_map_path.write_text(
        dump_source_map(check.generated, source_path=str(source_path)),
        encoding="utf-8",
        newline="\n",
    )
    result = BuildResult(
        source_path=path,
        output_dir=out_dir,
        entry_path=entry_path,
        source_map_path=source_map_path,
        generated=check.generated,
        exported_names=check.bindings.exported_names,
        extension_path=compiled.output_path if compiled is not None else None,
        compiled=compiled,
        cache_hit=False,
        cache_key=cache_key,
        check=check,
    )
    if cache_dir is not None and cache_key is not None:
        _store_cached_build(Path(cache_dir), cache_key, result)
    return result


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
    hint: str | None = None,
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
            hint=hint or "请检查 Python 代码的冒号、括号和缩进",
            span=SourceSpan(
                file=str(source_path),
                line=original_line,
                column=offset,
                length=length,
                source_line=source_line,
            ),
        ) from exc


def _read_source_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError as exc:
        raise HywpyError(
            "E3001",
            f"源文件不存在: {path}",
            hint="请检查文件路径是否正确",
        ) from exc
    except OSError as exc:
        raise HywpyError(
            "E3001",
            f"无法读取源文件 {path}: {exc}",
        ) from exc


def _store_cached_build(cache_root: Path, key: str, result: BuildResult) -> None:
    files: dict[str, Path] = {
        ENTRY_FILENAME: result.entry_path,
        SOURCE_MAP_FILENAME: result.source_map_path,
    }
    extension_name: str | None = None
    if result.compiled is not None:
        files[result.compiled.source_path.name] = result.compiled.source_path
        files[result.compiled.output_path.name] = result.compiled.output_path
        extension_name = result.compiled.output_path.name
    manifest: dict[str, object] = {
        "hywpy": __version__,
        "module_name": result.check.bindings.module_name if result.check else "",
        "exported_names": list(result.exported_names),
        "imported_names": list(result.generated.imported_names),
        "extension": extension_name,
    }
    store_build(cache_root, key, files=files, manifest=manifest)


def _restore_cached_build(
    cache_root: Path,
    key: str,
    out_dir: Path,
    source_path: Path,
) -> BuildResult | None:
    manifest = restore_build(cache_root, key, out_dir)
    if manifest is None:
        return None
    try:
        entry_path = out_dir / ENTRY_FILENAME
        source_map_path = out_dir / SOURCE_MAP_FILENAME
        source = entry_path.read_text(encoding="utf-8")
        map_payload = json.loads(source_map_path.read_text(encoding="utf-8"))
        line_map = tuple(int(item) for item in map_payload["lines"])
        exported_names = tuple(str(item) for item in manifest["exported_names"])
        imported_names = tuple(str(item) for item in manifest["imported_names"])
        extension_name = manifest.get("extension")
        extension_path: Path | None = None
        if isinstance(extension_name, str) and extension_name:
            extension_path = out_dir / extension_name
            if not extension_path.is_file():
                return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None

    generated = GeneratedPython(
        source=source,
        line_map=line_map,
        imported_names=imported_names,
    )
    return BuildResult(
        source_path=source_path,
        output_dir=out_dir,
        entry_path=entry_path,
        source_map_path=source_map_path,
        generated=generated,
        exported_names=exported_names,
        extension_path=extension_path,
        compiled=None,
        cache_hit=True,
        cache_key=key,
        check=None,
    )


def _identity_line_map(source: str) -> tuple[int, ...]:
    if not source:
        return ()
    line_count = source.count("\n") + (0 if source.endswith("\n") else 1)
    return tuple(range(1, line_count + 1))


def _validate_embedded_python(module: Module, block_codes: Mapping[EmbedBlock, str]) -> None:
    """Compile embedded Python blocks and map syntax errors to original lines."""
    for block in module.blocks_for("python"):
        code = block_codes.get(block, block.code)
        try:
            compile(code, module.source_path, "exec")
        except SyntaxError as exc:
            relative_line = exc.lineno or 1
            original_line = block.code_line + relative_line - 1
            offset = exc.offset or 1
            column = block.code_column + offset - 1 if relative_line == 1 else offset
            length = 1
            if (
                exc.end_lineno == relative_line
                and exc.end_offset is not None
                and exc.end_offset > offset
            ):
                length = exc.end_offset - offset
            raise HywpyError(
                "E1002",
                f"Python 语法错误: {exc.msg}",
                hint="请检查嵌入的 Python 代码的冒号、括号和缩进",
                span=SourceSpan(
                    file=module.source_path,
                    line=original_line,
                    column=column,
                    length=length,
                    source_line=module.source_line(original_line),
                ),
            ) from exc


def _validate_inline_python(
    module: Module,
    functions: tuple[InlinePythonFunction, ...],
) -> None:
    """Compile inline Python ``def`` blocks and map errors to original lines."""
    for function in functions:
        try:
            compile(function.code, module.source_path, "exec")
        except SyntaxError as exc:
            relative_line = exc.lineno or 1
            original_line = function.line + relative_line - 1
            offset = exc.offset or 1
            column = function.indent_width + offset
            length = 1
            if (
                exc.end_lineno == relative_line
                and exc.end_offset is not None
                and exc.end_offset > offset
            ):
                length = exc.end_offset - offset
            raise HywpyError(
                "E1002",
                f"Python 语法错误: {exc.msg}",
                hint="请检查内联 Python def 的冒号、缩进和语法",
                span=SourceSpan(
                    file=module.source_path,
                    line=original_line,
                    column=column,
                    length=length,
                    source_line=module.source_line(original_line),
                ),
            ) from exc


def _store_cached_transpiled_build(
    cache_root: Path,
    key: str,
    result: CppTranspileBuildResult,
) -> None:
    store_build(
        cache_root,
        key,
        files={
            ENTRY_FILENAME: result.entry_path,
            SOURCE_MAP_FILENAME: result.source_map_path,
        },
        manifest={"hywpy": __version__, "host": "cpp-transpile"},
    )


def _restore_cached_transpiled_build(
    cache_root: Path,
    key: str,
    out_dir: Path,
    source_path: Path,
) -> CppTranspileBuildResult | None:
    manifest = restore_build(cache_root, key, out_dir)
    if manifest is None or manifest.get("host") != "cpp-transpile":
        return None
    try:
        entry_path = out_dir / ENTRY_FILENAME
        source_map_path = out_dir / SOURCE_MAP_FILENAME
        source = entry_path.read_text(encoding="utf-8")
        payload = json.loads(source_map_path.read_text(encoding="utf-8"))
        line_map = tuple(int(item) for item in payload["lines"])
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
    return CppTranspileBuildResult(
        source_path=source_path,
        output_dir=out_dir,
        entry_path=entry_path,
        source_map_path=source_map_path,
        generated=GeneratedPython(source=source, line_map=line_map, imported_names=()),
        cache_hit=True,
        cache_key=key,
        check=None,
    )


def _store_cached_cpp_build(cache_root: Path, key: str, result: CppBuildResult) -> None:
    files: dict[str, Path] = {
        result.cpp_source_path.name: result.cpp_source_path,
        result.executable_path.name: result.executable_path,
    }
    manifest: dict[str, object] = {
        "hywpy": __version__,
        "host": "cpp",
        "executable": result.executable_path.name,
        "embedded_script": result.embedded_script,
    }
    store_build(cache_root, key, files=files, manifest=manifest)


def _restore_cached_cpp_build(
    cache_root: Path,
    key: str,
    out_dir: Path,
    source_path: Path,
    program_name: str,
) -> CppBuildResult | None:
    manifest = restore_build(cache_root, key, out_dir)
    if manifest is None:
        return None
    executable_name = manifest.get("executable")
    embedded_script = manifest.get("embedded_script")
    if (
        not isinstance(executable_name, str)
        or not executable_name
        or not isinstance(embedded_script, str)
    ):
        return None
    executable_path = out_dir / executable_name
    if not executable_path.is_file():
        return None
    return CppBuildResult(
        source_path=source_path,
        output_dir=out_dir,
        executable_path=executable_path,
        cpp_source_path=out_dir / f"{program_name}.cpp",
        embedded_script=embedded_script,
        compiled=None,
        cache_hit=True,
        cache_key=key,
        check=None,
    )


def _store_cached_cpp_compile(
    cache_root: Path,
    key: str,
    result: CppCompileResult,
) -> None:
    store_build(
        cache_root,
        key,
        files={
            result.cpp_source_path.name: result.cpp_source_path,
            result.executable_path.name: result.executable_path,
        },
        manifest={
            "hywpy": __version__,
            "host": "cpp-compile",
            "executable": result.executable_path.name,
            "source": result.generated.source,
            "lines": list(result.generated.line_map),
        },
    )


def _restore_cached_cpp_compile(
    cache_root: Path,
    key: str,
    out_dir: Path,
    source_path: Path,
    program_name: str,
) -> CppCompileResult | None:
    manifest = restore_build(cache_root, key, out_dir)
    if manifest is None or manifest.get("host") != "cpp-compile":
        return None
    executable_name = manifest.get("executable")
    source = manifest.get("source")
    lines = manifest.get("lines")
    if (
        not isinstance(executable_name, str)
        or not executable_name
        or not isinstance(source, str)
        or not isinstance(lines, list)
    ):
        return None
    try:
        line_map = tuple(int(item) for item in lines)
    except (TypeError, ValueError):
        return None
    executable_path = out_dir / executable_name
    cpp_source_path = out_dir / f"{program_name}.cpp"
    if not executable_path.is_file() or not cpp_source_path.is_file():
        return None
    return CppCompileResult(
        source_path=source_path,
        output_dir=out_dir,
        executable_path=executable_path,
        cpp_source_path=cpp_source_path,
        generated=GeneratedPython(source=source, line_map=line_map, imported_names=()),
        compiled=None,
        cache_hit=True,
        cache_key=key,
        check=None,
    )


def _store_cached_native_build(cache_root: Path, key: str, result: NativeBuildResult) -> None:
    store_build(
        cache_root,
        key,
        files={result.executable_path.name: result.executable_path},
        manifest={
            "hywpy": __version__,
            "host": "cpp-native",
            "executable": result.executable_path.name,
        },
    )


def _restore_cached_native_build(
    cache_root: Path,
    key: str,
    out_dir: Path,
    source_path: Path,
) -> NativeBuildResult | None:
    manifest = restore_build(cache_root, key, out_dir)
    if manifest is None:
        return None
    executable_name = manifest.get("executable")
    if not isinstance(executable_name, str) or not executable_name:
        return None
    executable_path = out_dir / executable_name
    if not executable_path.is_file():
        return None
    return NativeBuildResult(
        source_path=source_path,
        output_dir=out_dir,
        executable_path=executable_path,
        compiled=None,
        cache_hit=True,
        cache_key=key,
        check=None,
    )


__all__ = [
    "ENTRY_FILENAME",
    "SOURCE_MAP_FILENAME",
    "BuildResult",
    "CheckResult",
    "CppBuildResult",
    "CppCheckResult",
    "CppCompileResult",
    "CppTranspileBuildResult",
    "CppTranspileCheckResult",
    "NativeBuildResult",
    "NativeCheckResult",
    "build_cpp_executable",
    "build_cpp_transpiled",
    "build_module",
    "build_native_cpp",
    "check_cpp_host",
    "check_cpp_transpiled",
    "check_module",
    "check_native_cpp",
    "compile_cpp_transpiled",
    "prepare_pure_python",
    "read_python_source",
    "validate_python_entry",
]
