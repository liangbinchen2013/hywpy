"""Command-line interface for hywpy."""

from __future__ import annotations

import argparse
import platform
import re
import runpy
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from hywpy import __version__
from hywpy.bridge.binding_gen import render_template
from hywpy.bridge.cpp_scan import _mask_noncode
from hywpy.builder import (
    build_cpp_transpiled,
    build_module,
    build_native_cpp,
    check_cpp_transpiled,
    check_module,
    check_native_cpp,
    compile_cpp_transpiled,
    prepare_pure_python,
)
from hywpy.cache import CACHE_DIRNAME
from hywpy.codegen import GeneratedPython, dump_source_map
from hywpy.config import (
    CONFIG_FILENAME,
    Host,
    ProjectConfig,
    find_config,
    load_config,
    resolve_host,
)
from hywpy.errors import HywpyError
from hywpy.frontend import has_inline_python_defs, tokenize_cpp

_PYTHON_BLOCK_RE = re.compile(r"(?m)^[ \t]*python[ \t]+(?:'''|\"\"\")")
_CACHE_PATH_PAREN_RE = re.compile(r"\s*\([^()\n]*\.hywpycache[^()\n]*\)")
_CACHE_PATH_RE = re.compile(r"(?:[A-Za-z]:)?[^\s()'\"]*\.hywpycache[^\s()'\"]*")


def _sanitize_runtime_message(message: str) -> str:
    cleaned = _CACHE_PATH_PAREN_RE.sub("", message)
    cleaned = _CACHE_PATH_RE.sub("<hywpy cache>", cleaned)
    return cleaned


_CPP_BLOCK_RE = re.compile(r"(?m)^[ \t]*cpp[ \t]+(?:'''|\"\"\")")
_CPP_PREPROCESSOR_RE = re.compile(
    r"(?m)^[ \t]*#[ \t]*(?:include|inc\w*|define|undef|pragma|ifdef|ifndef|if|elif|else|endif"
    r"|error|warning|line)\b"
)
_CPP_MAIN_RE = re.compile(r"\b[A-Za-z_]\w*(?:\s*::\s*[A-Za-z_]\w*)*\s+main\s*\(")
_CPP_USING_NAMESPACE_RE = re.compile(r"\busing\s+namespace\s+[A-Za-z_]\w*")
_CPP_STD_RE = re.compile(r"\bstd\s*::")
_CPP_STREAM_RE = re.compile(r"\b(?:cout|cin)\s*(?:<<|>>)")
_CPP_INCDEC_RE = re.compile(r"\+\+|--")
_CPP_TYPE_DECL_RE = re.compile(
    r"(?m)^[ \t]*(?:const\s+|constexpr\s+|static\s+)*"
    r"(?:int|long(?:\s+long)?|short|unsigned(?:\s+int)?|signed(?:\s+int)?|double|float|bool"
    r"|char|auto|size_t|FILE|ifstream|ofstream|fstream|stringstream|istringstream|ostringstream"
    r"|mt19937|bitset|queue|stack|priority_queue|deque|multiset|unordered_map|unordered_set"
    r"|std\s*::\s*(?:string|vector|map|set|deque|queue|stack|priority_queue|pair|ifstream|ofstream"
    r"|fstream|stringstream|bitset|multiset|unordered_map|unordered_set))"
    r"\b(?=\s+[A-Za-z_]\w*)"
)
_CPP_CLASS_STRUCT_RE = re.compile(r"\b(?:class|struct)\s+[A-Za-z_]\w*\s*\{")
_BRACED_DEF_RE = re.compile(r"(?m)^[ \t]*def[ \t]+[A-Za-z_]\w*[ \t]*\([^\n)]*\)[ \t]*\{")
_PY_LIST_ASSIGN_RE = re.compile(r"(?m)^[ \t]*[A-Za-z_]\w*(?:\[[^\]]*\])?[ \t]*=[ \t]*\[")
_PY_COLON_BLOCK_RE = re.compile(
    r"(?m)^[ \t]*(?:if|elif|else|for|while|with|try|except|finally)[^\n]*:\s*(?:#.*)?$"
)
_PY_LITERAL_RE = re.compile(r"\b(?:True|False|None)\b")
_CPP_IO_CALL_RE = re.compile(
    r"\b(?:freopen|fopen|ifstream|ofstream|fstream|stringstream|printf|scanf|Sleep|sleep_for"
    r"|this_thread|chrono|std\s*::\s*(?:gcd|lcm|sort|reverse|lower_bound|upper_bound))\b"
)
_CPP_INCLUDE_RE = re.compile(r"(?m)^[ \t]*#[ \t]*(?:include|import|inc\w*)\b")


