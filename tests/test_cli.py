"""Tests for the hywpy command-line interface."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from hywpy import __version__
from hywpy.backends.cpp_backend import executable_suffix
from hywpy.cli import (
    _looks_like_cpp_host,
    _resolve_target,
    _run_process,
    _sanitize_runtime_message,
    main,
)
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


def test_check_cpp_host_valid(tmp_path, capsys):
    source = tmp_path / "embed.hywpy"
    source.write_text(
        "python '''\ndef greet():\n    return 'hi'\n'''\nint main() {\n    return 0;\n}\n",
        encoding="utf-8",
    )

    assert main(["check", "--host", "cpp", str(source)]) == 0

    out = capsys.readouterr().out
    assert "检查通过" in out
    assert "C++ 已转译为" in out
    assert "行 Python" in out
    assert sorted(path.name for path in tmp_path.iterdir()) == ["embed.hywpy"]


def test_check_cpp_host_reports_python_syntax_error(tmp_path, capsys):
    source = tmp_path / "broken.hywpy"
    source.write_text(
        "python '''\ndef broken(:\n    pass\n'''\nint main() { return 0; }\n",
        encoding="utf-8",
    )

    assert main(["check", "--host", "cpp", str(source)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[E1002]" in captured.err
    assert f"  --> {source}:2:" in captured.err


def test_check_cpp_host_requires_main(tmp_path, capsys):
    source = tmp_path / "nomain.hywpy"
    source.write_text("python '''\nprint('x')\n'''\nint helper() { return 0; }\n", encoding="utf-8")

    assert main(["check", "--host", "cpp", str(source)]) == 1

    err = capsys.readouterr().err
    assert "error[E1003]" in err
    assert "缺少 main()" in err


def test_check_uses_hyproj_cpp_host(tmp_path, capsys):
    source = tmp_path / "embed.hywpy"
    source.write_text(
        "python '''\ndef greet():\n    return 'hi'\n'''\nint main() { return 0; }\n",
        encoding="utf-8",
    )
    (tmp_path / ".hyproj").write_text(
        '[project]\nname = "embed"\nmode = "mixed"\nhost = "cpp"\n',
        encoding="utf-8",
    )

    assert main(["check", str(source)]) == 0
    out = capsys.readouterr().out
    assert "C++ 已转译为" in out
    assert "行 Python" in out


@requires_gpp
def test_check_pure_cpp_valid(tmp_path, capsys):
    source = tmp_path / "native.cpp"
    source.write_text("int main() { return 0; }\n", encoding="utf-8")

    assert main(["check", str(source)]) == 0

    out = capsys.readouterr().out
    assert "检查通过" in out
    assert "C++ 源文件" in out
    assert sorted(path.name for path in tmp_path.iterdir()) == ["native.cpp"]


def test_check_pure_cpp_missing_file(tmp_path, capsys):
    source = tmp_path / "missing.cpp"

    assert main(["check", str(source)]) == 1

    err = capsys.readouterr().err
    assert "error[E3001]" in err
    assert "源文件不存在" in err


def test_check_pure_cpp_missing_compiler(tmp_path, capsys):
    source = tmp_path / "native.cpp"
    source.write_text("int main() { return 0; }\n", encoding="utf-8")
    (tmp_path / ".hyproj").write_text(
        '[cpp]\ncompiler = "definitely-not-a-compiler++"\n',
        encoding="utf-8",
    )

    assert main(["check", str(source)]) == 1

    err = capsys.readouterr().err
    assert "error[E5002]" in err
    assert "找不到 C++ 编译器" in err


@requires_gpp
def test_e2e_pure_cpp_run_and_build(tmp_path, capsys):
    source = tmp_path / "app.cpp"
    source.write_text(
        "#include <iostream>\n"
        "int main(int argc, char** argv) {\n"
        '    std::cout << "hello " << (argc > 1 ? argv[1] : "nobody") << std::endl;\n'
        "    return argc > 2 ? 3 : 0;\n"
        "}\n",
        encoding="utf-8",
    )

    ran = _run_cli(tmp_path, "run", str(source), "world", "fail")

    assert ran.returncode == 3, ran.stderr
    assert ran.stdout.strip() == "hello world"
    assert not (tmp_path / ".hywpycache").exists()

    out = tmp_path / "dist"
    built = _run_cli(tmp_path, "build", str(source), "-o", str(out))

    assert built.returncode == 0, built.stderr
    assert "已构建" in built.stdout
    assert "可执行文件" in built.stdout
    executable = out / f"app{executable_suffix()}"
    assert executable.is_file()

    direct = subprocess.run(
        [str(executable), "direct"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert direct.returncode == 0, direct.stderr
    assert direct.stdout.strip() == "hello direct"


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
    assert not (project / ".hywpycache").exists()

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


def test_e2e_cpp_host_run_and_build(tmp_path):
    source = tmp_path / "app.hywpy"
    source.write_text(
        "const int N = 10;\n"
        "python '''\n"
        "def describe(data):\n"
        "    print(' '.join(str(x) for x in sorted(data, reverse=True)), flush=True)\n"
        "\n"
        "def scale(x):\n"
        "    return x * $N\n"
        "'''\n"
        "#include <iostream>\n"
        "#include <string>\n"
        "#include <vector>\n"
        "int main(int argc, char** argv) {\n"
        '    py::call("describe", std::vector<int>{3, 1, 4, 1, 5});\n'
        '    std::cout << py::call("scale", 5).cast<int>() << std::endl;\n'
        "    if (argc > 1) {\n"
        "        std::cout << argv[1] << std::endl;\n"
        "    }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )

    ran = _run_cli(tmp_path, "run", "--host", "cpp", str(source), "hello")

    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.splitlines() == ["5 4 3 1 1", "50", "hello"]
    assert not (tmp_path / ".hywpycache").exists()

    out = tmp_path / "dist"
    built = _run_cli(tmp_path, "build", "--host", "cpp", str(source), "-o", str(out))

    assert built.returncode == 0, built.stderr
    assert "已构建" in built.stdout
    assert "main.py" in built.stdout
    entry = out / "main.py"
    assert entry.is_file()
    assert (out / "main.py.map").is_file()
    assert not (out / f"app{executable_suffix()}").exists()
    transpiled = entry.read_text(encoding="utf-8")
    assert "import sys as _hywpy_sys" in transpiled
    assert "argc = __import__('builtins').len(_hywpy_sys.argv)" in transpiled
    assert "argv = _hywpy_sys.argv" in transpiled
    assert "describe([3, 1, 4, 1, 5])" in transpiled
    assert "scale(5)" in transpiled

    direct = subprocess.run(
        [sys.executable, str(entry), "world"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert direct.returncode == 0, direct.stderr
    assert direct.stdout.splitlines() == ["5 4 3 1 1", "50", "world"]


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


INLINE_DEF_CPP = """\
#include <iostream>

