"""Tests for the frozen-executable runtime bootstrap."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from hywpy import frozen


def _make_bundle(tmp_path: Path) -> Path:
    base = tmp_path / "_MEI"
    (base / "Lib").mkdir(parents=True)
    (base / "DLLs").mkdir(parents=True)
    (base / "tcl" / "tcl8.6").mkdir(parents=True)
    (base / "tcl" / "tk8.6").mkdir(parents=True)
    return base


def test_configure_frozen_runtime_is_noop_outside_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    before = list(sys.path)

    assert frozen.configure_frozen_runtime(frozen=False) is None
    assert sys.path == before


def test_configure_frozen_runtime_exposes_stdlib_dlls_and_tcl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_bundle(tmp_path)
    monkeypatch.setattr(sys, "path", [])
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.delenv("TCL_LIBRARY", raising=False)
    monkeypatch.delenv("TK_LIBRARY", raising=False)
    registered: list[str] = []

    class FakeHandle:
        pass

    monkeypatch.setattr(
        os,
        "add_dll_directory",
        lambda path: registered.append(path) or FakeHandle(),
        raising=False,
    )
    monkeypatch.setattr(frozen, "_DLL_HANDLES", [])
    monkeypatch.setattr(frozen, "_REGISTERED_DLL_DIRS", set())

    result = frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)

    assert result == base
    assert sys.path[0] == str(base / "Lib")
    assert sys.path[-1] == str(base / "DLLs")
    assert registered == [str(base.resolve()), str((base / "DLLs").resolve())]
    assert os.environ["TCL_LIBRARY"] == str(base / "tcl" / "tcl8.6")
    assert os.environ["TK_LIBRARY"] == str(base / "tcl" / "tk8.6")


def test_configure_frozen_runtime_is_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_bundle(tmp_path)
    monkeypatch.setattr(sys, "path", [])
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.delenv("TCL_LIBRARY", raising=False)
    monkeypatch.delenv("TK_LIBRARY", raising=False)
    registered: list[str] = []
    monkeypatch.setattr(
        os,
        "add_dll_directory",
        lambda path: registered.append(path) or object(),
        raising=False,
    )
    monkeypatch.setattr(frozen, "_DLL_HANDLES", [])
    monkeypatch.setattr(frozen, "_REGISTERED_DLL_DIRS", set())

    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)
    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)

    assert sys.path.count(str(base / "Lib")) == 1
    assert sys.path.count(str(base / "DLLs")) == 1
    assert len(registered) == 2


def test_configure_frozen_runtime_keeps_existing_tcl_variables(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_bundle(tmp_path)
    monkeypatch.setattr(sys, "path", [])
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.setenv("TCL_LIBRARY", "custom-tcl")
    monkeypatch.setenv("TK_LIBRARY", "custom-tk")
    monkeypatch.delattr(os, "add_dll_directory", raising=False)

    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)

    assert os.environ["TCL_LIBRARY"] == "custom-tcl"
    assert os.environ["TK_LIBRARY"] == "custom-tk"


def test_configure_frozen_runtime_handles_missing_directories(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = tmp_path / "empty_mei"
    base.mkdir()
    monkeypatch.setattr(sys, "path", [])

    result = frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)

    assert result == base
    assert sys.path == []


def test_configure_frozen_runtime_ignores_dll_directory_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_bundle(tmp_path)
    monkeypatch.setattr(sys, "path", [])
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.setattr(frozen, "_REGISTERED_DLL_DIRS", set())
    monkeypatch.setattr(frozen, "_DLL_HANDLES", [])

    def broken_add(path: str) -> object:
        raise OSError("not supported")

    monkeypatch.setattr(os, "add_dll_directory", broken_add, raising=False)

    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)

    assert frozen._DLL_HANDLES == []
    assert frozen._REGISTERED_DLL_DIRS == set()


def test_configure_frozen_runtime_uses_meipass_when_no_bundle_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_bundle(tmp_path)
    monkeypatch.setattr(sys, "_MEIPASS", str(base), raising=False)
    monkeypatch.setattr(sys, "path", [])
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.delattr(os, "add_dll_directory", raising=False)

    result = frozen.configure_frozen_runtime(frozen=True)

    assert result == base
    assert str(base / "Lib") in sys.path
    assert isinstance(sys.meta_path[0], frozen._BundledStdlibFinder)


def test_bundled_stdlib_finder_takes_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_bundle(tmp_path)
    (base / "Lib" / "hywpy_probe_stdlib.py").write_text("VALUE = 42\n", encoding="utf-8")
    package = base / "Lib" / "hywpy_probe_pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "sub.py").write_text("VALUE = 7\n", encoding="utf-8")
    monkeypatch.setattr(sys, "path", [])
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.delattr(os, "add_dll_directory", raising=False)

    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)
    finder = sys.meta_path[0]
    assert isinstance(finder, frozen._BundledStdlibFinder)
    spec = finder.find_spec("hywpy_probe_stdlib")
    assert spec is not None
    assert spec.origin is not None
    assert Path(spec.origin) == base / "Lib" / "hywpy_probe_stdlib.py"
    assert finder.find_spec("definitely_missing_module_xyz") is None
    sub_spec = finder.find_spec("hywpy_probe_pkg.sub", [str(package)])
    assert sub_spec is not None
    assert sub_spec.origin is not None
    assert Path(sub_spec.origin) == package / "sub.py"
    # A dotted import whose parent lives outside the bundled Lib must not
    # accidentally resolve stdlib modules such as ``io.py``.
    foreign = tmp_path / "foreign_pkg"
    foreign.mkdir()
    assert finder.find_spec("foreign_pkg.io", [str(foreign)]) is None
    assert finder.find_spec("hywpy.runtime.io", [str(tmp_path)]) is None

    # Reconfiguring replaces the previous finder instead of stacking it.
    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)
    finders = [item for item in sys.meta_path if isinstance(item, frozen._BundledStdlibFinder)]
    assert len(finders) == 1
    assert sys.meta_path[0] is finders[0]


def test_preloaded_stdlib_packages_are_redirected_to_bundled_lib(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    base = _make_bundle(tmp_path)
    package = base / "Lib" / "hywpy_probe_loaded"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "extra.py").write_text("VALUE = 1\n", encoding="utf-8")
    fake = types.ModuleType("hywpy_probe_loaded")
    fake.__path__ = [str(tmp_path / "_MEI" / "hywpy_probe_loaded")]  # type: ignore[attr-defined]
    fake.__file__ = str(tmp_path / "_MEI" / "hywpy_probe_loaded" / "__init__.py")
    fake.__spec__ = None
    monkeypatch.setitem(sys.modules, "hywpy_probe_loaded", fake)
    monkeypatch.setattr(sys, "path", [])
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.delattr(os, "add_dll_directory", raising=False)

    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)

    assert list(fake.__path__) == [str(package)]
    assert fake.__file__ == str(package / "__init__.py")
    spec = sys.meta_path[0].find_spec("hywpy_probe_loaded.extra", list(fake.__path__))
    assert spec is not None
    assert spec.origin == str(package / "extra.py")


def test_preloaded_non_stdlib_packages_are_left_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    base = _make_bundle(tmp_path)
    fake = types.ModuleType("hywpy_probe_third_party")
    fake.__path__ = ["/somewhere/else"]  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "hywpy_probe_third_party", fake)
    monkeypatch.setattr(sys, "path", [])
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.delattr(os, "add_dll_directory", raising=False)

    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)

    assert list(fake.__path__) == ["/somewhere/else"]
