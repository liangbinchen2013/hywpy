"""Project configuration (``.hyproj``, TOML) and host-language resolution.

Mode detection priority (highest first):

1. explicit CLI ``--host`` (``cpp`` / ``python`` force the host, ``mixed``
   selects the host from config / default)
2. ``.hyproj`` ``mode`` (``cpp`` / ``python``) and ``host`` fields
3. source file extension (``.cpp`` -> cpp, ``.py`` -> python, ``.hywpy`` ->
   mixed project with ``host`` from config, defaulting to python)
4. for unpinned ``.hywpy`` mixed files that resolve to python, C++ host
   features in the file (preprocessor directives, ``main``, ``std::`` ...)
   switch the host to cpp (see ``hywpy.cli``)
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

from hywpy.errors import HywpyError

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised only on Python 3.10
    import tomli as tomllib

Mode = Literal["cpp", "python", "mixed"]
Host = Literal["cpp", "python"]

VALID_MODES: tuple[Mode, ...] = ("cpp", "python", "mixed")
VALID_HOSTS: tuple[Host, ...] = ("cpp", "python")
VALID_EXCEPTION_POLICIES = ("propagate", "wrap")
VALID_GIL_POLICIES = ("auto", "manual")

CPP_SUFFIXES = frozenset({".cpp", ".cc", ".cxx", ".hpp", ".hxx", ".h"})
PYTHON_SUFFIXES = frozenset({".py"})
MIXED_SUFFIXES = frozenset({".hywpy"})

CONFIG_FILENAME = ".hyproj"


@dataclass(frozen=True)
class CppConfig:
    standard: str = "c++17"
    compiler: str = "g++"
    flags: tuple[str, ...] = ("-O2", "-Wall")
    includes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PythonConfig:
    version: str = ""
    packages: tuple[str, ...] = ()


@dataclass(frozen=True)
class BridgeConfig:
    exceptions: str = "propagate"
    gil: str = "auto"


@dataclass(frozen=True)
class ProjectConfig:
    name: str = ""
    mode: Mode = "mixed"
    host: Host = "python"
    cpp: CppConfig = field(default_factory=CppConfig)
    python: PythonConfig = field(default_factory=PythonConfig)
    bridge: BridgeConfig = field(default_factory=BridgeConfig)
    config_path: Path | None = None
    root: Path | None = None
    host_explicit: bool = False


def _config_error(path: Path, message: str) -> HywpyError:
    return HywpyError("E3003", f"{path}: {message}")


def _table(data: dict[str, Any], key: str, path: Path) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise _config_error(path, f"[{key}] 必须是表 (table)")
    return value


def _reject_unknown(
    table: dict[str, Any], allowed: tuple[str, ...], section: str, path: Path
) -> None:
    unknown = sorted(set(table) - set(allowed))
    if unknown:
        raise _config_error(path, f"[{section}] 未知配置项: {', '.join(unknown)}")


def _get_str(
    table: dict[str, Any],
    key: str,
    default: str,
    section: str,
    path: Path,
) -> str:
    value = table.get(key, default)
    if not isinstance(value, str):
        raise _config_error(path, f"[{section}].{key} 必须是字符串")
    return value


def _get_choice(
    table: dict[str, Any],
    key: str,
    default: str,
    choices: tuple[str, ...],
    section: str,
    path: Path,
) -> str:
    value = _get_str(table, key, default, section, path)
    if value not in choices:
        joined = " | ".join(choices)
        raise _config_error(path, f"[{section}].{key} 取值 '{value}' 无效，可选值: {joined}")
    return value


def _get_str_list(
    table: dict[str, Any],
    key: str,
    default: tuple[str, ...],
    section: str,
    path: Path,
) -> tuple[str, ...]:
    value = table.get(key)
    if value is None:
        return default
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _config_error(path, f"[{section}].{key} 必须是字符串列表")
    return tuple(value)


def load_config(path: str | Path) -> ProjectConfig:
    """Load and validate a ``.hyproj`` file."""
    config_path = Path(path)
    try:
        raw = config_path.read_bytes()
    except FileNotFoundError as exc:
        raise HywpyError("E3002", f"配置文件不存在: {config_path}") from exc
    except OSError as exc:
        raise HywpyError("E3002", f"无法读取配置文件 {config_path}: {exc}") from exc

    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise HywpyError("E3002", f"配置文件无法解析 {config_path}: {exc}") from exc

    _reject_unknown(data, ("project", "cpp", "python", "bridge"), "root", config_path)

    project = _table(data, "project", config_path)
    cpp = _table(data, "cpp", config_path)
    py = _table(data, "python", config_path)
    bridge = _table(data, "bridge", config_path)

    _reject_unknown(project, ("name", "mode", "host"), "project", config_path)
    _reject_unknown(cpp, ("standard", "compiler", "flags", "includes"), "cpp", config_path)
    _reject_unknown(py, ("version", "packages"), "python", config_path)
    _reject_unknown(bridge, ("exceptions", "gil"), "bridge", config_path)

    default_name = config_path.resolve().parent.name
    mode = _get_choice(project, "mode", "mixed", VALID_MODES, "project", config_path)
    host = _get_choice(project, "host", "python", VALID_HOSTS, "project", config_path)
    cpp_defaults = CppConfig()
    bridge_defaults = BridgeConfig()

    return ProjectConfig(
        name=_get_str(project, "name", default_name, "project", config_path),
        mode=cast(Mode, mode),
        host=cast(Host, host),
        cpp=CppConfig(
            standard=_get_str(cpp, "standard", cpp_defaults.standard, "cpp", config_path),
            compiler=_get_str(cpp, "compiler", cpp_defaults.compiler, "cpp", config_path),
            flags=_get_str_list(cpp, "flags", cpp_defaults.flags, "cpp", config_path),
            includes=_get_str_list(cpp, "includes", cpp_defaults.includes, "cpp", config_path),
        ),
        python=PythonConfig(
            version=_get_str(py, "version", "", "python", config_path),
            packages=_get_str_list(py, "packages", (), "python", config_path),
        ),
        bridge=BridgeConfig(
            exceptions=_get_choice(
                bridge,
                "exceptions",
                bridge_defaults.exceptions,
                VALID_EXCEPTION_POLICIES,
                "bridge",
                config_path,
            ),
            gil=_get_choice(
                bridge,
                "gil",
                bridge_defaults.gil,
                VALID_GIL_POLICIES,
                "bridge",
                config_path,
            ),
        ),
        config_path=config_path.resolve(),
        root=config_path.resolve().parent,
        host_explicit="host" in project,
    )


def find_config(start: str | Path) -> Path | None:
    """Walk upward from ``start`` looking for a ``.hyproj`` file."""
    current = Path(start).resolve()
    if not current.is_dir():
        current = current.parent
    for directory in (current, *current.parents):
        candidate = directory / CONFIG_FILENAME
        if candidate.is_file():
            return candidate
    return None


def infer_host(path: str | Path, config: ProjectConfig | None = None) -> Host:
    """Infer the host language from the file extension."""
    suffix = Path(path).suffix.lower()
    if suffix in CPP_SUFFIXES:
        return "cpp"
    if suffix in PYTHON_SUFFIXES:
        return "python"
    if suffix in MIXED_SUFFIXES:
        return config.host if config is not None else "python"
    raise HywpyError(
        "E3004",
        f"无法根据文件扩展名判断宿主语言: '{Path(path).name}'",
        hint="请使用 .cpp / .py / .hywpy 源文件，或通过 --host 显式指定",
    )


def resolve_host(
    path: str | Path,
    *,
    cli_host: str | None = None,
    config: ProjectConfig | None = None,
) -> Host:
    """Resolve the host language using CLI > config > extension priority."""
    if cli_host is not None and cli_host not in ("cpp", "python", "mixed"):
        raise HywpyError(
            "E3003",
            f"--host 取值 '{cli_host}' 无效，可选值: cpp | python | mixed",
        )

    if cli_host in ("cpp", "python"):
        return cast(Host, cli_host)

    if cli_host == "mixed":
        return config.host if config is not None else "python"

    if config is not None and config.mode in ("cpp", "python"):
        return cast(Host, config.mode)

    return infer_host(path, config)


def resolve_mode(path: str | Path, host: Host) -> Mode:
    """Return the compilation mode: ``mixed`` for ``.hywpy`` files, else the host."""
    suffix = Path(path).suffix.lower()
    return "mixed" if suffix in MIXED_SUFFIXES else host