int main() {
    def add(a, b):            // ← Python 的 def，C++ 不认识
        return a + b
    std::cout << add(3, 5);
    return 0;
}
"""


def test_inline_python_def_in_cpp_file_is_autodetected(tmp_path, capsys):
    source = tmp_path / "inline.cpp"
    source.write_text(INLINE_DEF_CPP, encoding="utf-8")

    assert main(["check", str(source)]) == 0
    assert "C++ 已转译为" in capsys.readouterr().out

    result = _run_cli(tmp_path, "run", str(source))
    assert result.returncode == 0, result.stderr
    assert result.stdout == "8"


def test_e2e_cpp_host_transpiles_variables_and_increments(tmp_path, capsys):
    source = tmp_path / "counter.hywpy"
    source.write_text(
        "#include <iostream>\n"
        "\n"
        "int main() {\n"
        "    def add(a, b):\n"
        "        return a + b\n"
        "    a = 0\n"
        "    a++\n"
        "    a--\n"
        "    a++\n"
        "    std::cout << a << std::endl;\n"
        "    std::cout << add(3, 5) << std::endl;\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )

    assert main(["check", "--host", "cpp", str(source)]) == 0
    assert "C++ 已转译为" in capsys.readouterr().out

    out = tmp_path / "out"
    assert main(["build", "--host", "cpp", str(source), "-o", str(out)]) == 0
    capsys.readouterr()
    transpiled = (out / "main.py").read_text(encoding="utf-8")
    assert "def add(a, b):" in transpiled
    assert "a = 0" in transpiled
    assert "a += 1" in transpiled
    assert "a -= 1" in transpiled

    result = _run_cli(tmp_path, "run", "--host", "cpp", str(source))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["1", "8"]


def test_check_cpp_host_reports_transpiler_error(tmp_path, capsys):
    source = tmp_path / "broken_cpp.hywpy"
    source.write_text(
        "int main() {\n    if (true) {\n        std::cout << 1;\n    }\n",
        encoding="utf-8",
    )

    assert main(["check", "--host", "cpp", str(source)]) == 1

    err = capsys.readouterr().err
    assert "error[E1003]" in err
    assert "缺少匹配的 '}'" in err
    assert "int main() {" in err


def test_python_internal_command_runs_script(tmp_path):
    (tmp_path / "helper.py").write_text("VALUE = 'ok'\n", encoding="utf-8")
    script = tmp_path / "script.py"
    script.write_text(
        "import sys, helper\nprint(helper.VALUE, sys.argv[1])\n",
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "_python", "script.py", "arg")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok arg"


def test_python_internal_command_propagates_exit_code(tmp_path):
    script = tmp_path / "exit.py"
    script.write_text("raise SystemExit(3)\n", encoding="utf-8")

    result = _run_cli(tmp_path, "_python", "exit.py")

    assert result.returncode == 3


def test_python_internal_command_is_hidden_from_help(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    assert "_python" not in capsys.readouterr().out


def test_frozen_run_uses_internal_python_command(tmp_path, monkeypatch):
    script = tmp_path / "script.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    captured: list[list[str]] = []

    def fake_run(command, *, check=False):
        captured.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr("hywpy.cli.subprocess.run", fake_run)

    assert main(["run", str(script), "x"]) == 0
    assert captured == [[sys.executable, "_python", str(script), "x"]]


def test_run_process_returns_exit_code_when_frozen(monkeypatch):
    captured: list[list[str]] = []

    def fake_run(command, *, check=False):
        captured.append(command)
        return subprocess.CompletedProcess(command, 5)

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr("hywpy.cli.subprocess.run", fake_run)

    assert _run_process(["prog", "--x"]) == 5
    assert captured == [["prog", "--x"]]


def test_run_process_returns_exit_code_when_not_frozen(monkeypatch):
    captured: list[list[str]] = []

    def fake_run(command, *, check=False):
        captured.append(command)
        return subprocess.CompletedProcess(command, 7)

    monkeypatch.setattr("hywpy.cli.subprocess.run", fake_run)

    assert _run_process(["prog"]) == 7
    assert captured == [["prog"]]


CPP_LOOKALIKE_HYWP = """\
#incldue <iostream>
int main(){
    a = 0
    std::cin >> a;
    a = a + 15
    std::cout << a;
}
"""


def test_unpinned_cpp_host_hywpy_is_autodetected(tmp_path, capsys):
    source = tmp_path / "main.hywpy"
    source.write_text(CPP_LOOKALIKE_HYWP, encoding="utf-8")

    config, host = _resolve_target(source, None)
    assert config is None
    assert host == "cpp"
    assert _looks_like_cpp_host(source) is True

    assert main(["check", str(source)]) == 0
    assert "C++ 已转译为" in capsys.readouterr().out

    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, "-m", "hywpy", "run", str(source)],
        input="27\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=tmp_path,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "42"


def test_autodetection_ignores_cpp_inside_python_comments_and_strings(tmp_path):
    source = tmp_path / "script.hywpy"
    source.write_text(
        "# include <iostream>\n"
        "# if only this were C++\n"
        "def add(a, b):\n"
        "    return a + b\n"
        "label = 'int main() { std::cout << x; }'\n"
        "print(add(1, 2))\n",
        encoding="utf-8",
    )

    config, host = _resolve_target(source, None)
    assert config is None
    assert host == "python"
    assert _looks_like_cpp_host(source) is False


def test_explicit_host_python_disables_autodetection(tmp_path, capsys):
    source = tmp_path / "main.hywpy"
    source.write_text(CPP_LOOKALIKE_HYWP, encoding="utf-8")

    config, host = _resolve_target(source, "python")
    assert config is None
    assert host == "python"

    assert main(["check", "--host", "python", str(source)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[E1002]" in captured.err


def test_explicit_python_host_config_disables_autodetection(tmp_path):
    source = tmp_path / "main.hywpy"
    source.write_text(CPP_LOOKALIKE_HYWP, encoding="utf-8")
    (tmp_path / ".hyproj").write_text('[project]\nhost = "python"\n', encoding="utf-8")

    config, host = _resolve_target(source, None)
    assert config is not None
    assert config.host_explicit is True
    assert host == "python"


def test_omitted_config_host_still_autodetects_cpp(tmp_path):
    source = tmp_path / "main.hywpy"
    source.write_text(CPP_LOOKALIKE_HYWP, encoding="utf-8")
    (tmp_path / ".hyproj").write_text('[project]\nname = "demo"\n', encoding="utf-8")

    config, host = _resolve_target(source, None)
    assert config is not None
    assert config.host_explicit is False
    assert host == "cpp"

    (tmp_path / ".hyproj").write_text('[project]\nmode = "python"\n', encoding="utf-8")
    config, host = _resolve_target(source, None)
    assert config is not None and config.mode == "python"
    assert host == "python"


@requires_gpp
def test_compile_cpp_host_to_exe(tmp_path, capsys):
    source = tmp_path / "counter.hywpy"
    source.write_text(
        "#include <iostream>\n"
        "int main() {\n"
        "    a = 0\n"
        "    std::cin >> a;\n"
        "    a = a + 15\n"
        "    std::cout << a;\n"
        "}\n",
        encoding="utf-8",
    )
    out = tmp_path / "compiled"

    assert main(["compile", str(source), "-o", str(out)]) == 0

    stdout = capsys.readouterr().out
    assert "已编译" in stdout
    assert "C++ 源文件" in stdout
    executable = out / f"counter{executable_suffix()}"
    assert executable.is_file()
    assert (out / "counter.cpp").is_file()
    completed = subprocess.run(
        [str(executable)],
        input="27\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=tmp_path,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "42"


@requires_gpp
def test_compile_pure_cpp_to_exe(tmp_path, capsys):
    source = tmp_path / "native.cpp"
    source.write_text(
        '#include <iostream>\nint main() { std::cout << "native"; return 0; }\n',
        encoding="utf-8",
    )
    out = tmp_path / "native_out"

    assert main(["compile", str(source), "-o", str(out)]) == 0

    assert "已编译" in capsys.readouterr().out
    executable = out / f"native{executable_suffix()}"
    completed = subprocess.run(
        [str(executable)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=tmp_path,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "native"


def test_compile_rejects_python_host(tmp_path, capsys):
    source = tmp_path / "script.py"
    source.write_text("print('hello')\n", encoding="utf-8")

    assert main(["compile", str(source)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[E3005]" in captured.err
    assert "仅支持 C++" in captured.err


def test_run_cleans_hywpycache_and_legacy_hywcache(tmp_path):
    source = tmp_path / "main.hywpy"
    source.write_text(CPP_LOOKALIKE_HYWP, encoding="utf-8")
    legacy = tmp_path / ".hywcache"
    legacy.mkdir()
    (legacy / "stale.txt").write_text("old", encoding="utf-8")

    completed = subprocess.run(
        [sys.executable, "-m", "hywpy", "run", str(source)],
        input="27\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=tmp_path,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "42"
    assert not (tmp_path / ".hywpycache").exists()
    assert not legacy.exists()
    assert source.is_file()


def test_run_cleans_cache_after_nonzero_exit(tmp_path):
    source = tmp_path / "exit.hywpy"
    source.write_text(
        'int main() {\n    std::cout << "bye" << std::endl;\n    return 3;\n}\n',
        encoding="utf-8",
    )

    completed = subprocess.run(
        [sys.executable, "-m", "hywpy", "run", str(source)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=tmp_path,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
    )

    assert completed.returncode == 3, completed.stderr
    assert completed.stdout == "bye\n"
    assert not (tmp_path / ".hywpycache").exists()


@requires_gpp
def test_compile_cpp_host_with_braced_python_def(tmp_path, capsys):
    source = tmp_path / "add.hywpy"
    source.write_text(
        "#include <iostream>\n"
        "def add(a, b) {\n"
        "    return a + b\n"
        "}\n"
        "int main() {\n"
        "    x = 0\n"
        "    std::cin >> x;\n"
        "    std::cout << add(x, 5) << std::endl;\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    out = tmp_path / "compiled"

    assert main(["compile", str(source), "-o", str(out)]) == 0
    capsys.readouterr()

    executable = out / f"add{executable_suffix()}"
    completed = subprocess.run(
        [str(executable)],
        input="37\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=tmp_path,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "42\n"


NATIVE_OI_SOURCE = """\
#include <bits/stdc++.h>
using namespace std;

