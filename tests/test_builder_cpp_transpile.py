"""Tests for the C++-host -> Python transpile builder pipeline."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hywpy.builder import (
    build_cpp_transpiled,
    check_cpp_transpiled,
    compile_cpp_transpiled,
)
from hywpy.config import CppConfig, ProjectConfig
from hywpy.errors import HywpyError

SIMPLE_SOURCE = """\
#include <iostream>

int main() {
    a = 0
    a++
    a++
    std::cout << a << std::endl;
    return 0;
}
"""


def _write(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    return path


def _run_entry(entry: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(entry), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_check_cpp_transpiled_returns_generated_without_artifacts(tmp_path: Path) -> None:
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)

    result = check_cpp_transpiled(source)

    assert result.source_path == source
    assert "a = 0" in result.generated.source
    assert "a += 1" in result.generated.source
    assert "print(a)" in result.generated.source
    assert len(result.generated.line_map) == len(result.generated.source.splitlines())
    assert sorted(path.name for path in tmp_path.iterdir()) == ["counter.hywpy"]


def test_check_cpp_transpiled_missing_main_raises_e1003(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "nomain.hywpy",
        "python '''\nprint('hi')\n'''\nint helper() { return 1; }\n",
    )

    with pytest.raises(HywpyError) as excinfo:
        check_cpp_transpiled(source)

    assert excinfo.value.code == "E1003"
    assert "缺少 main()" in excinfo.value.message


def test_check_cpp_transpiled_maps_inline_def_syntax_error(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "bad_inline.hywpy",
        "#include <iostream>\n"  # line 1
        "int main() {\n"  # line 2
        "    def add(a, b):\n"  # line 3
        "        return a +\n"  # line 4
        "    std::cout << add(3, 5) << std::endl;\n"  # line 5
        "    return 0;\n"  # line 6
        "}\n",  # line 7
    )

    with pytest.raises(HywpyError) as excinfo:
        check_cpp_transpiled(source)

    error = excinfo.value
    assert error.code == "E1002"
    assert error.span is not None
    assert error.span.file == str(source)
    assert error.span.line == 4
    assert error.span.source_line == "        return a +"
    assert "转译为 Python" in (error.hint or "")
    diagnostic = error.format()
    assert f"{source}:4:" in diagnostic
    assert "^^^^" in diagnostic or "^" in diagnostic


def test_check_cpp_transpiled_maps_python_block_syntax_error(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "bad_block.hywpy",
        "#include <iostream>\n"  # line 1
        "python '''\n"  # line 2
        "def broken(:\n"  # line 3
        "    pass\n"  # line 4
        "'''\n"  # line 5
        "int main() { return 0; }\n",  # line 6
    )

    with pytest.raises(HywpyError) as excinfo:
        check_cpp_transpiled(source)

    error = excinfo.value
    assert error.code == "E1002"
    assert error.span is not None
    assert error.span.line == 3
    assert error.span.source_line == "def broken(:"
    assert f"{source}:3:" in error.format()


def test_check_cpp_transpiled_reports_transpiler_error_span(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "unclosed.hywpy",
        "int main() {\n    if (true) {\n        std::cout << 1;\n    }\n",
    )

    with pytest.raises(HywpyError) as excinfo:
        check_cpp_transpiled(source)

    error = excinfo.value
    assert error.code == "E1003"
    assert error.span is not None
    assert error.span.line == 1
    assert "缺少匹配的 '}'" in error.message
    assert f"{source}:1:12" in error.format()


def test_check_cpp_transpiled_handles_interpolated_python_blocks(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "scaled.hywpy",
        "const int N = 3;\n"
        "python '''\n"
        "def scale(x):\n"
        "    return x * $N\n"
        "'''\n"
        "int main() {\n"
        '    std::cout << py::call("scale", 5).cast<int>() << std::endl;\n'
        "    return 0;\n"
        "}\n",
    )

    result = check_cpp_transpiled(source)
    entry = tmp_path / "out" / "main.py"
    out = tmp_path / "out"
    built = build_cpp_transpiled(source, output_dir=out)

    assert "return x * 3" in result.generated.source
    assert "scale(5)" in built.generated.source
    assert _run_entry(entry).stdout == "15\n"


def test_build_cpp_transpiled_writes_entry_and_source_map(tmp_path: Path) -> None:
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)
    out = tmp_path / "artifacts"

    result = build_cpp_transpiled(source, output_dir=out)

    assert result.cache_hit is False
    assert result.entry_path == out / "main.py"
    assert result.source_map_path == out / "main.py.map"
    assert result.entry_path.is_file()
    assert result.source_map_path.is_file()
    assert result.entry_path.read_text(encoding="utf-8") == result.generated.source
    payload = json.loads(result.source_map_path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["source"] == str(source)
    assert payload["lines"] == list(result.generated.line_map)
    completed = _run_entry(result.entry_path)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "2\n"


def test_build_cpp_transpiled_uses_cache_and_invalidates_on_change(tmp_path: Path) -> None:
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)
    cache = tmp_path / ".hywpycache"

    first = build_cpp_transpiled(source, output_dir=tmp_path / "out1", cache_dir=cache)
    assert first.cache_hit is False
    assert first.cache_key is not None
    assert _run_entry(first.entry_path).stdout == "2\n"

    second = build_cpp_transpiled(source, output_dir=tmp_path / "out2", cache_dir=cache)
    assert second.cache_hit is True
    assert second.cache_key == first.cache_key
    assert second.check is None
    assert second.generated.source == first.generated.source
    assert second.generated.line_map == first.generated.line_map
    assert _run_entry(second.entry_path).stdout == "2\n"

    changed_source = SIMPLE_SOURCE.replace("a++\n    a++", "a += 5")
    source.write_text(changed_source, encoding="utf-8")
    third = build_cpp_transpiled(source, output_dir=tmp_path / "out3", cache_dir=cache)
    assert third.cache_hit is False
    assert third.cache_key != second.cache_key
    assert _run_entry(third.entry_path).stdout == "5\n"


def test_build_cpp_transpiled_rebuilds_after_corrupt_or_missing_cache(tmp_path: Path) -> None:
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)
    cache = tmp_path / ".hywpycache"
    first = build_cpp_transpiled(source, output_dir=tmp_path / "out1", cache_dir=cache)
    assert first.cache_key is not None
    entry_dir = cache / first.cache_key

    (entry_dir / "main.py").unlink()
    second = build_cpp_transpiled(source, output_dir=tmp_path / "out2", cache_dir=cache)
    assert second.cache_hit is False
    assert second.entry_path.is_file()

    (entry_dir / "manifest.json").write_text("{broken", encoding="utf-8")
    third = build_cpp_transpiled(source, output_dir=tmp_path / "out3", cache_dir=cache)
    assert third.cache_hit is False
    assert _run_entry(third.entry_path).stdout == "2\n"


def test_build_cpp_transpiled_rejects_invalid_source_before_writing(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "bad.hywpy",
        "int main() {\n    def broken(a):\n        return a +\n    return 0;\n}\n",
    )
    out = tmp_path / "out"

    with pytest.raises(HywpyError) as excinfo:
        build_cpp_transpiled(source, output_dir=out)

    assert excinfo.value.code == "E1002"
    assert not out.exists()


def test_build_cpp_transpiled_cache_key_includes_config(tmp_path: Path) -> None:
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)
    cache = tmp_path / ".hywpycache"
    config_a = ProjectConfig(root=tmp_path, cpp=ProjectConfig().cpp)
    config_b = ProjectConfig(root=tmp_path, cpp=CppConfig(flags=("-O0",)))

    first = build_cpp_transpiled(
        source,
        output_dir=tmp_path / "out1",
        config=config_a,
        cache_dir=cache,
    )
    second = build_cpp_transpiled(
        source,
        output_dir=tmp_path / "out2",
        config=config_b,
        cache_dir=cache,
    )

    assert first.cache_key != second.cache_key
    assert second.cache_hit is False


def _run_exe(executable: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(executable), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_compile_cpp_transpiled_embeds_script_and_runs(tmp_path: Path) -> None:
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)
    out = tmp_path / "artifacts"

    result = compile_cpp_transpiled(source, output_dir=out)

    assert result.compiled is not None
    assert result.executable_path.is_file()
    assert result.cpp_source_path == out / "counter.cpp"
    assert "py::exec(" in result.cpp_source_path.read_text(encoding="utf-8")
    assert "a = 0" in result.generated.source
    assert "a += 1" in result.generated.source
    completed = _run_exe(result.executable_path)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "2\n"


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_compile_cpp_transpiled_handles_stdin_and_arguments(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "io.hywpy",
        "#include <iostream>\n"
        "int main(int argc, char** argv) {\n"
        "    int a = 0;\n"
        "    std::string word;\n"
        "    std::cin >> a >> word;\n"
        '    std::cout << word << ":" << a << ":" << argc << std::endl;\n'
        "    return 0;\n"
        "}\n",
    )
    result = compile_cpp_transpiled(source, output_dir=tmp_path / "out")

    completed = _run_exe(result.executable_path, "arg", stdin="7 hello\n")

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "hello:7:2\n"


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_compile_cpp_transpiled_uses_cache_and_invalidates_on_change(tmp_path: Path) -> None:
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)
    cache = tmp_path / ".hywpycache"

    first = compile_cpp_transpiled(source, output_dir=tmp_path / "out1", cache_dir=cache)
    assert first.cache_hit is False
    assert first.cache_key is not None
    assert first.executable_path.is_file()

    second = compile_cpp_transpiled(source, output_dir=tmp_path / "out2", cache_dir=cache)
    assert second.cache_hit is True
    assert second.cache_key == first.cache_key
    assert second.compiled is None
    assert second.check is None
    assert second.executable_path.is_file()
    assert _run_exe(second.executable_path).stdout == "2\n"

    source.write_text(SIMPLE_SOURCE.replace("a++\n    a++", "a += 5"), encoding="utf-8")
    third = compile_cpp_transpiled(source, output_dir=tmp_path / "out3", cache_dir=cache)
    assert third.cache_hit is False
    assert third.cache_key != second.cache_key
    assert _run_exe(third.executable_path).stdout == "5\n"


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_compile_cpp_transpiled_recovers_from_missing_cached_artifacts(tmp_path: Path) -> None:
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)
    cache = tmp_path / ".hywpycache"
    first = compile_cpp_transpiled(source, output_dir=tmp_path / "out1", cache_dir=cache)
    assert first.cache_key is not None
    (cache / first.cache_key / first.executable_path.name).unlink()

    second = compile_cpp_transpiled(source, output_dir=tmp_path / "out2", cache_dir=cache)

    assert second.cache_hit is False
    assert second.check is not None
    assert _run_exe(second.executable_path).stdout == "2\n"


def test_compile_cpp_transpiled_validates_python_before_compiling(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "bad.hywpy",
        "int main() {\n    def add(a, b):\n        return a +\n    return 0;\n}\n",
    )
    out = tmp_path / "out"

    with pytest.raises(HywpyError) as excinfo:
        compile_cpp_transpiled(source, output_dir=out)

    assert excinfo.value.code == "E1002"
    assert not out.exists()


def test_compile_cpp_transpiled_stages_portable_python_runtime(tmp_path: Path) -> None:
    if sys.platform != "win32":
        pytest.skip("portable Windows runtime layout is Windows-specific")
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)
    out = tmp_path / "out"

    result = compile_cpp_transpiled(source, output_dir=out)

    tag = f"{sys.version_info.major}{sys.version_info.minor}"
    assert (out / f"python{tag}.dll").is_file()
    assert (out / f"python{tag}.zip").is_file()
    assert (out / f"python{tag}._pth").read_text(encoding="ascii") == (
        f"python{tag}.zip\n.\nDLLs\n"
    )
    assert (out / "DLLs").is_dir()
    assert _run_exe(result.executable_path).stdout == "2\n"


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_compile_cpp_transpiled_propagates_exit_code_and_arguments(tmp_path: Path) -> None:
    source = _write(
        tmp_path,
        "exit.hywpy",
        "#include <iostream>\n"
        "int main(int argc, char** argv) {\n"
        "    std::cout << argv[1] << std::endl;\n"
        "    return 3;\n"
        "}\n",
    )
    result = compile_cpp_transpiled(source, output_dir=tmp_path / "out")

    completed = _run_exe(result.executable_path, "hello")

    assert completed.returncode == 3
    assert completed.stdout == "hello\n"


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_compiled_exe_runs_without_python_on_path(tmp_path: Path) -> None:
    if sys.platform != "win32":
        pytest.skip("portable Windows runtime layout is Windows-specific")
    source = _write(tmp_path, "counter.hywpy", SIMPLE_SOURCE)
    result = compile_cpp_transpiled(source, output_dir=tmp_path / "out")
    windows = os.environ.get("SystemRoot", r"C:\Windows")
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in {"PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"}
    }
    env["PATH"] = os.pathsep.join([os.path.join(windows, "System32"), windows])

    completed = subprocess.run(
        [str(result.executable_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=env,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "2\n"
