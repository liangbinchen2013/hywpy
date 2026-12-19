"""Command-line interface for hywpy."""

from __future__ import annotations

import argparse
import platform
import sys
from collections.abc import Sequence

from hywpy import __version__


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hywpy",
        description="hywpy: an enhanced Python experience.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="command")

    subparsers.add_parser("info", help="show environment information").set_defaults(
        func=_cmd_info
    )

    return parser


def _cmd_info(_args: argparse.Namespace) -> int:
    print(f"hywpy     : {__version__}")
    print(f"Python    : {platform.python_version()} ({platform.python_implementation()})")
    print(f"Executable: {sys.executable}")
    print(f"Platform  : {platform.platform()}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the hywpy command-line interface."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
