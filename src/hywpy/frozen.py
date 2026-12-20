"""Runtime bootstrap for the PyInstaller-packaged ``hywpy.exe``.

The frozen executable ships the complete CPython standard library under
``_MEIPASS/Lib`` together with the ``DLLs`` extension modules and Tcl/Tk data.
This module exposes those bundled directories to the embedded interpreter so
user Python scripts and C++-host transpiled programs work on machines without
a system Python installation.
"""

from __future__ import annotations

import os
import sys
from importlib.machinery import ModuleSpec, PathFinder
from pathlib import Path

_DLL_HANDLES: list[object] = []
_REGISTERED_DLL_DIRS: set[str] = set()


class _BundledStdlibFinder:
    """Resolve standard-library modules from the bundled ``Lib`` directory.

    PyInstaller's frozen importer normally takes precedence over ``sys.path``
    and only contains modules referenced by hywpy itself. Placing this finder
    first lets user scripts import the complete bundled standard library (for
    example ``logging.handlers``) from ``_MEIPASS/Lib``.
    """

    def __init__(self, lib_dir: Path) -> None:
        self._lib_dir = str(lib_dir)
        self._lib_path = lib_dir.resolve()

    def _belongs_to_lib(self, path: list[str] | None) -> bool:
        if not path:
            return False
        for entry in path:
            try:
                candidate = Path(entry).resolve()
            except OSError:
                continue
            if candidate == self._lib_path or self._lib_path in candidate.parents:
                return True
        return False

    def find_spec(
        self,
        fullname: str,
        path: list[str] | None = None,
        target: object | None = None,
    ) -> ModuleSpec | None:
        if path is None:
            return PathFinder.find_spec(fullname, [self._lib_dir], target)
        if not self._belongs_to_lib(path):
            return None
        return PathFinder.find_spec(fullname, path, target)


def _path_is_within(path: str | Path, root: Path) -> bool:
    try:
        candidate = Path(path).resolve()
    except OSError:
        return False
    return candidate == root or root in candidate.parents


def _repair_preloaded_stdlib_packages(lib_dir: Path) -> None:
    """Point already-imported stdlib packages at the bundled ``Lib`` tree.

    PyInstaller's startup hooks may import stdlib packages (for example
    ``logging`` or ``email``) from the PYZ archive before this bootstrap runs.
    Their fake ``__path__`` under ``_MEIPASS`` cannot resolve submodules that
    were not archived, so redirect those packages to their real bundled files.
    """
    lib_path = lib_dir.resolve()
    for name, module in list(sys.modules.items()):
        if not name or not hasattr(module, "__path__"):
            continue
        current = list(getattr(module, "__path__", None) or [])
        if any(_path_is_within(entry, lib_path) for entry in current):
            continue
        candidate = lib_path.joinpath(*name.split("."))
        if not candidate.is_dir():
            continue
        try:
            module.__path__ = [str(candidate)]  # type: ignore[attr-defined]
        except (AttributeError, TypeError):
            continue
        init_file = candidate / "__init__.py"
        if init_file.is_file():
            try:
                module.__file__ = str(init_file)  # type: ignore[attr-defined]
            except (AttributeError, TypeError):
                pass
        spec = getattr(module, "__spec__", None)
        if spec is not None:
            try:
                spec.submodule_search_locations = [str(candidate)]
            except (AttributeError, TypeError):
                pass


def _install_stdlib_finder(lib_dir: Path) -> None:
    for existing in list(sys.meta_path):
        if isinstance(existing, _BundledStdlibFinder):
            sys.meta_path.remove(existing)
    sys.meta_path.insert(0, _BundledStdlibFinder(lib_dir))


def configure_frozen_runtime(
    *,
    bundle_dir: str | Path | None = None,
    frozen: bool | None = None,
) -> Path | None:
    """Expose bundled stdlib, extension modules and Tcl/Tk in a frozen process.

    Returns the bundle directory when configured, or ``None`` for a regular
    (non-frozen) Python process. The function is idempotent.
    """
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if not is_frozen:
        return None
    if bundle_dir is not None:
        base = Path(bundle_dir)
    else:
        meipass = getattr(sys, "_MEIPASS", None)
        base = Path(meipass) if meipass is not None else Path(sys.executable).parent

    lib_dir = base / "Lib"
    if lib_dir.is_dir():
        lib_text = str(lib_dir)
        if lib_text not in sys.path:
            sys.path.insert(0, lib_text)
        _install_stdlib_finder(lib_dir)
        _repair_preloaded_stdlib_packages(lib_dir)

    dll_dir = base / "DLLs"
    if dll_dir.is_dir():
        dll_text = str(dll_dir)
        if dll_text not in sys.path:
            sys.path.append(dll_text)

    add_dll_directory = getattr(os, "add_dll_directory", None)
    if add_dll_directory is not None:
        for directory in (base, dll_dir):
            if not directory.is_dir():
                continue
            key = str(directory.resolve())
            if key in _REGISTERED_DLL_DIRS:
                continue
            try:
                _DLL_HANDLES.append(add_dll_directory(key))
            except OSError:
                continue
            _REGISTERED_DLL_DIRS.add(key)

    tcl_root = base / "tcl"
    if tcl_root.is_dir():
        for pattern, variable in (("tcl8.*", "TCL_LIBRARY"), ("tk8.*", "TK_LIBRARY")):
            for candidate in sorted(tcl_root.glob(pattern)):
                if candidate.is_dir():
                    os.environ.setdefault(variable, str(candidate))
                    break
    return base


__all__ = ["configure_frozen_runtime"]
