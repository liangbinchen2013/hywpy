"""Pack a directory into a deflated zip archive plus content version file."""

from __future__ import annotations

import argparse
import hashlib
import sys
import zipfile
from pathlib import Path


def pack_directory(source_dir: Path, archive_path: Path, version_path: Path) -> str:
    if not source_dir.is_dir():
        raise FileNotFoundError(f"source directory not found: {source_dir}")
    files = sorted(
        item for item in source_dir.rglob("*") if item.is_file() and "__pycache__" not in item.parts
    )
    if not files:
        raise FileNotFoundError(f"source directory is empty: {source_dir}")
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        archive_path,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
    ) as archive:
        for item in files:
            archive.write(item, item.relative_to(source_dir).as_posix())
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()[:12]
    version_path.parent.mkdir(parents=True, exist_ok=True)
    version_path.write_text(digest + "\n", encoding="utf-8", newline="\n")
    return digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Directory to archive")
    parser.add_argument("--zip", dest="archive", required=True, help="Output zip path")
    parser.add_argument("--version-file", required=True, help="Output content version file")
    args = parser.parse_args(argv)
    try:
        digest = pack_directory(Path(args.source), Path(args.archive), Path(args.version_file))
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    size_mb = Path(args.archive).stat().st_size / 1024 / 1024
    print(f"Archive: {args.archive} ({size_mb:.1f} MB, version {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
