"""Tests for ``.hyproj`` configuration loading and host resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from hywpy.config import (
    ProjectConfig,
    find_config,
    load_config,
    resolve_host,
    resolve_mode,
)
from hywpy.errors import HywpyError

FULL_CONFIG = """\
[project]
name = "demo"
mode = "mixed"
host = "python"

[cpp]
standard = "c++20"
compiler = "g++"
flags = ["-O2", "-Wall", "-Wextra"]
includes = ["./include"]

[python]
version = ">=3.10"
packages = ["numpy>=1.24"]

[bridge]
exceptions = "wrap"
gil = "manual"
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".hyproj"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_full_config(tmp_path: Path) -> None:
    path = _write(tmp_path, FULL_CONFIG)

    cfg = load_config(path)

    assert cfg.name == "demo"
    assert cfg.mode == "mixed"
    assert cfg.host == "python"
    assert cfg.host_explicit is True
    assert cfg.cpp.standard == "c++20"
    assert cfg.cpp.compiler == "g++"
    assert cfg.cpp.flags == ("-O2", "-Wall", "-Wextra")
    assert cfg.cpp.includes == ("./include",)
    assert cfg.python.version == ">=3.10"
    assert cfg.python.packages == ("numpy>=1.24",)
    assert cfg.bridge.exceptions == "wrap"
    assert cfg.bridge.gil == "manual"
    assert cfg.root == tmp_path.resolve()
    assert cfg.config_path == path.resolve()


def test_defaults_when_sections_are_missing(tmp_path: Path) -> None:
    path = _write(tmp_path, "[project]\n")

    cfg = load_config(path)

    assert cfg.name == tmp_path.name
    assert cfg.mode == "mixed"
    assert cfg.host == "python"
    assert cfg.host_explicit is False
    assert cfg.cpp.standard == "c++17"
    assert cfg.cpp.compiler == "g++"
    assert cfg.cpp.flags == ("-O2", "-Wall")
    assert cfg.cpp.includes == ()
    assert cfg.python.packages == ()
    assert cfg.bridge.exceptions == "propagate"
    assert cfg.bridge.gil == "auto"


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ('[project]\nmode = "rust"\n', "mode"),
        ('[project]\nhost = "mixed"\n', "host"),
        ("[project]\nmode = 1\n", "mode"),
        ("[project]\nunknown = 1\n", "unknown"),
        ('[cpp]\nflags = "-O2"\n', "flags"),
        ("[cpp]\nflags = [1]\n", "flags"),
        ("[cpp]\nstandard = 17\n", "standard"),
        ('[python]\npackages = "numpy"\n', "packages"),
        ('[bridge]\ngil = "never"\n', "gil"),
        ('[bridge]\nexceptions = "swallow"\n', "exceptions"),
        ("[mystery]\nx = 1\n", "mystery"),
        ("project = 3\n", "project"),
    ],
)
def test_invalid_options_report_e3003(tmp_path: Path, text: str, fragment: str) -> None:
    path = _write(tmp_path, text)

    with pytest.raises(HywpyError) as excinfo:
        load_config(path)

    assert excinfo.value.code == "E3003"
    assert fragment in excinfo.value.message


def test_invalid_toml_reports_e3002(tmp_path: Path) -> None:
    path = _write(tmp_path, "[project\nmode = ????\n")

    with pytest.raises(HywpyError) as excinfo:
        load_config(path)

    assert excinfo.value.code == "E3002"


def test_missing_config_file_reports_e3002(tmp_path: Path) -> None:
    with pytest.raises(HywpyError) as excinfo:
        load_config(tmp_path / "nope.hyproj")

    assert excinfo.value.code == "E3002"


def test_find_config_walks_up_parent_directories(tmp_path: Path) -> None:
    config_path = _write(tmp_path, "[project]\n")
    nested = tmp_path / "a" / "b" / "c"
    nested.mkdir(parents=True)

    assert find_config(nested) == config_path.resolve()
    assert find_config(tmp_path) == config_path.resolve()


def test_find_config_returns_none_when_absent(tmp_path: Path) -> None:
    assert find_config(tmp_path) is None


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("main.cpp", "cpp"),
        ("main.cc", "cpp"),
        ("lib.hpp", "cpp"),
        ("main.py", "python"),
        ("main.hywpy", "python"),
    ],
)
def test_infer_host_from_extension(path: str, expected: str) -> None:
    assert resolve_host(path) == expected


def test_unknown_extension_reports_e3004() -> None:
    with pytest.raises(HywpyError) as excinfo:
        resolve_host("notes.txt")

    assert excinfo.value.code == "E3004"


def test_hywpy_extension_uses_config_host(tmp_path: Path) -> None:
    cfg = load_config(_write(tmp_path, '[project]\nhost = "cpp"\n'))

    assert resolve_host("main.hywpy", config=cfg) == "cpp"


def test_config_pure_mode_overrides_extension() -> None:
    cfg = ProjectConfig(mode="cpp", host="python")

    assert resolve_host("main.py", config=cfg) == "cpp"


def test_cli_host_overrides_config() -> None:
    cfg = ProjectConfig(mode="python", host="python")

    assert resolve_host("main.hywpy", cli_host="cpp", config=cfg) == "cpp"
    assert resolve_host("main.hywpy", cli_host="mixed", config=cfg) == "python"


def test_cli_mixed_without_config_defaults_to_python() -> None:
    assert resolve_host("main.hywpy", cli_host="mixed") == "python"


def test_invalid_cli_host_reports_e3003() -> None:
    with pytest.raises(HywpyError) as excinfo:
        resolve_host("main.hywpy", cli_host="rust")

    assert excinfo.value.code == "E3003"


def test_resolve_mode() -> None:
    assert resolve_mode("main.hywpy", "python") == "mixed"
    assert resolve_mode("main.py", "python") == "python"
    assert resolve_mode("main.cpp", "cpp") == "cpp"