@dataclass(frozen=True)
class _BuiltTarget:
    entry_path: Path | None
    source_map_path: Path | None
    generated: GeneratedPython | None
    extension_path: Path | None
    executable_path: Path | None
    exported_names: tuple[str, ...]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hywpy",
        description="hywpy: 将 g++ 与 Python 缝合在一起的混合编程工具链。",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="command")

    info = subparsers.add_parser("info", help="显示运行环境信息")
    info.set_defaults(func=_cmd_info)

    new = subparsers.add_parser("new", help="创建一个新的 hywpy 项目骨架")
    new.add_argument("name", help="项目目录名")
    new.set_defaults(func=_cmd_new)

    check = subparsers.add_parser("check", help="检查源码的语法与桥接类型")
    check.add_argument("file", help="源文件路径（.hywpy / .py）")
    check.add_argument("--host", choices=("cpp", "python", "mixed"), default=None)
    check.set_defaults(func=_cmd_check)

    build = subparsers.add_parser("build", help="构建混合模块及其 C++ 扩展")
    build.add_argument("file", help="源文件路径（.hywpy / .py）")
    build.add_argument("-o", "--output", default=None, help="输出目录")
    build.add_argument("--host", choices=("cpp", "python", "mixed"), default=None)
    build.set_defaults(func=_cmd_build)

    compile_parser = subparsers.add_parser("compile", help="编译为 C++ 可执行文件（.exe）")
    compile_parser.add_argument("file", help="源文件路径（.hywpy / .cpp）")
    compile_parser.add_argument("-o", "--output", default=None, help="输出目录")
    compile_parser.add_argument("--host", choices=("cpp", "python", "mixed"), default=None)
    compile_parser.set_defaults(func=_cmd_compile)

    run = subparsers.add_parser("run", help="构建并运行源文件")
    run.add_argument("--host", choices=("cpp", "python", "mixed"), default=None)
    run.add_argument("file", help="源文件路径（.hywpy / .py）")
    run.add_argument(
        "script_args",
        nargs=argparse.REMAINDER,
        help="传递给被运行脚本的参数（写在文件路径之后）",
    )
    run.set_defaults(func=_cmd_run)

    return parser


def _cmd_info(_args: argparse.Namespace) -> int:
    print(f"hywpy     : {__version__}")
    print(f"Python    : {platform.python_version()} ({platform.python_implementation()})")
    print(f"Executable: {sys.executable}")
    print(f"Platform  : {platform.platform()}")
    return 0


def _cmd_new(args: argparse.Namespace) -> int:
    target = Path(args.name)
    if target.exists():
        raise HywpyError(
            "E3006",
            f"目标路径已存在: {target}",
            hint="请换一个项目名，或先删除已有目录",
        )
    name = target.name or target.resolve().name
    try:
        target.mkdir(parents=True)
        include_dir = target / "include"
        include_dir.mkdir()
        (include_dir / ".gitkeep").write_text("", encoding="utf-8")
        (target / CONFIG_FILENAME).write_text(
            render_template("project_hyproj.toml.j2", name=name),
            encoding="utf-8",
            newline="\n",
        )
        (target / "main.hywpy").write_text(
            render_template("project_main.hywpy.j2", name=name),
            encoding="utf-8",
            newline="\n",
        )
    except OSError as exc:
        raise HywpyError("E3006", f"无法创建项目目录 {target}: {exc}") from exc

    print(f"已创建项目 '{name}'：{target.resolve()}")
    print(f"  cd {target}")
    print("  hywpy run main.hywpy")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    source = Path(args.file)
    config, host = _resolve_target(source, args.host)
    kind = _classify(host, source)
    if kind == "pure-python":
        prepare_pure_python(source)
        print(f"检查通过: {source}")
        return 0
    if kind == "hybrid-cpp":
        result = check_cpp_transpiled(source)
        line_count = len(result.generated.line_map)
        print(f"检查通过: {source}（C++ 已转译为 {line_count} 行 Python）")
        return 0
    if kind == "pure-cpp":
        try:
            check_native_cpp(source, config=config)
        except HywpyError as native_error:
            if args.host == "cpp":
                try:
                    check_cpp_transpiled(source)
                except HywpyError as transpiler_error:
                    raise transpiler_error from native_error
            raise
        print(f"检查通过: {source}（C++ 源文件）")
        return 0
    result = check_module(source)
    count = len(result.bindings.exported_names)
    print(f"检查通过: {source}（导出 {count} 个 C++ 函数）")
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    source = Path(args.file)
    config, host = _resolve_target(source, args.host)
    out_dir = Path(args.output) if args.output is not None else _default_build_dir(source, config)
    target = _build_target(
        source,
        out_dir,
        config,
        host,
        cache_dir=_cache_root(source, config),
    )
    destination = target.entry_path if target.entry_path is not None else target.executable_path
    print(f"已构建: {source} -> {destination}")
    if target.extension_path is not None:
        print(f"扩展模块: {target.extension_path}")
    if target.executable_path is not None:
        print(f"可执行文件: {target.executable_path}")
    return 0


