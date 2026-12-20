"""Stage a minimal standalone MSYS2 UCRT64 g++ toolchain for hywpy.exe.

The staged directory keeps the original ``ucrt64`` prefix layout (``bin``,
``include``, ``lib``, ``x86_64-w64-mingw32``) so g++ finds its headers,
assembler, linker and runtime libraries relative to its own executable.
The result is written as a compressed ``toolchain.zip`` plus a small version
file; ``hywpy.exe`` extracts it lazily into a user cache directory on first
C++ compilation.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import zipfile
from pathlib import Path

TOOLCHAIN_DLLS = (
    "libgcc_s_seh-1.dll",
    "libgmp-10.dll",
    "libiconv-2.dll",
    "libintl-8.dll",
    "libisl-23.dll",
    "libmpc-3.dll",
    "libmpfr-6.dll",
    "libwinpthread-1.dll",
    "libzstd.dll",
    "zlib1.dll",
)

GCC_REQUIRED_FILES = (
    "cc1plus.exe",
    "collect2.exe",
    "crtbegin.o",
    "crtend.o",
    "crtfastmath.o",
    "libgcc.a",
    "libgcc_eh.a",
    "libgcov.a",
    "liblto_plugin.dll",
)
GCC_OPTIONAL_FILES = ("lto-wrapper.exe", "liblto_plugin.dll.a")

TARGET_BIN_FILES = ("as.exe", "ld.exe", "ld.bfd.exe")

INCLUDE_SUBDIRS = ("c++", "sys", "sec_api", "psdk_inc", "wrl", "gdiplus")
EXCLUDED_HEADER_SUFFIXES = {".idl", ".tlb"}

REQUIRED_LIBS = (
    "libstdc++.a",
    "libmingw32.a",
    "libmingwex.a",
    "libmsvcrt.a",
    "libucrt.a",
    "libucrtbase.a",
    "libkernel32.a",
    "libadvapi32.a",
    "libshell32.a",
    "libuser32.a",
    "libpthread.a",
)
OPTIONAL_LIBS = (
    "libstdc++.dll.a",
    "libgcc_s.a",
    "libatomic.a",
    "libgomp.a",
    "libssp.a",
    "libsupc++.a",
    "libmsvcrt-os.a",
    "libucrtbased.a",
    "libwinpthread.a",
    "libgdi32.a",
    "libcomdlg32.a",
    "libole32.a",
    "liboleaut32.a",
    "libuuid.a",
    "libws2_32.a",
    "libwsock32.a",
    "libbcrypt.a",
    "libntdll.a",
    "libcrypt32.a",
    "libwinmm.a",
    "libcomctl32.a",
    "librpcrt4.a",
    "libshlwapi.a",
    "libiphlpapi.a",
    "libversion.a",
    "libuserenv.a",
    "libsetupapi.a",
    "libdbghelp.a",
    "libpsapi.a",
    "libsecur32.a",
    "libnetapi32.a",
    "libwtsapi32.a",
    "libwinhttp.a",
    "libwininet.a",
    "libwinspool.a",
    "libimm32.a",
    "libwldap32.a",
    "libnormaliz.a",
    "libatomic.dll.a",
)


def _find_gpp(explicit: str | None) -> Path:
    if explicit:
        candidate = Path(explicit)
        if not candidate.is_file():
            raise FileNotFoundError(f"g++ executable not found: {candidate}")
        return candidate.resolve()
    located = shutil.which("g++")
    if not located:
        raise FileNotFoundError("g++ not found on PATH; install MSYS2 UCRT64 g++ first")
    return Path(located).resolve()


def _find_gcc_dir(prefix: Path) -> Path:
    candidates = sorted((prefix / "lib" / "gcc").glob("*/*/cc1plus.exe"))
    if not candidates:
        raise FileNotFoundError(f"cc1plus.exe not found under {prefix / 'lib' / 'gcc'}")
    return candidates[0].parent


def _copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def stage_toolchain(
    gpp: Path,
    staging_dir: Path,
    archive_path: Path,
    version_path: Path,
    *,
    python_include: Path | None = None,
) -> str:
    prefix = gpp.parent.parent
    gcc_dir = _find_gcc_dir(prefix)
    triplet = gcc_dir.parent.name
    target_dir = prefix / triplet
    include_dir = prefix / "include"
    lib_dir = prefix / "lib"
    if not include_dir.is_dir() or not lib_dir.is_dir():
        raise FileNotFoundError(f"{prefix} does not look like an MSYS2 UCRT64 g++ prefix")

    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    stage = staging_dir.resolve()
    (stage / "bin").mkdir(parents=True)

    # g++ driver and the runtime DLLs needed by g++, cc1plus, as and ld.
    _copy_file(gpp, stage / "bin" / gpp.name)
    for name in TOOLCHAIN_DLLS:
        source = prefix / "bin" / name
        if not source.is_file():
            raise FileNotFoundError(f"toolchain DLL not found: {source}")
        _copy_file(source, stage / "bin" / name)

    # Compiler proper and GCC runtime libraries/headers.
    gcc_destination = stage / "lib" / "gcc" / triplet / gcc_dir.name
    gcc_destination.mkdir(parents=True, exist_ok=True)
    for name in GCC_REQUIRED_FILES:
        source = gcc_dir / name
        if not source.is_file():
            raise FileNotFoundError(f"GCC support file not found: {source}")
        _copy_file(source, gcc_destination / name)
    for name in GCC_OPTIONAL_FILES:
        source = gcc_dir / name
        if source.is_file():
            _copy_file(source, gcc_destination / name)
    for subdir in ("include", "include-fixed"):
        source = gcc_dir / subdir
        if source.is_dir():
            shutil.copytree(source, gcc_destination / subdir)

    # Binutils used by the driver (assembler, linker and linker scripts).
    for name in TARGET_BIN_FILES:
        source = target_dir / "bin" / name
        if not source.is_file():
            if name == "ld.bfd.exe":
                continue
            raise FileNotFoundError(f"binutils executable not found: {source}")
        _copy_file(source, stage / triplet / "bin" / name)
    if (target_dir / "lib").is_dir():
        shutil.copytree(target_dir / "lib", stage / triplet / "lib")

    # C / C++ / Win32 headers. .idl/.tlb files are Windows SDK IDL artifacts
    # not needed for C++ compilation and would add ~11 MB.
    for entry in include_dir.iterdir():
        if entry.is_file():
            if entry.suffix.lower() in EXCLUDED_HEADER_SUFFIXES:
                continue
            _copy_file(entry, stage / "include" / entry.name)
        elif entry.is_dir() and entry.name in INCLUDE_SUBDIRS:
            shutil.copytree(entry, stage / "include" / entry.name)

    # CRT startup objects, C++ runtime and Windows import libraries.
    for source in sorted(lib_dir.glob("*.o")):
        _copy_file(source, stage / "lib" / source.name)
    for name in REQUIRED_LIBS:
        source = lib_dir / name
        if not source.is_file():
            raise FileNotFoundError(f"runtime library not found: {source}")
        _copy_file(source, stage / "lib" / name)
    for name in OPTIONAL_LIBS:
        source = lib_dir / name
        if source.is_file():
            _copy_file(source, stage / "lib" / name)

    # Python headers needed to compile pybind11 extensions are bundled inside
    # the lazily extracted toolchain cache as well.
    if python_include is not None:
        if not (python_include / "Python.h").is_file():
            raise FileNotFoundError(f"Python headers not found: {python_include}")
        shutil.copytree(python_include, stage / "python-include")

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        archive_path,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
    ) as bundle:
        for item in sorted(stage.rglob("*")):
            if item.is_file():
                bundle.write(item, item.relative_to(stage).as_posix())

    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()[:12]
    version_path.parent.mkdir(parents=True, exist_ok=True)
    version_path.write_text(digest + "\n", encoding="utf-8", newline="\n")
    return digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpp", default=None, help="Path to MSYS2 UCRT64 g++ (default: PATH)")
    parser.add_argument("--staging-dir", default="build/toolchain-staging")
    parser.add_argument("--zip", dest="archive", default="build/toolchain.zip")
    parser.add_argument("--version-file", default="build/toolchain.version")
    parser.add_argument(
        "--python-include",
        default=None,
        help="Python Include directory to bundle as python-include/",
    )
    parser.add_argument("--keep-staging", action="store_true")
    args = parser.parse_args(argv)

    try:
        gpp = _find_gpp(args.gpp)
        staging = Path(args.staging_dir)
        python_include = Path(args.python_include) if args.python_include else None
        digest = stage_toolchain(
            gpp,
            staging,
            Path(args.archive),
            Path(args.version_file),
            python_include=python_include,
        )
    except (OSError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    archive_path = Path(args.archive)
    size_mb = archive_path.stat().st_size / 1024 / 1024
    if not args.keep_staging:
        shutil.rmtree(staging, ignore_errors=True)
    print(f"Toolchain archive: {archive_path} ({size_mb:.1f} MB, version {digest})")
    print(f"Toolchain version file: {args.version_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
