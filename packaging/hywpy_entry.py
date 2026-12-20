"""Entry point used by PyInstaller to build the standalone hywpy executable."""

from hywpy.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
