"""Lazy extraction of the g++ toolchain bundled into the frozen ``hywpy.exe``.

The standalone executable carries a compressed MSYS2 UCRT64 g++ toolchain
(``_MEIPASS/toolchain/toolchain.zip``).  On the first C++ compilation it is
extracted once into a persistent user cache directory; subsequent runs simply
prepend the cached ``bin`` directory to ``PATH`` so g++ (and the helper
processes it spawns) use the bundled compiler instead of relying on a system
installation.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from hywpy.errors import HywpyError

TOOLCHAIN_DIRNAME = "toolchain"
TOOLCHAIN_ARCHIVE = "toolchain.zip"
TOOLCHAIN_VERSION_FILE = "toolchain.version"
TOOLCHAIN_MARKER = ".complete"
DEFAULT_VERSION = "bundled"
CACHE_ENV_VAR = "HYWPY_TOOLCHAIN_CACHE"
_ACTIVE_TOOLCHAIN_ROOT: Path | None = None


def bundled_toolchain_dir() -> Path | None:
    """Return the bundled toolchain data directory in a frozen process."""
    if not getattr(sys, "frozen", False):
        return None
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass is None:
        return None
    candidate = Path(meipass) / TOOLCHAIN_DIRNAME
    return candidate if candidate.is_dir() else None


def ensure_bundled_toolchain(
    *,
    bundle_dir: str | Path | None = None,
    cache_root: str | Path | None = None,
    frozen: bool | None = None,
) -> Path | None:
    """Extract (if needed) and activate the bundled toolchain; return its root.

    Returns ``None`` when not running from the frozen executable or when no
    toolchain archive is bundled.  The extraction is cached persistently and
    keyed by the archive digest stored in ``toolchain.version``.
    """
    global _ACTIVE_TOOLCHAIN_ROOT
    if bundle_dir is None:
        is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
        if not is_frozen:
            return None
        base = bundled_toolchain_dir()
        if base is None:
            return None
    else:
        base = Path(bundle_dir)
    archive = base / TOOLCHAIN_ARCHIVE
    if not archive.is_file():
        return None

    version = _read_version(base / TOOLCHAIN_VERSION_FILE)
    cache = Path(cache_root) if cache_root is not None else _default_cache_root()
    target = cache / f"gcc-{version}"
    marker = target / TOOLCHAIN_MARKER
    if not (marker.is_file() and (target / "bin").is_dir()):
        _extract_archive(archive, target)
    _activate_toolchain(target)
    _ACTIVE_TOOLCHAIN_ROOT = target
    return target


def bundled_python_include_dir() -> Path | None:
    """Return the extracted Python ``Include`` directory of the active toolchain."""
    if _ACTIVE_TOOLCHAIN_ROOT is None:
        return None
    candidate = _ACTIVE_TOOLCHAIN_ROOT / "python-include"
    return candidate if candidate.is_dir() else None


def _read_version(path: Path) -> str:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        return DEFAULT_VERSION
    cleaned = "".join(char for char in raw if char.isalnum() or char in "-_.")[:32]
    return cleaned or DEFAULT_VERSION


def _default_cache_root() -> Path:
    override = os.environ.get(CACHE_ENV_VAR)
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "hywpy" / "toolchain"
    try:
        home = Path.home()
    except RuntimeError:  # pragma: no cover - defensive fallback
        home = Path(tempfile.gettempdir())
    return home / ".hywpy" / "toolchain"


def _extract_archive(archive: Path, target: Path) -> None:
    temporary = target.with_name(target.name + ".extracting")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if temporary.exists():
            shutil.rmtree(temporary)
        temporary.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(temporary)
        (temporary / TOOLCHAIN_MARKER).write_text("ok\n", encoding="utf-8")
        if target.exists():
            shutil.rmtree(target)
        temporary.rename(target)
    except (OSError, zipfile.BadZipFile) as exc:
        shutil.rmtree(temporary, ignore_errors=True)
        raise HywpyError(
            "E5002",
            f"无法解压内置 g++ 工具链: {exc}",
            hint="请检查缓存目录是否可写，或设置 HYWPY_TOOLCHAIN_CACHE 指向可写目录",
        ) from exc


def _activate_toolchain(root: Path) -> None:
    bin_dir = root / "bin"
    if not bin_dir.is_dir():
        return
    bin_text = str(bin_dir)

    def same_entry(left: str, right: str) -> bool:
        return os.path.normcase(os.path.normpath(left)) == os.path.normcase(os.path.normpath(right))

    current = os.environ.get("PATH", "")
    entries = [entry for entry in current.split(os.pathsep) if entry] if current else []
    if entries and same_entry(entries[0], bin_text):
        return
    rest = [entry for entry in entries if not same_entry(entry, bin_text)]
    os.environ["PATH"] = os.pathsep.join([bin_text, *rest])


__all__ = [
    "TOOLCHAIN_ARCHIVE",
    "TOOLCHAIN_DIRNAME",
    "TOOLCHAIN_VERSION_FILE",
    "bundled_python_include_dir",
    "bundled_toolchain_dir",
    "ensure_bundled_toolchain",
]