def _cmd_compile(args: argparse.Namespace) -> int:
    source = Path(args.file)
    config, host = _resolve_target(source, args.host)
    kind = _classify(host, source)
    out_dir = Path(args.output) if args.output is not None else _default_build_dir(source, config)
    cache_dir = _cache_root(source, config)
    if kind == "hybrid-cpp":
        result = compile_cpp_transpiled(
            source,
            output_dir=out_dir,
            config=config,
            cache_dir=cache_dir,
        )
        print(f"已编译: {source} -> {result.executable_path}")
        print(f"C++ 源文件: {result.cpp_source_path}")
        return 0
    if kind == "pure-cpp":
        native_result = build_native_cpp(
            source,
            output_dir=out_dir,
            config=config,
            cache_dir=cache_dir,
        )
        print(f"已编译: {source} -> {native_result.executable_path}")
        return 0
    raise HywpyError(
        "E3005",
        "compile 仅支持 C++ 宿主与纯 C++ 源文件",
        hint="Python 宿主混合模式请使用 hywpy build；C++ 宿主 .hywpy 可直接使用 hywpy compile",
    )


def _cmd_run(args: argparse.Namespace) -> int:
    source = Path(args.file)
    config, host = _resolve_target(source, args.host)
    kind = _classify(host, source)
    if kind == "pure-python":
        command = _python_command(source, args.script_args)
        try:
            return _run_process(command)
        except OSError as exc:
            raise HywpyError(
                "E3005",
                f"无法启动程序: {exc}",
                hint="请检查解释器或可执行文件路径是否有效",
            ) from exc
    try:
        target = _build_target(
            source,
            _default_run_dir(source, config),
            config,
            host,
            cache_dir=_cache_root(source, config),
        )
        if target.executable_path is not None:
            command = [str(target.executable_path), *args.script_args]
        else:
            assert target.entry_path is not None
            command = _python_command(target.entry_path, args.script_args)
        try:
            return _run_process(command)
        except OSError as exc:
            raise HywpyError(
                "E3005",
                f"无法启动程序: {exc}",
                hint="请检查解释器或可执行文件路径是否有效",
            ) from exc
    finally:
        _cleanup_run_cache(source, config)


def _cleanup_run_cache(source: Path, config: ProjectConfig | None) -> None:
    base = _base_dir(source, config)
    for name in (CACHE_DIRNAME, ".hywcache"):
        cache_dir = base / name
        if cache_dir.exists():
            shutil.rmtree(cache_dir, ignore_errors=True)


def _run_process(command: Sequence[str]) -> int:
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return subprocess.run(command, check=False).returncode
    import ctypes

    kernel32 = ctypes.windll.kernel32
    get_dll_directory = kernel32.GetDllDirectoryW
    get_dll_directory.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p]
    get_dll_directory.restype = ctypes.c_uint32
    set_dll_directory = kernel32.SetDllDirectoryW
    set_dll_directory.argtypes = [ctypes.c_wchar_p]
    set_dll_directory.restype = ctypes.c_int
    buffer = ctypes.create_unicode_buffer(32768)
    length = get_dll_directory(len(buffer), buffer)
    previous = buffer.value if length else None
    set_dll_directory(None)
    try:
        return subprocess.run(command, check=False).returncode
    finally:
        if previous:
            set_dll_directory(previous)


def _python_command(script: Path, script_args: Sequence[str]) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "_python", str(script), *script_args]
    return [sys.executable, "-m", "hywpy", "_python", str(script), *script_args]


