"""Content-hash build cache stored under ``.hywpycache``."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping
from pathlib import Path

from hywpy import __version__
from hywpy.backends.cpp_backend import extension_suffix
from hywpy.bridge.binding_gen import DEFAULT_MODULE_NAME
from hywpy.config import CppConfig, ProjectConfig

CACHE_DIRNAME = ".hywpycache"
MANIFEST_FILENAME = "manifest.json"
MANIFEST_VERSION = 1


def compute_cache_key(
    *,
    source_path: str | Path,
    source_bytes: bytes,
    config: ProjectConfig | None = None,
    base_dir: str | Path | None = None,
    module_name: str = DEFAULT_MODULE_NAME,
    host: str = "python",
) -> str:
    """Hash everything that can change the generated build artifacts."""
    cpp = config.cpp if config is not None else CppConfig()
    payload = {
        "schema": MANIFEST_VERSION,
        "hywpy": __version__,
        "host": host,
        "source_path": str(source_path),
        "source_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "module_name": module_name,
        "base_dir": str(Path(base_dir).resolve()) if base_dir is not None else "",
        "extension_suffix": extension_suffix(),
        "cpp": {
            "standard": cpp.standard,
            "compiler": cpp.compiler,
            "flags": list(cpp.flags),
            "includes": list(cpp.includes),
        },
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def cache_entry_dir(cache_root: str | Path, key: str) -> Path:
    return Path(cache_root) / key


def store_build(
    cache_root: str | Path,
    key: str,
    *,
    files: Mapping[str, Path],
    manifest: Mapping[str, object],
) -> Path:
    """Copy build artifacts into the cache and write the manifest last."""
    entry_dir = cache_entry_dir(cache_root, key)
    entry_dir.mkdir(parents=True, exist_ok=True)
    for name, source in files.items():
        _validate_name(name)
        shutil.copy2(source, entry_dir / name)
    payload: dict[str, object] = {
        "version": MANIFEST_VERSION,
        "key": key,
        **manifest,
        "files": list(files),
    }
    (entry_dir / MANIFEST_FILENAME).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return entry_dir


def restore_build(
    cache_root: str | Path,
    key: str,
    output_dir: str | Path,
) -> dict[str, object] | None:
    """Restore cached artifacts into ``output_dir``; return the manifest or ``None``."""
    entry_dir = cache_entry_dir(cache_root, key)
    manifest_path = entry_dir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if (
        not isinstance(manifest, dict)
        or manifest.get("version") != MANIFEST_VERSION
        or manifest.get("key") != key
    ):
        return None
    files = manifest.get("files")
    if not isinstance(files, list) or not all(isinstance(name, str) for name in files):
        return None
    try:
        for name in files:
            _validate_name(name)
            if not (entry_dir / name).is_file():
                return None
    except ValueError:
        return None

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in files:
        shutil.copy2(entry_dir / name, out_dir / name)
    return manifest


def _validate_name(name: str) -> None:
    if not name or name in {".", ".."} or Path(name).name != name:
        raise ValueError(f"invalid cache artifact name: {name!r}")


__all__ = [
    "CACHE_DIRNAME",
    "MANIFEST_FILENAME",
    "MANIFEST_VERSION",
    "cache_entry_dir",
    "compute_cache_key",
    "restore_build",
    "store_build",
]
