"""Entry point used by PyInstaller to build the standalone hywpy executable."""

from hywpy.frozen import configure_frozen_runtime

configure_frozen_runtime()

from hywpy.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