def _run_python_script(script: Path, script_args: Sequence[str]) -> int:
    script_dir = str(script.resolve().parent)
    original_argv = sys.argv
    original_path = list(sys.path)
    sys.argv = [str(script), *script_args]
    sys.path.insert(0, script_dir)
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        return 1
    except HywpyError:
        raise
    except OSError as exc:
        raise HywpyError("E3001", f"无法读取源文件: {script}: {exc}") from exc
    except KeyboardInterrupt:
        print("error[E6001]: 程序被中断", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - user script runtime error
        detail = _sanitize_runtime_message(str(exc))
        print(
            f"error[E6001]: Python 运行时错误: {type(exc).__name__}: {detail}",
            file=sys.stderr,
        )
        print(
            "  = 提示: 请检查变量名、类型与运行期输入；运行期错误不会输出内部堆栈", file=sys.stderr
        )
        return 1
    finally:
        sys.argv = original_argv
        sys.path[:] = original_path
    return 0


def _resolve_target(source: Path, cli_host: str | None) -> tuple[ProjectConfig | None, Host]:
    config_path = find_config(source)
    config = load_config(config_path) if config_path is not None else None
    host = resolve_host(source, cli_host=cli_host, config=config)
    if _should_detect_cpp_host(source, cli_host, config, host) and _looks_like_cpp_host(source):
        host = "cpp"
    return config, host


def _should_detect_cpp_host(
    source: Path,
    cli_host: str | None,
    config: ProjectConfig | None,
    host: Host,
) -> bool:
    if cli_host == "python" or host != "python" or source.suffix.lower() != ".hywpy":
        return False
    if config is not None and (config.mode != "mixed" or config.host_explicit):
        return False
    return True


def _looks_like_hybrid_cpp(source: Path) -> bool:
    try:
        text = source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    return has_inline_python_defs(text) or _PYTHON_BLOCK_RE.search(text) is not None


def _looks_like_cpp_host(source: Path) -> bool:
    """Detect an unpinned C++-host ``.hywpy`` file from its content."""
    try:
        text = source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    if _PYTHON_BLOCK_RE.search(text) is not None:
        return True
    if _CPP_BLOCK_RE.search(text) is not None:
        return False
    if _BRACED_DEF_RE.search(text) is not None:
        return True
    masked = _mask_noncode(text)
    if source.suffix.lower() == ".hywpy" and (not text.strip() or not tokenize_cpp(text)):
        # Empty files and files containing only preprocessing directives are
        # valid headerless/mainless scripts via the transpiler.
        if not text.strip() or _CPP_PREPROCESSOR_RE.search(text) is not None:
            return True
    if _CPP_CLASS_STRUCT_RE.search(masked) is not None:
        return True
    if _CPP_INCDEC_RE.search(masked) is not None:
        return True
    if _CPP_TYPE_DECL_RE.search(masked) is not None:
        return True
    if _CPP_USING_NAMESPACE_RE.search(masked) is not None:
        return True
    score = 0
    if _CPP_MAIN_RE.search(masked) is not None:
        score += 2
    if _CPP_STD_RE.search(masked) is not None:
        score += 1
    if _CPP_STREAM_RE.search(masked) is not None:
        score += 2
    if _CPP_PREPROCESSOR_RE.search(text) is not None:
        score += 1
    if _CPP_IO_CALL_RE.search(masked) is not None:
        score += 1
    return score >= 2


def _looks_like_python_dialect(source: Path) -> bool:
    """Return whether a C++-host source uses the Python-style transpiler dialect.

    Standard C++ (including OI code with pointers, STL, classes and templates)
    is compiled natively by g++. Sources using inline/braced Python ``def``,
    explicit ``python`` blocks, Python lists/control flow, or semicolonless
    Python-style statements are transpiled to Python instead.
    """
    try:
        text = source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    if _PYTHON_BLOCK_RE.search(text) is not None:
        return True
    if has_inline_python_defs(text):
        return True
    if _BRACED_DEF_RE.search(text) is not None:
        return True
    masked = _mask_noncode(text)
    if (_CPP_STD_RE.search(masked) is not None or _CPP_STREAM_RE.search(masked) is not None) and (
        _CPP_INCLUDE_RE.search(text) is None
    ):
        return True
    if _PY_LIST_ASSIGN_RE.search(masked) is not None:
        return True
    if _PY_COLON_BLOCK_RE.search(masked) is not None:
        return True
    if _PY_LITERAL_RE.search(masked) is not None:
        return True
    if source.suffix.lower() == ".hywpy" and _CPP_MAIN_RE.search(masked) is None:
        return True

    tokens = tokenize_cpp(text)
    if not tokens:
        return False
    by_line: list[list] = []
    current_line = None
    for token in tokens:
        if token.line != current_line:
            by_line.append([token])
            current_line = token.line
        else:
            by_line[-1].append(token)
    terminators = {";", "{", "}", ":"}
    trailing_ops = {
        "(",
        "[",
        ",",
        "=",
        "+",
        "-",
        "*",
        "/",
        "%",
        "<",
        ">",
        "&",
        "|",
        "?",
        ":",
        ".",
        "<<",
        ">>",
        "&&",
        "||",
        "->",
        "::",
        "!",
    }
    leading_ops = {
        "(",
        "[",
        ")",
        "]",
        ",",
        "=",
        "+",
        "-",
        "*",
        "/",
        "%",
        "<",
        ">",
        "&",
        "|",
        "?",
        ":",
        ".",
        "<<",
        ">>",
        "&&",
        "||",
        "->",
        "::",
        ";",
    }
    structural = {"namespace", "struct", "class", "enum", "union"}
    for index, line_tokens in enumerate(by_line):
        last = line_tokens[-1]
        next_token = by_line[index + 1][0] if index + 1 < len(by_line) else None
        if last.text in terminators:
            continue
        if last.text in trailing_ops:
            if next_token is not None and next_token.text != "}":
                continue
            return True
        if next_token is None:
            return True
        if next_token.text in leading_ops:
            continue
        if next_token.text == "{" and (
            last.text == ")"
            or last.text in {"else", "do", "try", "finally"}
            or line_tokens[0].text in structural
        ):
            continue
        return True
    return False


def _classify(host: Host, source: Path) -> str:
    suffix = source.suffix.lower()
    if host == "cpp":
        if _looks_like_python_dialect(source):
            return "hybrid-cpp"
        return "pure-cpp"
    if suffix == ".py":
        return "pure-python"
    return "hybrid-python"


def _base_dir(source: Path, config: ProjectConfig | None) -> Path:
    if config is not None and config.root is not None:
        return config.root
    return source.resolve().parent


def _default_build_dir(source: Path, config: ProjectConfig | None) -> Path:
    return _base_dir(source, config) / "build" / source.stem


def _default_run_dir(source: Path, config: ProjectConfig | None) -> Path:
    return _base_dir(source, config) / CACHE_DIRNAME / "build" / source.stem


def _cache_root(source: Path, config: ProjectConfig | None) -> Path:
    return _base_dir(source, config) / CACHE_DIRNAME


def _build_target(
    source: Path,
    out_dir: Path,
    config: ProjectConfig | None,
    host: Host,
    *,
    cache_dir: Path | None = None,
) -> _BuiltTarget:
    kind = _classify(host, source)
    if kind == "pure-python":
        generated = prepare_pure_python(source)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            entry_path = out_dir / "main.py"
            source_map_path = out_dir / "main.py.map"
            entry_path.write_text(generated.source, encoding="utf-8", newline="\n")
            source_map_path.write_text(
                dump_source_map(generated, source_path=str(source)),
                encoding="utf-8",
                newline="\n",
            )
        except OSError as exc:
            raise HywpyError("E3005", f"无法写入构建产物到 {out_dir}: {exc}") from exc
        return _BuiltTarget(
            entry_path=entry_path,
            source_map_path=source_map_path,
            generated=generated,
            extension_path=None,
            executable_path=None,
            exported_names=(),
        )
    if kind == "hybrid-cpp":
        transpiled = build_cpp_transpiled(
            source,
            output_dir=out_dir,
            config=config,
            cache_dir=cache_dir,
        )
        return _BuiltTarget(
            entry_path=transpiled.entry_path,
            source_map_path=transpiled.source_map_path,
            generated=transpiled.generated,
            extension_path=None,
            executable_path=None,
            exported_names=(),
        )
    if kind == "pure-cpp":
        native_result = build_native_cpp(
            source,
            output_dir=out_dir,
            config=config,
            cache_dir=cache_dir,
        )
        return _BuiltTarget(
            entry_path=None,
            source_map_path=None,
            generated=None,
            extension_path=None,
            executable_path=native_result.executable_path,
            exported_names=(),
        )

    result = build_module(source, output_dir=out_dir, config=config, cache_dir=cache_dir)
    return _BuiltTarget(
        entry_path=result.entry_path,
        source_map_path=result.source_map_path,
        generated=result.generated,
        extension_path=result.extension_path,
        executable_path=None,
        exported_names=result.exported_names,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the hywpy command-line interface."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "_python":
        if len(raw_argv) < 2:
            print("用法: hywpy _python <file> [args...]", file=sys.stderr)
            return 2
        try:
            return _run_python_script(Path(raw_argv[1]), raw_argv[2:])
        except HywpyError as exc:
            print(exc.format(), file=sys.stderr)
            return 1
    parser = _build_parser()
    args = parser.parse_args(raw_argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except HywpyError as exc:
        print(exc.format(), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
