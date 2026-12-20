"""Tests for the frozen-executable runtime bootstrap."""

from __future__ import annotations

import os
import sys
import types
import zipfile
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


def _make_zip_bundle(tmp_path: Path) -> Path:
    base = tmp_path / "_MEI_zip"
    base.mkdir(parents=True)
    (base / "DLLs").mkdir()
    with zipfile.ZipFile(base / "python_lib.zip", "w") as archive:
        archive.writestr("hywpy_zip_probe.py", "VALUE = 42\n")
        archive.writestr("hywpy_zip_pkg/__init__.py", "")
        archive.writestr("hywpy_zip_pkg/sub.py", "VALUE = 7\n")
        archive.writestr("hywpy_zip_preloaded/__init__.py", "")
        archive.writestr("hywpy_zip_preloaded/extra.py", "VALUE = 9\n")
    (base / "python_lib.version").write_text("libv1\n", encoding="utf-8")
    with zipfile.ZipFile(base / "tcl.zip", "w") as archive:
        archive.writestr("tcl8.6/init.tcl", "# tcl")
        archive.writestr("tk8.6/tk.tcl", "# tk")
    (base / "tcl.version").write_text("tclv1\n", encoding="utf-8")
    return base


def _prepare_zip_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "path", [])
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.delenv("TCL_LIBRARY", raising=False)
    monkeypatch.delenv("TK_LIBRARY", raising=False)
    monkeypatch.delattr(os, "add_dll_directory", raising=False)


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


def test_zip_bundle_extracts_stdlib_lazily_on_first_missing_import(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_zip_bundle(tmp_path)
    cache = tmp_path / "cache"
    _prepare_zip_runtime(monkeypatch)

    configured = frozen.configure_frozen_runtime(
        bundle_dir=base,
        frozen=True,
        cache_root=cache,
    )

    assert configured == base
    target = cache / "python-lib-libv1"
    assert not target.exists()
    assert not any(isinstance(f, frozen._BundledStdlibFinder) for f in sys.meta_path)
    lazy_finders = [f for f in sys.meta_path if isinstance(f, frozen._LazyStdlibFinder)]
    assert len(lazy_finders) == 1
    assert not (cache / "tcl-tclv1").exists()
    assert "TCL_LIBRARY" not in os.environ
    assert str(base / "DLLs") in sys.path

    spec = lazy_finders[0].find_spec("hywpy_zip_probe")

    assert spec is not None
    assert spec.origin is not None
    assert Path(spec.origin) == target / "hywpy_zip_probe.py"
    assert (target / "hywpy_zip_probe.py").is_file()
    assert (target / frozen._COMPLETE_MARKER).is_file()
    assert isinstance(sys.meta_path[0], frozen._BundledStdlibFinder)
    assert sys.path[0] == str(target)
    assert lazy_finders[0]._done is True
    assert lazy_finders[0].find_spec("hywpy_zip_probe") is None


def test_zip_bundle_extracts_tcl_only_when_tkinter_is_imported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_zip_bundle(tmp_path)
    cache = tmp_path / "cache"
    _prepare_zip_runtime(monkeypatch)
    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True, cache_root=cache)
    # Extract the python lib first via the lazy finder.
    lazy = next(f for f in sys.meta_path if isinstance(f, frozen._LazyStdlibFinder))
    lazy.find_spec("hywpy_zip_probe")
    finder = sys.meta_path[0]
    assert isinstance(finder, frozen._BundledStdlibFinder)
    assert not (cache / "tcl-tclv1").exists()

    result = finder.find_spec("tkinter")

    assert result is None
    tcl_target = cache / "tcl-tclv1"
    assert (tcl_target / "tcl8.6" / "init.tcl").is_file()
    assert (tcl_target / frozen._COMPLETE_MARKER).is_file()
    assert os.environ["TCL_LIBRARY"] == str(tcl_target / "tcl8.6")
    assert os.environ["TK_LIBRARY"] == str(tcl_target / "tk8.6")
    # Repeated tkinter lookups reuse the cache.
    finder.find_spec("tkinter.zzz")
    assert os.environ["TCL_LIBRARY"] == str(tcl_target / "tcl8.6")