struct Node {
    int value;
};

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    vector<int> a = {4, 1, 3, 2, 5};
    sort(a.begin(), a.end());
    a.insert(a.begin(), 0);
    int *p = new int(a.back() - a[1]);
    *p += 1;
    priority_queue<int> pq;
    for (int x : a) {
        if (x > 0) pq.push(x * 2);
    }
    Node node{a[1]};
    map<string, vector<int>> mp;
    mp["sorted"] = a;
    auto it = lower_bound(a.begin(), a.end(), 4);
    int found = (it != a.end() ? *it : -1);
    cout << *p << ' ' << pq.top() << ' ' << node.value << ' '
         << mp["sorted"].size() << ' ' << found << '\\n';
    int sum = 0;
    while (!pq.empty()) {
        sum += pq.top();
        pq.pop();
    }
    cout << sum << '\\n';
    delete p;
    return 0;
}
"""


@requires_gpp
def test_native_oi_hywpy_supports_stl_pointers_and_structs(tmp_path):
    source = tmp_path / "oi.hywpy"
    source.write_text(NATIVE_OI_SOURCE, encoding="utf-8")

    checked = _run_cli(tmp_path, "check", str(source))
    assert checked.returncode == 0, checked.stderr
    assert "C++ 源文件" in checked.stdout

    explicit = _run_cli(tmp_path, "check", "--host", "cpp", str(source))
    assert explicit.returncode == 0, explicit.stderr
    assert "C++ 源文件" in explicit.stdout

    ran = _run_cli(tmp_path, "run", str(source))
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.splitlines() == ["5 10 1 6 4", "30"]
    assert not (tmp_path / ".hywpycache").exists()

    out = tmp_path / "compiled"
    compiled = _run_cli(tmp_path, "compile", str(source), "-o", str(out))
    assert compiled.returncode == 0, compiled.stderr
    executable = out / f"oi{executable_suffix()}"
    assert executable.is_file()
    assert sorted(path.name for path in out.iterdir()) == [executable.name]

    standalone = tmp_path / "standalone"
    standalone.mkdir()
    copied = standalone / executable.name
    shutil.copy2(executable, copied)
    env = {**os.environ, "PATH": r"C:\Windows\System32;C:\Windows"}
    completed = subprocess.run(
        [str(copied)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=standalone,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == ["5 10 1 6 4", "30"]

    built = _run_cli(tmp_path, "build", str(source), "-o", str(tmp_path / "built"))
    assert built.returncode == 0, built.stderr
    assert (tmp_path / "built" / f"oi{executable_suffix()}").is_file()


@requires_gpp
def test_native_oi_cpp_stl_with_pop_insert_stays_native(tmp_path):
    source = tmp_path / "oi.cpp"
    source.write_text(NATIVE_OI_SOURCE, encoding="utf-8")

    result = _run_cli(tmp_path, "run", str(source))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["5 10 1 6 4", "30"]


@requires_gpp
def test_native_cpp_compile_failure_reports_e5001(tmp_path):
    source = tmp_path / "broken.cpp"
    source.write_text(
        "#include <iostream>\nint main() { int *p = nullptr; return *p + missing; }\n",
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "check", str(source))
    assert result.returncode == 1
    assert "error[E5001]" in result.stderr
    assert "missing" in result.stderr


@requires_gpp
def test_run_dialect_function_updates_top_level_variable(tmp_path):
    source = tmp_path / "graph.hywpy"
    source.write_text(
        "#include <iostream>\n"
        "int edge_cnt = 0\n"
        "head = []\n"
        "def add_edge(u, v) {\n"
        "    head.append(-1)\n"
        "    edge_cnt = edge_cnt + 1\n"
        '    std::cout << u << "->" << v << ":" << edge_cnt << " "\n'
        "}\n"
        "int main() {\n"
        "    add_edge(1, 2)\n"
        "    add_edge(2, 3)\n"
        '    std::cout << "done"\n'
        "    return 0\n"
        "}\n",
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "run", str(source))

    assert result.returncode == 0, result.stderr
    assert result.stdout == "1->2:1 2->3:2 done"
    assert not (tmp_path / ".hywpycache").exists()


@requires_gpp
def test_run_dialect_python_colon_for_loop(tmp_path):
    source = tmp_path / "loop.hywpy"
    source.write_text(
        "#include <bits/stdc++.h>\n"
        "using namespace std;\n"
        "int main(){\n"
        "    a = 15\n"
        "    int sum = 0;\n"
        "    cin >> a;\n"
        "    for i in range(1,a):\n"
        "        sum += i;\n"
        "    cout << sum << '\\n';\n"
        "}\n",
        encoding="utf-8",
    )

    completed = subprocess.run(
        [sys.executable, "-m", "hywpy", "run", str(source)],
        input="6\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=tmp_path,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "15\n"
    assert not (tmp_path / ".hywpycache").exists()


def test_run_reports_friendly_python_runtime_error(tmp_path):
    script = tmp_path / "broken.py"
    script.write_text("value = missing_name + 1\n", encoding="utf-8")

    result = _run_cli(tmp_path, "run", str(script))

    assert result.returncode == 1
    assert "error[E6001]" in result.stderr
    assert "NameError" in result.stderr
    assert "missing_name" in result.stderr
    assert "Traceback" not in result.stderr
    assert str(tmp_path) not in result.stderr


def test_run_dialect_runtime_error_is_friendly_and_cleans_cache(tmp_path):
    source = tmp_path / "bad_runtime.hywpy"
    source.write_text(
        "#include <iostream>\n"
        "int main() {\n"
        "    a = 1\n"
        "    std::cout << a / missing << std::endl;\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "run", str(source))

    assert result.returncode == 1
    assert "error[E6001]" in result.stderr
    assert "NameError" in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / ".hywpycache").exists()


def test_empty_or_include_only_unpinned_hywpy_reports_missing_main(tmp_path, capsys):
    for name, content in (
        ("empty.hywpy", ""),
        ("only_include.hywpy", "#include <iostream>\n"),
    ):
        source = tmp_path / name
        source.write_text(content, encoding="utf-8")

        assert main(["check", str(source)]) == 1
        err = capsys.readouterr().err
        assert "error[E1003]" in err
        assert "缺少 main()" in err

        result = _run_cli(tmp_path, "run", str(source))
        assert result.returncode == 1
        assert "error[E1003]" in result.stderr
        assert "缺少 main()" in result.stderr


def test_unmatched_parenthesis_diagnostic_distinguishes_bracket_types(tmp_path):
    source = tmp_path / "bad_paren.hywpy"
    source.write_text(
        "#include <iostream>\n"
        "int main() {\n"
        "    a = 1\n"
        "    if (a > 0) {\n"
        "        b = (1 +\n"
        "    }\n"
        "    std::cout << a << std::endl\n"
        "}\n",
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "check", str(source))

    assert result.returncode == 1
    assert "error[E1003]" in result.stderr
    assert "圆括号 '(' 未闭合" in result.stderr
    assert "遇到 '}'" in result.stderr
    assert "bad_paren.hywpy:5:13" in result.stderr


def test_sanitize_runtime_message_removes_cache_extension_paths():
    message = (
        "cannot import name 'a' from '_hywpy_ext' "
        "(C:\\\\Users\\\\x\\\\.hywpycache\\\\build\\\\nsnest\\\\_hywpy_ext.cp313-win_amd64.pyd)"
    )

    cleaned = _sanitize_runtime_message(message)

    assert ".hywpycache" not in cleaned
    assert "cannot import name 'a' from '_hywpy_ext'" in cleaned

    generic = "failed in C:\\\\work\\\\.hywpycache\\\\build\\\\x\\\\main.py"
    assert ".hywpycache" not in _sanitize_runtime_message(generic)


def test_run_hides_cache_paths_from_runtime_errors(tmp_path):
    script = tmp_path / "bad_import.py"
    script.write_text(
        "raise ImportError(\"cannot import name 'a' from '_hywpy_ext' "
        '(C:\\\\work\\\\.hywpycache\\\\build\\\\x\\\\_hywpy_ext.pyd)")\n',
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "run", str(script))

    assert result.returncode == 1
    assert "error[E6001]" in result.stderr
    assert "ImportError" in result.stderr
    assert ".hywpycache" not in result.stderr


@requires_gpp
def test_python_host_nested_namespace_exports_submodules_and_flat_alias(tmp_path):
    source = tmp_path / "nested_ns.hywpy"
    source.write_text(
        "cpp '''\n"
        "namespace a {\n"
        "    namespace b {\n"
        "        int f(int x) { return x + 100; }\n"
        "    }\n"
        "}\n"
        "'''\n"
        "print(a.b.f(1), a.f(1), f(1))\n",
        encoding="utf-8",
    )

    result = _run_cli(tmp_path, "run", str(source))

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "101 101 101"
