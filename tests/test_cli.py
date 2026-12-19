"""Tests for the hywpy command-line interface."""

from __future__ import annotations

import subprocess
import sys

import pytest

from hywpy import __version__
from hywpy.cli import main


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])

    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == f"hywpy {__version__}"


def test_info_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["info"]) == 0

    out = capsys.readouterr().out
    assert f"hywpy     : {__version__}" in out
    assert "Python    :" in out
    assert "Executable:" in out
    assert "Platform  :" in out


def test_no_args_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "usage: hywpy" in capsys.readouterr().out


def test_module_entrypoint() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "hywpy", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert result.stdout.strip() == f"hywpy {__version__}"
