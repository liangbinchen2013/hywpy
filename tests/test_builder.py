import json
import shutil
import subprocess
import sys

import pytest

from hywpy.builder import (
    build_cpp_executable,
    build_module,
    check_cpp_host,
    check_module,
    prepare_pure_python,
)
from hywpy.errors import HywpyError
from hywpy.frontend.interpolation import interpolate_module
from hywpy.frontend.parser import parse

HYBRID_SOURCE = """\
N = 10

cpp '''
int add(int a, int b) { return a + b; }
int scale(int x) { return x * $N; }
'''

print(add(3, 4))
print(scale(5))
"""


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_check_module_generates_entry_without_artifacts(tmp_path):
    source = _write(tmp_path, "math.hywpy", HYBRID_SOURCE)

    result = check_module(source)

    assert result.bindings.exported_names == ("add", "scale")
    assert "return x * 10;" in result.bindings.cpp_source
    assert result.generated.imported_names == ("add", "scale")
    assert "from _hywpy_ext import add, scale  # hywpy bridge" in result.generated.source
    listed = {path.name for path in tmp_path.iterdir()}
    assert listed == {"math.hywpy"}


def test_check_module_reports_bridge_error_at_original_span(tmp_path):
    source = _write(
        tmp_path,
        "bad.hywpy",
        "x = 1\n\ncpp '''\nint* get() { return nullptr; }\n'''\n",
    )

    with pytest.raises(HywpyError) as excinfo:
        check_module(source)

    error = excinfo.value
    assert error.code == "E4001"
    assert (error.span.line, error.span.column) == (4, 1)


def test_check_module_interpolation_mapping(tmp_path):
    source = _write(tmp_path, "interp.hywpy", "N = 3\ncpp '''\nint f() { return $N; }\n'''\n")
    module = parse(source.read_text(encoding="utf-8"), filename=str(source))

    mapping = interpolate_module(module)

    assert len(mapping) == 1
    assert next(iter(mapping.values())) == "\nint f() { return 3; }\n"


def test_check_module_reports_undeclared_interpolation_variable(tmp_path):
    source = _write(tmp_path, "bad_var.hywpy", "cpp '''\nint f() { return $MISSING; }\n'''\n")

    with pytest.raises(HywpyError) as excinfo:
        check_module(source)

    error = excinfo.value
    assert error.code == "E2001"
    assert (error.span.line, error.span.column) == (2, 18)


def test_check_module_reports_python_syntax_error(tmp_path):
    source = _write(tmp_path, "bad_py.hywpy", "x = 1\nif x\n    pass\n")

    with pytest.raises(HywpyError) as excinfo:
        check_module(source)

    error = excinfo.value
    assert error.code == "E1002"
    assert error.span.line == 2
    assert error.span.source_line == "if x"
    assert "Python 语法错误" in error.message


def test_check_module_maps_syntax_error_after_block_to_original_line(tmp_path):
    source = _write(
        tmp_path,
        "bad_after.hywpy",
        "cpp '''\nint add(int a, int b) { return a + b; }\n'''\nif True\n    print(1)\n",
    )

    with pytest.raises(HywpyError) as excinfo:
        check_module(source)

    error = excinfo.value
    assert error.code == "E1002"
    assert error.span.line == 4
    assert error.span.source_line == "if True"


def test_build_module_without_cpp_blocks_writes_entry_and_map(tmp_path):
    source = _write(tmp_path, "plain.hywpy", "print('hello')\n")
    out = tmp_path / "out"

    result = build_module(source, output_dir=out)

    assert result.compiled is None
    assert result.entry_path.read_text(encoding="utf-8") == "print('hello')\n"
    payload = json.loads(result.source_map_path.read_text(encoding="utf-8"))
    assert payload["lines"] == [1]
    assert payload["source"] == str(source)


def test_prepare_pure_python_reads_source_with_identity_map(tmp_path):
    source = _write(tmp_path, "script.py", "a = 1\nprint(a)\n")

    generated = prepare_pure_python(source)

    assert generated.source == "a = 1\nprint(a)\n"
    assert generated.line_map == (1, 2)
    assert generated.imported_names == ()


