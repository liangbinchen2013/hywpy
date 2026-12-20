"""Runtime bootstrap for the PyInstaller-packaged ``hywpy.exe``.

The frozen executable ships the complete CPython standard library
(``python_lib.zip``), the ``DLLs`` extension modules and Tcl/Tk data
(``tcl.zip``).  Both archives are extracted lazily into a persistent user
cache directory when first needed, so startup only extracts a handful of files
instead of thousands of standard-library files.  Already-imported stdlib
packages (for example ``logging`` or ``email`` loaded by PyInstaller startup
hooks) are redirected to the extracted library tree so all submodules resolve.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile
from collections.abc import Callable
from importlib.machinery import ModuleSpec, PathFinder
from pathlib import Path

from hywpy.errors import HywpyError

_DLL_HANDLES: list[object] = []
_REGISTERED_DLL_DIRS: set[str] = set()
_COMPLETE_MARKER = ".complete"
_LIB_ARCHIVE = "python_lib.zip"
_LIB_VERSION_FILE = "python_lib.version"
_TCL_ARCHIVE = "tcl.zip"
_TCL_VERSION_FILE = "tcl.version"
_DEFAULT_VERSION = "bundled"


def _is_tkinter_name(fullname: str) -> bool:
    return fullname in {"tkinter", "_tkinter"} or fullname.startswith("tkinter.")


class _BundledStdlibFinder:
    """Resolve standard-library modules from the extracted bundled ``Lib``.

    PyInstaller's frozen importer normally takes precedence over ``sys.path``
    and only contains modules referenced by hywpy itself. Placing this finder
    first lets user scripts import the complete bundled standard library (for
    example ``logging.handlers``) from the extracted library directory.
    """

    def __init__(
        self,
        lib_dir: Path,
        ensure_tcl: Callable[[], None] | None = None,
    ) -> None:
        self._lib_dir = str(lib_dir)
        self._lib_path = lib_dir.resolve()
        self._ensure_tcl = ensure_tcl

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
        if _is_tkinter_name(fullname) and self._ensure_tcl is not None:
            self._ensure_tcl()
        if path is None:
            return PathFinder.find_spec(fullname, [self._lib_dir], target)
        if not self._belongs_to_lib(path):
            return None
        return PathFinder.find_spec(fullname, path, target)


class _LazyStdlibFinder:
    """Extract the bundled Python stdlib archive on the first missing import."""

    def __init__(
        self,
        archive: Path,
        target_dir: Path,
        ensure_tcl: Callable[[], None] | None,
        on_ready: Callable[[], None],
    ) -> None:
        self._archive = archive
        self._target_dir = target_dir
        self._ensure_tcl = ensure_tcl
        self._on_ready = on_ready
        self._done = False
        self._stdlib_names: set[str] | None = None

    def _matches_stdlib(self, fullname: str) -> bool:
        if self._stdlib_names is None:
            try:
                with zipfile.ZipFile(self._archive) as bundle:
                    names: set[str] = set()
                    for entry in bundle.namelist():
                        parts = entry.split("/")
                        top = parts[0]
                        if not top:
                            continue
                        if len(parts) == 1:
                            if top.endswith(".py"):
                                names.add(top[:-3])
                        else:
                            names.add(top)
            except (OSError, zipfile.BadZipFile):
                # Let the extraction step report the corrupt archive clearly.
                return True
            self._stdlib_names = names
        return fullname.split(".", 1)[0] in self._stdlib_names

    def find_spec(
        self,
        fullname: str,
        path: list[str] | None = None,
        target: object | None = None,
    ) -> ModuleSpec | None:
        if self._done or not self._matches_stdlib(fullname):
            return None
        if _is_tkinter_name(fullname) and self._ensure_tcl is not None:
            self._ensure_tcl()
        self._extract()
        self._done = True
        if path is not None:
            spec = PathFinder.find_spec(fullname, path, target)
            if spec is not None:
                return spec
        return PathFinder.find_spec(fullname, [str(self._target_dir)], target)

    def _extract(self) -> None:
        _extract_archive(self._archive, self._target_dir, "内置 Python 标准库")
        self._on_ready()


def _read_version(path: Path) -> str:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        return _DEFAULT_VERSION
    cleaned = "".join(char for char in raw if char.isalnum() or char in "-_.")[:32]
    return cleaned or _DEFAULT_VERSION


def _default_cache_root() -> Path:
    override = os.environ.get("HYWPY_PYTHON_CACHE")
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "hywpy" / "python"
    try:
        home = Path.home()
    except RuntimeError:  # pragma: no cover - defensive fallback
        home = Path(tempfile.gettempdir())
    return home / ".hywpy" / "python"


def _extract_archive(archive: Path, target: Path, label: str) -> None:
    temporary = target.with_name(target.name + ".extracting")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if temporary.exists():
            shutil.rmtree(temporary)
        temporary.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(temporary)
        (temporary / _COMPLETE_MARKER).write_text("ok\n", encoding="utf-8")
        if target.exists():
            shutil.rmtree(target)
        temporary.rename(target)
    except (OSError, zipfile.BadZipFile) as exc:
        shutil.rmtree(temporary, ignore_errors=True)
        raise HywpyError(
            "E3005",
            f"无法解压{label}: {exc}",
            hint="请检查缓存目录是否可写，或设置 HYWPY_PYTHON_CACHE 指向可写目录",
        ) from exc


def _set_tcl_env(root: Path) -> None:
    for pattern, variable in (("tcl8.*", "TCL_LIBRARY"), ("tk8.*", "TK_LIBRARY")):
        for candidate in sorted(root.glob(pattern)):
            if candidate.is_dir():
                os.environ.setdefault(variable, str(candidate))
                break


def _configure_tcl(base: Path, cache_root: Path) -> Callable[[], None] | None:
    legacy = base / "tcl"
    if legacy.is_dir():
        _set_tcl_env(legacy)
        return None
    archive = base / _TCL_ARCHIVE
    if not archive.is_file():
        return None
    version = _read_version(base / _TCL_VERSION_FILE)
    target = cache_root / f"tcl-{version}"

    def ensure() -> None:
        marker = target / _COMPLETE_MARKER
        if not marker.is_file() or not target.is_dir():
            _extract_archive(archive, target, "内置 Tcl/Tk 数据")
        _set_tcl_env(target)

    if (target / _COMPLETE_MARKER).is_file():
        _set_tcl_env(target)
    return ensure


def _path_is_within(path: str | Path, root: Path) -> bool:
    try:
        candidate = Path(path).resolve()
    except OSError:
        return False
    return candidate == root or root in candidate.parents


def _repair_preloaded_stdlib_packages(lib_dir: Path) -> None:
    """Point already-imported stdlib packages at the extracted ``Lib`` tree.

    PyInstaller's startup hooks may import stdlib packages (for example
    ``logging`` or ``email``) from the PYZ archive before this bootstrap runs.
    Their fake ``__path__`` under ``_MEIPASS`` cannot resolve submodules that
    were not archived, so redirect those packages to their real bundled files.
    The path list is mutated in place so an import that is currently in
    progress (``logging.handlers``) picks up the updated search path.
    """
    lib_path = lib_dir.resolve()
    for name, module in list(sys.modules.items()):
        if not name or not hasattr(module, "__path__"):
            continue
        current = getattr(module, "__path__", None)
        if current is None:
            continue
        if any(_path_is_within(entry, lib_path) for entry in list(current)):
            continue
        candidate = lib_path.joinpath(*name.split("."))
        if not candidate.is_dir():
            continue
        if isinstance(current, list):
            current[:] = [str(candidate)]
        else:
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
        if spec is not None and isinstance(getattr(spec, "submodule_search_locations", None), list):
            try:
                spec.submodule_search_locations[:] = [str(candidate)]
            except (AttributeError, TypeError):
                pass


def _install_stdlib_finder(
    lib_dir: Path,
    ensure_tcl: Callable[[], None] | None,
) -> None:
    for existing in list(sys.meta_path):
        if isinstance(existing, _BundledStdlibFinder):
            sys.meta_path.remove(existing)
    sys.meta_path.insert(0, _BundledStdlibFinder(lib_dir, ensure_tcl))


def _reset_stdlib_finders() -> None:
    sys.meta_path[:] = [
        finder
        for finder in sys.meta_path
        if not isinstance(finder, (_BundledStdlibFinder, _LazyStdlibFinder))
    ]


def _activate_stdlib(lib_dir: Path, ensure_tcl: Callable[[], None] | None) -> None:
    lib_text = str(lib_dir)
    if lib_text not in sys.path:
        sys.path.insert(0, lib_text)
    _install_stdlib_finder(lib_dir, ensure_tcl)
    _repair_preloaded_stdlib_packages(lib_dir)


def configure_frozen_runtime(
    *,
    bundle_dir: str | Path | None = None,
    frozen: bool | None = None,
    cache_root: str | Path | None = None,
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
    cache = Path(cache_root) if cache_root is not None else _default_cache_root()

    ensure_tcl = _configure_tcl(base, cache)
    _reset_stdlib_finders()

    lib_dir = base / "Lib"
    if lib_dir.is_dir():
        _activate_stdlib(lib_dir, ensure_tcl)
    elif (base / _LIB_ARCHIVE).is_file():
        archive = base / _LIB_ARCHIVE
        version = _read_version(base / _LIB_VERSION_FILE)
        target = cache / f"python-lib-{version}"
        if (target / _COMPLETE_MARKER).is_file() and target.is_dir():
            _activate_stdlib(target, ensure_tcl)
        else:

            def on_ready() -> None:
                _activate_stdlib(target, ensure_tcl)

            sys.meta_path.append(_LazyStdlibFinder(archive, target, ensure_tcl, on_ready))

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
    return base


__all__ = ["configure_frozen_runtime"]
