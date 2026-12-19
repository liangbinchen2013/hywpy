"""Tests for the hywpy command-line interface."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from hywpy import __version__
from hywpy.cli import main
from hywpy.config import load_config

requires_gpp = pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")


def _run_cli(cwd, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-m", "hywpy", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=cwd,
        env=env,
    )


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


def test_new_creates_project_scaffold(tmp_path, capsys):
    target = tmp_path / "demo"

    assert main(["new", str(target)]) == 0

    out = capsys.readouterr().out
    assert "已创建项目 'demo'" in out
    assert (target / ".hyproj").is_file()
    assert (target / "include" / ".gitkeep").is_file()
    sample = (target / "main.hywpy").read_text(encoding="utf-8")
    assert "cpp '''" in sample
    assert "sort_desc" in sample
    config = load_config(target / ".hyproj")
    assert config.name == "demo"
    assert config.mode == "mixed"
    assert config.host == "python"
    assert config.cpp.includes == ("./include",)


def test_new_rejects_existing_directory(tmp_path, capsys):
    target = tmp_path / "demo"
    target.mkdir()

    assert main(["new", str(target)]) == 1

    err = capsys.readouterr().err
    assert "error[E3006]" in err
    assert "目标路径已存在" in err


def test_check_valid_hybrid_module(tmp_path, capsys):
    source = tmp_path / "ok.hywpy"
    source.write_text(
        "cpp '''\nint add(int a, int b) { return a + b; }\n'''\nprint(add(1, 2))\n",
        encoding="utf-8",
    )

    assert main(["check", str(source)]) == 0

    out = capsys.readouterr().out
    assert "检查通过" in out
    assert "1 个 C++ 函数" in out
    assert sorted(path.name for path in tmp_path.iterdir()) == ["ok.hywpy"]


def test_check_reports_bridge_error_with_caret(tmp_path, capsys):
    source = tmp_path / "bad.hywpy"
    source.write_text("cpp '''\nint* get() { return nullptr; }\n'''\n", encoding="utf-8")

    assert main(["check", str(source)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[E4001]" in captured.err
    assert f"  --> {source}:2:1" in captured.err
    assert "^^^" in captured.err
    assert "= 提示:" in captured.err


def test_check_reports_interpolation_error(tmp_path, capsys):
    source = tmp_path / "interp.hywpy"
    source.write_text("cpp '''\nint f() { return $MISSING; }\n'''\n", encoding="utf-8")

    assert main(["check", str(source)]) == 1

    err = capsys.readouterr().err
    assert "error[E2001]" in err
    assert "未声明的宿主变量 'MISSING'" in err
    assert f"  --> {source}:2:18" in err
    assert "^" * len("$MISSING") in err


def test_check_pure_python(tmp_path, capsys):
    good = tmp_path / "good.py"
    good.write_text("print('ok')\n", encoding="utf-8")
    bad = tmp_path / "bad.py"
    bad.write_text("def broken(:\n    pass\n", encoding="utf-8")

    assert main(["check", str(good)]) == 0
    assert "检查通过" in capsys.readouterr().out

    assert main(["check", str(bad)]) == 1
    err = capsys.readouterr().err
    assert "error[E1002]" in err
    assert f"  --> {bad}:1:" in err


def test_check_rejects_cpp_host(capsys):
    assert main(["check", "--host", "cpp", "anything.hywpy"]) == 1
    err = capsys.readouterr().err
    assert "error[E3005]" in err
    assert "C++ 宿主模式尚未实现" in err


def test_build_writes_entry_and_source_map(tmp_path, capsys):
    source = tmp_path / "plain.hywpy"
    source.write_text("print('hello')\n", encoding="utf-8")
    out = tmp_path / "artifacts"

    assert main(["build", str(source), "-o", str(out)]) == 0

    assert "已构建" in capsys.readouterr().out
    assert (out / "main.py").read_text(encoding="utf-8") == "print('hello')\n"
    assert '"lines": [' in (out / "main.py.map").read_text(encoding="utf-8")


def test_run_pure_python_forwards_arguments(tmp_path):
    script = tmp_path / "script.py"
    script.write_text("import sys\nprint(sys.argv[1:])\n", encoding="utf-8")

    result = _run_cli(tmp_path, "run", "script.py", "alpha", "beta")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "['alpha', 'beta']"


@requires_gpp
def test_e2e_new_project_run_and_build(tmp_path):
    created = _run_cli(tmp_path, "new", "demo")
    assert created.returncode == 0, created.stderr
    project = tmp_path / "demo"

    ran = _run_cli(project, "run", "main.hywpy")

    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.splitlines() == ["7", "[5, 4, 3, 1, 1]"]
    assert (project / ".hywpycache").is_dir()

    built_out = tmp_path / "dist"
    built = _run_cli(project, "build", "main.hywpy", "-o", str(built_out))

    assert built.returncode == 0, built.stderr
    assert (built_out / "main.py").is_file()
    assert (built_out / "main.py.map").is_file()
    assert any(path.name.startswith("_hywpy_ext") for path in built_out.iterdir())


@requires_gpp
def test_e2e_run_interpolated_block(tmp_path):
    source = tmp_path / "scale.hywpy"
    source.write_text(
        "N = 10\ncpp '''\nint scale(int x) { return x * $N; }\n'''\nprint(scale(5))\n",
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "run", str(source))

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "50"


@requires_gpp
def test_e2e_check_reports_diagnostic_to_stderr(tmp_path):
    source = tmp_path / "bad.hywpy"
    source.write_text("cpp '''\nint* get() { return nullptr; }\n'''\n", encoding="utf-8")

    result = _run_cli(tmp_path, "check", str(source))

    assert result.returncode == 1
    assert result.stdout == ""
    assert "error[E4001]" in result.stderr
    assert "  --> " in result.stderr
    assert "^" in result.stderr
    assert "= 提示:" in result.stderr
