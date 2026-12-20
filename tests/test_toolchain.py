"""Tests for the bundled g++ toolchain extraction helpers."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from hywpy import toolchain
from hywpy.backends import cpp_backend
from hywpy.config import CppConfig
from hywpy.errors import HywpyError


def _write_zip(path: Path, files: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, content in files.items():
            bundle.writestr(name, content)


def _bundle(tmp_path: Path, *, version: str | None = "abc123") -> Path:
    bundle_dir = tmp_path / "bundle"
    _write_zip(
        bundle_dir / toolchain.TOOLCHAIN_ARCHIVE,
        {
            "bin/g++.exe": "fake g++",
            "bin/libgcc_s_seh-1.dll": "fake dll",
            "x86_64-w64-mingw32/bin/as.exe": "fake as",
            "lib/gcc/x86_64-w64-mingw32/16.1.0/cc1plus.exe": "fake cc1plus",
        },
    )
    if version is not None:
        (bundle_dir / toolchain.TOOLCHAIN_VERSION_FILE).write_text(
            version + "\n",
            encoding="utf-8",
        )
    return bundle_dir


def test_ensure_bundled_toolchain_noop_outside_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")

    assert toolchain.ensure_bundled_toolchain(frozen=False) is None
    assert os.environ["PATH"] == "C:\\Windows\\System32"


def test_ensure_bundled_toolchain_returns_none_without_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle_dir = tmp_path / "empty"
    bundle_dir.mkdir()
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")

    assert (
        toolchain.ensure_bundled_toolchain(
            bundle_dir=bundle_dir,
            cache_root=tmp_path / "cache",
            frozen=True,
        )
        is None
    )
    assert os.environ["PATH"] == "C:\\Windows\\System32"


def test_ensure_bundled_toolchain_extracts_and_activates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle_dir = _bundle(tmp_path)
    cache = tmp_path / "cache"
    original_path = "C:\\Windows\\System32" + os.pathsep + "C:\\Windows"
    monkeypatch.setenv("PATH", original_path)

    root = toolchain.ensure_bundled_toolchain(
        bundle_dir=bundle_dir,
        cache_root=cache,
        frozen=True,
    )

    assert root == cache / "gcc-abc123"
    assert (root / "bin" / "g++.exe").read_text(encoding="utf-8") == "fake g++"
    assert (root / "x86_64-w64-mingw32" / "bin" / "as.exe").is_file()
    assert (root / toolchain.TOOLCHAIN_MARKER).is_file()
    entries = os.environ["PATH"].split(os.pathsep)
    assert entries[0] == str(root / "bin")
    assert entries[1:] == ["C:\\Windows\\System32", "C:\\Windows"]

    # A second call reuses the cached extraction and keeps PATH entries unique.
    sentinel = root / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")
    again = toolchain.ensure_bundled_toolchain(
        bundle_dir=bundle_dir,
        cache_root=cache,
        frozen=True,
    )
    assert again == root
    assert sentinel.is_file()
    assert os.environ["PATH"].split(os.pathsep).count(str(root / "bin")) == 1


def test_ensure_bundled_toolchain_reuses_existing_extraction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle_dir = _bundle(tmp_path)
    cache = tmp_path / "cache"
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")

    root = toolchain.ensure_bundled_toolchain(
        bundle_dir=bundle_dir,
        cache_root=cache,
        frozen=True,
    )
    assert root is not None
    sentinel = root / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")
    # Replacing the archive with garbage proves the cache is not re-extracted.
    (bundle_dir / toolchain.TOOLCHAIN_ARCHIVE).write_bytes(b"broken")

    again = toolchain.ensure_bundled_toolchain(
        bundle_dir=bundle_dir,
        cache_root=cache,
        frozen=True,
    )

    assert again == root
    assert sentinel.read_text(encoding="utf-8") == "keep"
    entries = os.environ["PATH"].split(os.pathsep)
    assert entries.count(str(root / "bin")) == 1


def test_ensure_bundled_toolchain_version_change_extracts_new_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle_dir = _bundle(tmp_path)
    cache = tmp_path / "cache"
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")

    first = toolchain.ensure_bundled_toolchain(
        bundle_dir=bundle_dir,
        cache_root=cache,
        frozen=True,
    )
    (bundle_dir / toolchain.TOOLCHAIN_VERSION_FILE).write_text("def456\n", encoding="utf-8")
    second = toolchain.ensure_bundled_toolchain(
        bundle_dir=bundle_dir,
        cache_root=cache,
        frozen=True,
    )

    assert first == cache / "gcc-abc123"
    assert second == cache / "gcc-def456"
    entries = os.environ["PATH"].split(os.pathsep)
    assert entries[0] == str(second / "bin")
    assert entries.count(str(second / "bin")) == 1


def test_ensure_bundled_toolchain_defaults_version_when_file_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle_dir = _bundle(tmp_path, version=None)
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")

    root = toolchain.ensure_bundled_toolchain(
        bundle_dir=bundle_dir,
        cache_root=tmp_path / "cache",
        frozen=True,
    )

    assert root == tmp_path / "cache" / "gcc-bundled"


def test_ensure_bundled_toolchain_invalid_archive_raises_e5002(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    (bundle_dir / toolchain.TOOLCHAIN_ARCHIVE).write_bytes(b"not a zip")
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")

    with pytest.raises(HywpyError) as excinfo:
        toolchain.ensure_bundled_toolchain(
            bundle_dir=bundle_dir,
            cache_root=tmp_path / "cache",
            frozen=True,
        )

    assert excinfo.value.code == "E5002"
    assert "内置 g++ 工具链" in excinfo.value.message
    assert "HYWPY_TOOLCHAIN_CACHE" in (excinfo.value.hint or "")
    assert os.environ["PATH"] == "C:\\Windows\\System32"
    assert not (tmp_path / "cache" / "gcc-bundled").exists()
    assert not (tmp_path / "cache" / "gcc-bundled.extracting").exists()


def test_ensure_bundled_toolchain_respects_cache_override_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle_dir = _bundle(tmp_path)
    override = tmp_path / "custom-cache"
    monkeypatch.setenv(toolchain.CACHE_ENV_VAR, str(override))
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")

    root = toolchain.ensure_bundled_toolchain(bundle_dir=bundle_dir, frozen=True)

    assert root == override / "gcc-abc123"
    assert (root / "bin" / "g++.exe").is_file()


def test_activate_toolchain_does_not_duplicate_existing_first_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "cache" / "gcc-abc123"
    (root / "bin").mkdir(parents=True)
    already = str(root / "bin") + os.pathsep + "C:\\Windows\\System32"
    monkeypatch.setenv("PATH", already)

    toolchain._activate_toolchain(root)

    assert os.environ["PATH"] == already


def test_require_compiler_invokes_bundled_toolchain_bootstrap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    fake_gpp = tmp_path / "bin" / "g++.exe"

    def fake_ensure() -> Path:
        calls.append("ensure")
        return tmp_path

    monkeypatch.setattr(cpp_backend, "ensure_bundled_toolchain", fake_ensure)
    monkeypatch.setattr(cpp_backend.shutil, "which", lambda name: str(fake_gpp))

    assert cpp_backend._require_compiler(CppConfig()) == str(fake_gpp)
    assert calls == ["ensure"]


def test_bundled_toolchain_dir_requires_frozen_and_meipass(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(toolchain.sys, "frozen", False, raising=False)
    assert toolchain.bundled_toolchain_dir() is None

    monkeypatch.setattr(toolchain.sys, "frozen", True, raising=False)
    monkeypatch.delattr(toolchain.sys, "_MEIPASS", raising=False)
    assert toolchain.bundled_toolchain_dir() is None

    meipass = tmp_path / "_MEI"
    (meipass / "toolchain").mkdir(parents=True)
    monkeypatch.setattr(toolchain.sys, "_MEIPASS", str(meipass), raising=False)
    assert toolchain.bundled_toolchain_dir() == meipass / "toolchain"


def test_toolchain_archive_exposes_bundled_python_include(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(toolchain, "_ACTIVE_TOOLCHAIN_ROOT", None)
    bundle_dir = tmp_path / "bundle"
    _write_zip(
        bundle_dir / toolchain.TOOLCHAIN_ARCHIVE,
        {
            "bin/g++.exe": "fake g++",
            "python-include/Python.h": "/* python header */",
        },
    )
    (bundle_dir / toolchain.TOOLCHAIN_VERSION_FILE).write_text("inc1\n", encoding="utf-8")
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")

    assert toolchain.bundled_python_include_dir() is None
    root = toolchain.ensure_bundled_toolchain(
        bundle_dir=bundle_dir,
        cache_root=tmp_path / "cache",
        frozen=True,
    )

    assert root is not None
    include_dir = toolchain.bundled_python_include_dir()
    assert include_dir == root / "python-include"
    assert (include_dir / "Python.h").read_text(encoding="utf-8") == "/* python header */"


def test_cpp_backend_include_flags_prefers_bundled_python_include(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundled_include = tmp_path / "python-include"
    bundled_include.mkdir()
    monkeypatch.setattr(
        cpp_backend,
        "bundled_python_include_dir",
        lambda: bundled_include,
    )

    flags = cpp_backend._include_flags(
        CppConfig(),
        base=tmp_path,
        pybind11_include="pybind-include",
        python_include=None,
    )

    assert flags == ["-I", "pybind-include", "-I", str(bundled_include)]


def test_cpp_backend_include_flags_falls_back_to_sysconfig_include(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cpp_backend, "bundled_python_include_dir", lambda: None)
    monkeypatch.setattr(cpp_backend.sysconfig, "get_path", lambda name: "/sys/include")

    flags = cpp_backend._include_flags(
        CppConfig(),
        base=tmp_path,
        pybind11_include="pybind-include",
        python_include=None,
    )

    assert flags == ["-I", "pybind-include", "-I", "/sys/include"]


def test_cpp_backend_include_flags_respects_explicit_python_include(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        cpp_backend,
        "bundled_python_include_dir",
        lambda: tmp_path / "should-not-be-used",
    )

    flags = cpp_backend._include_flags(
        CppConfig(),
        base=tmp_path,
        pybind11_include="pybind-include",
        python_include="/explicit/include",
    )

    assert flags == ["-I", "pybind-include", "-I", "/explicit/include"]