def test_zip_bundle_redirects_preloaded_packages_during_lazy_import(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_zip_bundle(tmp_path)
    cache = tmp_path / "cache"
    _prepare_zip_runtime(monkeypatch)
    fake = types.ModuleType("hywpy_zip_preloaded")
    fake_path = [str(tmp_path / "fake_location")]
    fake.__path__ = fake_path  # type: ignore[attr-defined]
    fake.__file__ = str(tmp_path / "fake_location" / "__init__.py")
    fake.__spec__ = None
    monkeypatch.setitem(sys.modules, "hywpy_zip_preloaded", fake)

    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True, cache_root=cache)
    lazy = next(f for f in sys.meta_path if isinstance(f, frozen._LazyStdlibFinder))

    spec = lazy.find_spec("hywpy_zip_preloaded.extra", fake_path)

    target = cache / "python-lib-libv1"
    assert spec is not None
    assert spec.origin is not None
    assert Path(spec.origin) == target / "hywpy_zip_preloaded" / "extra.py"
    # The original __path__ list was updated in place for the in-flight import.
    assert fake_path == [str(target / "hywpy_zip_preloaded")]
    assert fake.__file__ == str(target / "hywpy_zip_preloaded" / "__init__.py")


def test_zip_bundle_reuses_cached_stdlib_without_lazy_finder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_zip_bundle(tmp_path)
    cache = tmp_path / "cache"
    _prepare_zip_runtime(monkeypatch)
    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True, cache_root=cache)
    lazy = next(f for f in sys.meta_path if isinstance(f, frozen._LazyStdlibFinder))
    lazy.find_spec("hywpy_zip_probe")

    # Simulate a second process start with the cache already populated.
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    monkeypatch.setattr(sys, "path", [])
    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True, cache_root=cache)

    target = cache / "python-lib-libv1"
    assert sys.path[0] == str(target)
    assert isinstance(sys.meta_path[0], frozen._BundledStdlibFinder)
    assert not any(isinstance(f, frozen._LazyStdlibFinder) for f in sys.meta_path)


def test_zip_bundle_corrupt_stdlib_archive_raises_e3005(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hywpy.errors import HywpyError

    base = _make_zip_bundle(tmp_path)
    (base / "python_lib.zip").write_bytes(b"broken")
    cache = tmp_path / "cache"
    _prepare_zip_runtime(monkeypatch)
    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True, cache_root=cache)
    lazy = next(f for f in sys.meta_path if isinstance(f, frozen._LazyStdlibFinder))

    with pytest.raises(HywpyError) as excinfo:
        lazy.find_spec("hywpy_zip_probe")

    assert excinfo.value.code == "E3005"
    assert "内置 Python 标准库" in excinfo.value.message
    assert "HYWPY_PYTHON_CACHE" in (excinfo.value.hint or "")
    assert not (cache / "python-lib-libv1").exists()
    assert not (cache / "python-lib-libv1.extracting").exists()


def test_zip_bundle_corrupt_tcl_archive_raises_e3005(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hywpy.errors import HywpyError

    base = _make_zip_bundle(tmp_path)
    (base / "tcl.zip").write_bytes(b"broken")
    cache = tmp_path / "cache"
    _prepare_zip_runtime(monkeypatch)
    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True, cache_root=cache)
    lazy = next(f for f in sys.meta_path if isinstance(f, frozen._LazyStdlibFinder))
    lazy.find_spec("hywpy_zip_probe")
    finder = sys.meta_path[0]

    with pytest.raises(HywpyError) as excinfo:
        finder.find_spec("tkinter")

    assert excinfo.value.code == "E3005"
    assert "内置 Tcl/Tk 数据" in excinfo.value.message
    assert not (cache / "tcl-tclv1").exists()


def test_zip_bundle_default_cache_root_uses_env_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _make_zip_bundle(tmp_path)
    override = tmp_path / "python-cache"
    _prepare_zip_runtime(monkeypatch)
    monkeypatch.setenv("HYWPY_PYTHON_CACHE", str(override))
    frozen.configure_frozen_runtime(bundle_dir=base, frozen=True)
    lazy = next(f for f in sys.meta_path if isinstance(f, frozen._LazyStdlibFinder))

    lazy.find_spec("hywpy_zip_probe")

    assert (override / "python-lib-libv1" / "hywpy_zip_probe.py").is_file()