def test_prepare_pure_python_reports_syntax_error(tmp_path):
    source = _write(tmp_path, "broken.py", "def f(:\n    pass\n")

    with pytest.raises(HywpyError) as excinfo:
        prepare_pure_python(source)

    error = excinfo.value
    assert error.code == "E1002"
    assert error.span.line == 1
    assert error.span.file == str(source)


def test_prepare_pure_python_missing_file(tmp_path):
    with pytest.raises(HywpyError) as excinfo:
        prepare_pure_python(tmp_path / "missing.py")

    assert excinfo.value.code == "E3001"


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_build_module_compiles_and_runs_hybrid_program(tmp_path):
    source = _write(tmp_path, "math.hywpy", HYBRID_SOURCE)
    out = tmp_path / "out"

    result = build_module(source, output_dir=out)

    assert result.compiled is not None
    assert result.compiled.output_path.exists()
    assert result.entry_path.exists()
    assert result.source_map_path.exists()
    payload = json.loads(result.source_map_path.read_text(encoding="utf-8"))
    assert len(payload["lines"]) == len(HYBRID_SOURCE.splitlines())
    completed = subprocess.run(
        [sys.executable, str(result.entry_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        cwd=out,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == ["7", "50"]


CPP_HOST_SOURCE = """\
#include <iostream>
#include <vector>

python '''
def process(data):
    return sorted(data, reverse=True)

def scale(x):
    return x * $N
'''

const int N = 10;

int main() {
    std::vector<int> v{3, 1, 4, 1, 5};
    auto result = py::call("process", v);
    for (int x : result) std::cout << x << " ";
    std::cout << std::endl;
    std::cout << py::call("scale", 5).cast<int>() << std::endl;
    return 0;
}
"""


def test_check_cpp_host_interpolates_and_renames_main(tmp_path):
    source = _write(tmp_path, "host.hywpy", CPP_HOST_SOURCE)

    result = check_cpp_host(source)

    assert "return x * 10" in result.embed.embedded_script
    assert result.embed.host_main_params == 0
    assert "int hywpy_host_main()" in result.embed.cpp_source
    assert "return x * 10" in result.embed.cpp_source
    assert {path.name for path in tmp_path.iterdir()} == {"host.hywpy"}


def test_check_cpp_host_reports_embedded_python_syntax_error(tmp_path):
    source = _write(
        tmp_path,
        "bad.hywpy",
        "python '''\ndef broken(:\n    pass\n'''\nint main() { return 0; }\n",
    )
    with pytest.raises(HywpyError) as excinfo:
        check_cpp_host(source)
    error = excinfo.value
    assert error.code == "E1002"
    assert error.span is not None
    assert error.span.line == 2
    assert error.span.source_line == "def broken(:"
    assert error.hint is not None and "Python" in error.hint
    diagnostic = error.format()
    assert "bad.hywpy:2:" in diagnostic
    assert "^" in diagnostic


def test_check_cpp_host_reports_interpolation_error(tmp_path):
    source = _write(
        tmp_path,
        "bad_var.hywpy",
        "python '''\nx = $MISSING\n'''\nint main() { return 0; }\n",
    )
    with pytest.raises(HywpyError) as excinfo:
        check_cpp_host(source)
    error = excinfo.value
    assert error.code == "E2001"
    assert (error.span.line, error.span.column, error.span.length) == (2, 5, len("$MISSING"))


def test_check_cpp_host_missing_main_reports_e5001(tmp_path):
    source = _write(tmp_path, "lib.hywpy", "python '''\nx = 1\n'''\nint helper() { return 1; }\n")
    with pytest.raises(HywpyError) as excinfo:
        check_cpp_host(source)
    assert excinfo.value.code == "E5001"
    assert "main()" in excinfo.value.message


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_build_cpp_executable_runs_and_reuses_cache(tmp_path):
    source = _write(tmp_path, "host.hywpy", CPP_HOST_SOURCE)
    cache = tmp_path / "cache"

    first = build_cpp_executable(source, output_dir=tmp_path / "out1", cache_dir=cache)
    assert first.compiled is not None
    assert first.cache_hit is False
    assert first.executable_path.is_file()
    assert first.cpp_source_path.read_text(encoding="utf-8") == (
        first.check.embed.cpp_source if first.check is not None else ""
    )
    completed = subprocess.run(
        [str(first.executable_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == ["5 4 3 1 1 ", "50"]

    second = build_cpp_executable(source, output_dir=tmp_path / "out2", cache_dir=cache)
    assert second.cache_hit is True
    assert second.compiled is None
    assert second.check is None
    assert second.executable_path.parent == tmp_path / "out2"
    assert second.executable_path.is_file()
    assert "return x * 10" in second.embedded_script
    hit = subprocess.run(
        [str(second.executable_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert hit.returncode == 0, hit.stderr
    assert hit.stdout.splitlines() == ["5 4 3 1 1 ", "50"]

    source.write_text(
        CPP_HOST_SOURCE.replace("const int N = 10;", "const int N = 20;"), encoding="utf-8"
    )
    third = build_cpp_executable(source, output_dir=tmp_path / "out3", cache_dir=cache)
    assert third.cache_hit is False
    assert third.cache_key != second.cache_key
    changed = subprocess.run(
        [str(third.executable_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert changed.returncode == 0, changed.stderr
    assert changed.stdout.splitlines() == ["5 4 3 1 1 ", "100"]


INLINE_DEF_SOURCE = """\
#include <iostream>

int main() {
    def add(a, b):            // ← Python 的 def，C++ 不认识
        return a + b
    std::cout << add(3, 5);
    return 0;
}
"""


def test_check_cpp_host_extracts_inline_python_defs(tmp_path):
    source = _write(tmp_path, "inline.hywpy", INLINE_DEF_SOURCE)

    result = check_cpp_host(source)

    assert result.embed.embedded_script == "def add(a, b):\n    return a + b\n"
    assert len(result.embed.inline_functions) == 1
    assert result.embed.inline_functions[0].line == 4
    assert "CallResult add(Args&&... args)" in result.embed.cpp_source
    host_before_engine = result.embed.cpp_source.split("int main(int argc", 1)[0]
    assert "def add" not in host_before_engine
    assert "std::cout << add(3, 5);" in result.embed.cpp_source


def test_check_cpp_host_reports_inline_python_syntax_error_with_original_line(tmp_path):
    source = _write(
        tmp_path,
        "bad_inline.hywpy",
        "#include <iostream>\n"  # line 1
        "int main() {\n"  # line 2
        "    def add(a, b):\n"  # line 3
        "        return a +\n"  # line 4
        "    std::cout << add(3, 5);\n"  # line 5
        "    return 0;\n"  # line 6
        "}\n",  # line 7
    )

    with pytest.raises(HywpyError) as excinfo:
        check_cpp_host(source)

    error = excinfo.value
    assert error.code == "E1002"
    assert error.span is not None
    assert error.span.line == 4
    assert error.span.file == str(source)
    assert error.span.source_line == "        return a +"
    assert error.span.column > 8
    assert "内联 Python def" in (error.hint or "")
    diagnostic = error.format()
    assert "bad_inline.hywpy:4:" in diagnostic
    assert "^" in diagnostic


def test_check_cpp_host_reports_missing_inline_def_body(tmp_path):
    source = _write(
        tmp_path,
        "no_body.hywpy",
        "int main() {\n    def add(a, b):\n    return 0;\n}\n",
    )
    with pytest.raises(HywpyError) as excinfo:
        check_cpp_host(source)
    assert excinfo.value.code == "E1002"
    assert excinfo.value.span is not None
    assert excinfo.value.span.line == 2


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_build_cpp_executable_runs_inline_python_defs(tmp_path):
    source = _write(tmp_path, "inline.hywpy", INLINE_DEF_SOURCE)
    result = build_cpp_executable(source, output_dir=tmp_path / "out")
    completed = subprocess.run(
        [str(result.executable_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "8"
