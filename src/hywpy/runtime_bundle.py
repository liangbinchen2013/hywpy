"""Stage a portable CPython runtime beside compiled C++-host executables.

The generated executable links against ``python313.dll`` and embeds Python
bytecode-free source; it still needs the CPython DLL, standard library and
extension modules at runtime.  Copying those files next to the executable makes
the compiled program runnable without Python on ``PATH`` or an installed Python.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import zipfile
from pathlib import Path

_RUNTIME_EXTRA_DLLS = ("python3.dll", "vcruntime140.dll", "vcruntime140_1.dll")
_EXCLUDED_STDLIB_DIRS = frozenset({"site-packages", "test"})
_EXCLUDED_STDLIB_SUFFIXES = frozenset({".pyc", ".pyo"})


def stage_python_runtime(output_dir: str | Path) -> Path | None:
    """Copy Python runtime files required by a compiled executable into ``output_dir``.

    Returns the staged output directory on Windows when runtime files were
    found, or ``None`` on other platforms / when no runtime could be located.
    """
    if sys.platform != "win32":
        return None
    out_dir = Path(output_dir)
    tag = f"{sys.version_info.major}{sys.version_info.minor}"
    frozen_base = _frozen_bundle_dir()
    base = Path(sys.base_prefix)
    source_root = frozen_base if frozen_base is not None else base

    dll = _find_case_insensitive(source_root, f"python{tag}.dll")
    if dll is None:
        return None
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        _copy_file_if_needed(dll, out_dir / f"python{tag}.dll")
        for name in _RUNTIME_EXTRA_DLLS:
            found = _find_case_insensitive(source_root, name)
            if found is None and frozen_base is not None:
                found = _find_case_insensitive(base, name)
            if found is not None:
                _copy_file_if_needed(found, out_dir / found.name)

        stdlib_zip = _stdlib_zip_source(frozen_base, base, tag)
        if stdlib_zip is not None:
            _copy_file_if_needed(stdlib_zip, out_dir / f"python{tag}.zip")

        dlls_source = source_root / "DLLs"
        if not dlls_source.is_dir():
            dlls_source = base / "DLLs"
        if dlls_source.is_dir():
            _copy_tree_if_needed(dlls_source, out_dir / "DLLs")

        tcl_dir = source_root / "tcl"
        if tcl_dir.is_dir():
            _copy_tree_if_needed(tcl_dir, out_dir / "tcl")
        else:
            tcl_zip = source_root / "tcl.zip"
            if tcl_zip.is_file():
                _extract_zip_if_needed(tcl_zip, out_dir / "tcl")

        (out_dir / f"python{tag}._pth").write_text(
            f"python{tag}.zip\n.\nDLLs\n",
            encoding="ascii",
            newline="\n",
        )
    except OSError:
        return None
    return out_dir


def _frozen_bundle_dir() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass is not None else None


def _stdlib_zip_source(frozen_base: Path | None, base: Path, tag: str) -> Path | None:
    if frozen_base is not None:
        bundled = frozen_base / "python_lib.zip"
        if bundled.is_file():
            return bundled
    return _ensure_development_stdlib_zip(base, tag)


def _ensure_development_stdlib_zip(base: Path, tag: str) -> Path | None:
    lib_dir = base / "Lib"
    if not lib_dir.is_dir():
        return None
    install_hash = hashlib.sha256(str(base.resolve()).encode("utf-8")).hexdigest()[:8]
    version_hash = hashlib.sha256(sys.version.encode("utf-8")).hexdigest()[:8]
    cache_dir = _runtime_cache_root()
    archive = cache_dir / f"python-lib-{tag}-{install_hash}-{version_hash}.zip"
    if archive.is_file():
        return archive
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        temporary = archive.with_name(archive.name + ".tmp")
        with zipfile.ZipFile(
            temporary,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
        ) as bundle:
            for path in sorted(lib_dir.rglob("*")):
                if not path.is_file():
                    continue
                relative = path.relative_to(lib_dir)
                if (
                    relative.parts[0] in _EXCLUDED_STDLIB_DIRS
                    or "__pycache__" in relative.parts
                    or path.suffix.lower() in _EXCLUDED_STDLIB_SUFFIXES
                ):
                    continue
                bundle.write(path, relative.as_posix())
        temporary.replace(archive)
    except (OSError, zipfile.BadZipFile):
        temporary.unlink(missing_ok=True)
        return None
    return archive if archive.is_file() else None


def _runtime_cache_root() -> Path:
    override = os.environ.get("HYWPY_PYTHON_CACHE")
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "hywpy" / "python"
    return Path.home() / ".hywpy" / "python"


def _find_case_insensitive(directory: Path, name: str) -> Path | None:
    direct = directory / name
    if direct.is_file():
        return direct
    lowered = name.lower()
    try:
        for entry in directory.iterdir():
            if entry.is_file() and entry.name.lower() == lowered:
                return entry
    except OSError:
        return None
    return None


def _copy_file_if_needed(source: Path, destination: Path) -> None:
    if destination.is_file() and destination.stat().st_size == source.stat().st_size:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def _copy_tree_if_needed(source: Path, destination: Path) -> None:
    if destination.exists():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination)


def _extract_zip_if_needed(archive: Path, destination: Path) -> None:
    if destination.exists():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".extracting")
    try:
        if temporary.exists():
            shutil.rmtree(temporary)
        temporary.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(temporary)
        temporary.rename(destination)
    except (OSError, zipfile.BadZipFile):
        shutil.rmtree(temporary, ignore_errors=True)


__all__ = ["stage_python_runtime"]
