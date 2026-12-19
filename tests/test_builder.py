import json
import shutil
import subprocess
import sys

import pytest

from hywpy.builder import build_module, check_module, prepare_pure_python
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
