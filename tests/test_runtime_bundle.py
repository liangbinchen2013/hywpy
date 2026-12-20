"""Tests for staging a portable CPython runtime beside compiled executables."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

from hywpy import runtime_bundle


def _fake_base(tmp_path: Path, tag: str) -> Path:
    base = tmp_path / "python_base"
    (base / "Lib").mkdir(parents=True)
    (base / "Lib" / "sample_module.py").write_text("VALUE = 1\n", encoding="utf-8", newline="\n")
    (base / "Lib" / "site-packages").mkdir()
    (base / "Lib" / "site-packages" / "ignored.py").write_text("x = 0\n", encoding="utf-8")
    (base / "Lib" / "test").mkdir()
    (base / "Lib" / "test" / "ignored.py").write_text("x = 0\n", encoding="utf-8")
    (base / "Lib" / "__pycache__").mkdir()
    (base / "Lib" / "__pycache__" / "sample.cpython-313.pyc").write_bytes(b"pyc")
    (base / f"python{tag}.dll").write_bytes(b"python dll")
    (base / "python3.dll").write_bytes(b"stable abi")
    (base / "VCRUNTIME140.dll").write_bytes(b"vcruntime")
    (base / "VCRUNTIME140_1.dll").write_bytes(b"vcruntime1")
    (base / "DLLs").mkdir()
    (base / "DLLs" / "_sample.pyd").write_bytes(b"pyd")
    (base / "tcl" / "tcl8.6").mkdir(parents=True)
    (base / "tcl" / "tcl8.6" / "init.tcl").write_text("# tcl\n", encoding="utf-8")
    return base


def test_stage_python_runtime_copies_dlls_stdlib_extensions_and_tcl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    tag = f"{sys.version_info.major}{sys.version_info.minor}"
    base = _fake_base(tmp_path, tag)
    monkeypatch.setattr(sys, "base_prefix", str(base))
    monkeypatch.setattr(runtime_bundle, "_frozen_bundle_dir", lambda: None)
    monkeypatch.setenv("HYWPY_PYTHON_CACHE", str(tmp_path / "cache"))
    out = tmp_path / "out"

    result = runtime_bundle.stage_python_runtime(out)

    assert result == out
    assert (out / f"python{tag}.dll").read_bytes() == b"python dll"
    assert (out / "python3.dll").read_bytes() == b"stable abi"
    assert (out / "VCRUNTIME140.dll").is_file()
    assert (out / "DLLs" / "_sample.pyd").is_file()
    assert (out / "tcl" / "tcl8.6" / "init.tcl").is_file()
    assert (out / f"python{tag}._pth").read_text(encoding="ascii") == (
        f"python{tag}.zip\n.\nDLLs\n"
    )
    with zipfile.ZipFile(out / f"python{tag}.zip") as archive:
        names = set(archive.namelist())
    assert "sample_module.py" in names
    assert not any(name.startswith(("site-packages/", "test/", "__pycache__/")) for name in names)
    assert not any(name.endswith(".pyc") for name in names)


def test_stage_python_runtime_reuses_cache_and_existing_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    tag = f"{sys.version_info.major}{sys.version_info.minor}"
    base = _fake_base(tmp_path, tag)
    monkeypatch.setattr(sys, "base_prefix", str(base))
    monkeypatch.setattr(runtime_bundle, "_frozen_bundle_dir", lambda: None)
    cache = tmp_path / "cache"
    monkeypatch.setenv("HYWPY_PYTHON_CACHE", str(cache))
    first = runtime_bundle.stage_python_runtime(tmp_path / "out1")
    assert first is not None
    assert len(list(cache.glob("*.zip"))) == 1
    archive_path = next(cache.glob("*.zip"))
    (base / "Lib" / "sample_module.py").write_text("VALUE = 2\n", encoding="utf-8")

    second = runtime_bundle.stage_python_runtime(tmp_path / "out2")
    third = runtime_bundle.stage_python_runtime(tmp_path / "out2")

    assert second == third == tmp_path / "out2"
    assert len(list(cache.glob("*.zip"))) == 1
    with zipfile.ZipFile(archive_path) as archive:
        assert archive.read("sample_module.py") == b"VALUE = 1\n"


def test_stage_python_runtime_uses_frozen_archives(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    tag = f"{sys.version_info.major}{sys.version_info.minor}"
    frozen = tmp_path / "_MEI"
    frozen.mkdir()
    (frozen / f"python{tag}.dll").write_bytes(b"frozen dll")
    (frozen / "python_lib.zip").write_bytes(b"zip")
    (frozen / "DLLs").mkdir()
    (frozen / "DLLs" / "_frozen.pyd").write_bytes(b"pyd")
    with zipfile.ZipFile(frozen / "tcl.zip", "w") as archive:
        archive.writestr("tcl8.6/init.tcl", "# tcl")
        archive.writestr("tk8.6/tk.tcl", "# tk")
    monkeypatch.setattr(runtime_bundle, "_frozen_bundle_dir", lambda: frozen)
    out = tmp_path / "out"
    (out / "tcl").mkdir(parents=True)

    result = runtime_bundle.stage_python_runtime(out)

    assert result == out
    assert (out / f"python{tag}.dll").read_bytes() == b"frozen dll"
    assert (out / f"python{tag}.zip").read_bytes() == b"zip"
    assert (out / "DLLs" / "_frozen.pyd").is_file()
    # Pre-existing tcl directory is left alone.
    assert list((out / "tcl").iterdir()) == []
    # Re-stage is idempotent.
    assert runtime_bundle.stage_python_runtime(out) == out


def test_stage_python_runtime_non_windows_is_noop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")

    assert runtime_bundle.stage_python_runtime(tmp_path / "out") is None
    assert not (tmp_path / "out").exists()


def test_stage_python_runtime_without_python_dll_returns_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    base = tmp_path / "empty"
    base.mkdir()
    monkeypatch.setattr(sys, "base_prefix", str(base))
    monkeypatch.setattr(runtime_bundle, "_frozen_bundle_dir", lambda: None)

    assert runtime_bundle.stage_python_runtime(tmp_path / "out") is None
    assert not (tmp_path / "out").exists()


def test_runtime_cache_root_prefers_override_then_localappdata_then_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HYWPY_PYTHON_CACHE", str(tmp_path / "override"))
    assert runtime_bundle._runtime_cache_root() == tmp_path / "override"

    monkeypatch.delenv("HYWPY_PYTHON_CACHE")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert runtime_bundle._runtime_cache_root() == tmp_path / "local" / "hywpy" / "python"

    monkeypatch.delenv("LOCALAPPDATA")
    monkeypatch.setattr(runtime_bundle.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert runtime_bundle._runtime_cache_root() == tmp_path / "home" / ".hywpy" / "python"


def test_stage_python_runtime_extracts_tcl_zip_when_no_tcl_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    tag = f"{sys.version_info.major}{sys.version_info.minor}"
    frozen = tmp_path / "_MEI"
    frozen.mkdir()
    (frozen / f"python{tag}.dll").write_bytes(b"dll")
    (frozen / "python_lib.zip").write_bytes(b"zip")
    with zipfile.ZipFile(frozen / "tcl.zip", "w") as archive:
        archive.writestr("tcl8.6/init.tcl", "# tcl")
    monkeypatch.setattr(runtime_bundle, "_frozen_bundle_dir", lambda: frozen)
    out = tmp_path / "out"

    runtime_bundle.stage_python_runtime(out)

    assert (out / "tcl" / "tcl8.6" / "init.tcl").read_text(encoding="utf-8") == "# tcl"


def test_stdlib_zip_builder_failure_returns_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _fake_base(tmp_path, f"{sys.version_info.major}{sys.version_info.minor}")
    monkeypatch.setenv("HYWPY_PYTHON_CACHE", str(tmp_path / "cache"))

    def fail_zip(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(runtime_bundle.zipfile, "ZipFile", fail_zip)

    assert runtime_bundle._ensure_development_stdlib_zip(base, "313") is None
