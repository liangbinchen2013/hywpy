"""Tests for compile-time ``$var`` interpolation."""

from __future__ import annotations

import pytest

from hywpy.errors import HywpyError
from hywpy.frontend import parse
from hywpy.frontend.interpolation import (
    HostBindings,
    collect_cpp_bindings,
    collect_python_bindings,
    format_cpp_literal,
    format_python_literal,
    interpolate_module,
)


def test_collect_python_bindings_keeps_literals_only() -> None:
    bindings = collect_python_bindings(
        "N = 10\n"
        "RATE = 0.5\n"
        "NEG = -3\n"
        "HALF = +2.5\n"
        "NAME = 'hywpy'\n"
        "FLAG = True\n"
        "NONE = None\n"
        "COMPUTED = N + 1\n"
        "N = N + 1\n"
        "A = B = 7\n"
        "ANNOTATED: int = 9\n"
    )
    assert bindings.literals == {
        "RATE": 0.5,
        "NEG": -3,
        "HALF": 2.5,
        "NAME": "hywpy",
        "FLAG": True,
        "A": 7,
        "B": 7,
        "ANNOTATED": 9,
    }
    assert {"N", "NONE", "COMPUTED"} <= bindings.declared
    assert "N" not in bindings.literals


def test_collect_python_bindings_ignores_syntax_errors() -> None:
    assert collect_python_bindings("def broken(:\n") == HostBindings()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, "true"),
        (False, "false"),
        (42, "42"),
        (-7, "-7"),
        (1.5, "1.5"),
        (2.0, "2.0"),
        ('hello "world"', '"hello \\"world\\""'),
        ("back\\slash", '"back\\\\slash"'),
        ("line\nbreak\ttab\rcr", '"line\\nbreak\\ttab\\rcr"'),
        ("nul\x00bell\x07", '"nul\\000bell\\007"'),
        ("中文", '"中文"'),
    ],
)
def test_format_cpp_literal(value: bool | int | float | str, expected: str) -> None:
    assert format_cpp_literal(value) == expected


def test_interpolates_literals_into_cpp_block() -> None:
    source = (
        "N = 10\n"
        "RATE = 1.5\n"
        "NAME = 'hywpy'\n"
        "FLAG = True\n"
        "cpp '''\n"
        "int scale(int x) { return x * $N; }\n"
        "double rate(double x) { return x * $RATE; }\n"
        "const char* name() { return $NAME; }\n"
        "bool flag() { return $FLAG; }\n"
        "'''\n"
        "print(scale(5))\n"
    )
    module = parse(source, filename="interp.hywpy")
    (block,) = module.blocks
    result = interpolate_module(module)
    assert result == {
        block: (
            "\n"
            "int scale(int x) { return x * 10; }\n"
            "double rate(double x) { return x * 1.5; }\n"
            'const char* name() { return "hywpy"; }\n'
            "bool flag() { return true; }\n"
        )
    }


def test_interpolates_multiple_blocks_and_leaves_python_host_untouched() -> None:
    source = (
        "A = 1\n"
        "cpp '''\nint one() { return $A; }\n'''\n"
        "B = 2\n"
        "cpp '''\nint two() { return $A + $B; }\n'''\n"
    )
    module = parse(source, filename="multi.hywpy")
    result = interpolate_module(module)
    assert [code.strip() for code in result.values()] == [
        "int one() { return 1; }",
        "int two() { return 1 + 2; }",
    ]


def test_unknown_interpolation_variable_reports_e2001() -> None:
    source = "N = 1\ncpp '''\nint f() { return $MISSING; }\n'''\n"
    module = parse(source, filename="bad.hywpy")
    with pytest.raises(HywpyError) as excinfo:
        interpolate_module(module)
    error = excinfo.value
    assert error.code == "E2001"
    assert "未声明的宿主变量 'MISSING'" in error.message
    assert error.span is not None
    assert (error.span.file, error.span.line, error.span.column) == ("bad.hywpy", 3, 18)
    assert error.span.length == len("$MISSING")
    assert error.span.source_line == "int f() { return $MISSING; }"
    diagnostic = error.format()
    assert "  --> bad.hywpy:3:18" in diagnostic
    assert "^" * len("$MISSING") in diagnostic


def test_non_literal_interpolation_variable_reports_e2002() -> None:
    source = "value = input()\ncpp '''\nint f() { return $value; }\n'''\n"
    module = parse(source, filename="nonlit.hywpy")
    with pytest.raises(HywpyError) as excinfo:
        interpolate_module(module)
    error = excinfo.value
    assert error.code == "E2002"
    assert "插值变量 'value' 不是字面量" in error.message
    assert error.hint is not None and "字面量" in error.hint
    assert error.span is not None
    assert (error.span.line, error.span.column, error.span.length) == (3, 18, len("$value"))


def test_undeclared_colon_like_text_is_left_alone() -> None:
    module = parse("cpp '''\nint f() { return 1; } // $ not a variable\n'''\n", filename="ok.hywpy")
    (block,) = module.blocks
    assert interpolate_module(module)[block] == block.code


def test_collect_cpp_bindings_parses_literal_declarations() -> None:
    bindings = collect_cpp_bindings(
        "#include <string>\n"
        "// const int IGNORED = 1;\n"
        "const int N = 10;\n"
        "constexpr double RATE = 1.5;\n"
        "static const bool FLAG = true;\n"
        'const std::string NAME = "hywpy\\n";\n'
        "unsigned long BIG = 42UL;\n"
        "int HEX = 0x10;\n"
        "const double FROM_INT = 3;\n"
        "int COMPUTED = N + 1;\n"
        "int f() { int LOCAL = 7; return LOCAL; }\n"
    )
    assert bindings.literals == {
        "N": 10,
        "RATE": 1.5,
        "FLAG": True,
        "NAME": "hywpy\n",
        "BIG": 42,
        "HEX": 16,
        "FROM_INT": 3.0,
    }
    assert "COMPUTED" in bindings.declared
    assert "COMPUTED" not in bindings.literals
    assert "IGNORED" not in bindings.declared


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, "True"),
        (False, "False"),
        (42, "42"),
        (-7, "-7"),
        (1.5, "1.5"),
        ("hy\u4e2d'x", '"hy\u4e2d\'x"'),
    ],
)
def test_format_python_literal(value: bool | int | float | str, expected: str) -> None:
    assert format_python_literal(value) == expected


def test_cpp_host_interpolates_literals_into_python_block() -> None:
    source = (
        "const int N = 10;\n"
        "constexpr double RATE = 1.5;\n"
        'const std::string NAME = "hywpy";\n'
        "const bool FLAG = true;\n"
        "python '''\n"
        "def scale(x):\n"
        "    return x * $N * $RATE\n"
        "def label():\n"
        "    return $NAME + ('!' if $FLAG else '')\n"
        "'''\n"
        "int main() { return 0; }\n"
    )
    module = parse(source, filename="host.hywpy", host="cpp")
    (block,) = module.blocks
    assert interpolate_module(module) == {
        block: (
            "\n"
            "def scale(x):\n"
            "    return x * 10 * 1.5\n"
            "def label():\n"
            "    return 'hywpy' + ('!' if True else '')\n"
        )
    }


def test_cpp_host_interpolation_reports_e2001_and_e2002() -> None:
    module = parse(
        "int value = compute();\n"
        "python '''\n"
        "result = $value + $missing\n"
        "'''\n"
        "int main() { return 0; }\n",
        filename="host.hywpy",
        host="cpp",
    )
    with pytest.raises(HywpyError) as excinfo:
        interpolate_module(module)
    assert excinfo.value.code == "E2002"
    assert excinfo.value.span is not None
    assert (excinfo.value.span.line, excinfo.value.span.column) == (3, 10)

    module = parse(
        "python '''\nresult = $missing\n'''\nint main() { return 0; }\n",
        filename="host.hywpy",
        host="cpp",
    )
    with pytest.raises(HywpyError) as excinfo:
        interpolate_module(module)
    error = excinfo.value
    assert error.code == "E2001"
    assert error.hint is not None and "C++" in error.hint
    assert error.span is not None
    assert (error.span.file, error.span.line, error.span.column) == ("host.hywpy", 2, 10)


def test_cpp_host_collects_untyped_top_level_literals_and_optional_semicolons() -> None:
    bindings = collect_cpp_bindings(
        "K = 3\n"
        'NAME = "hywpy"\n'
        "FLAG = true\n"
        "RATE = 1.5\n"
        "const int N = 5\n"
        "int main() {\n"
        "    LOCAL = 99\n"
        "    return 0;\n"
        "}\n"
    )

    assert bindings.literals == {"K": 3, "NAME": "hywpy", "FLAG": True, "RATE": 1.5, "N": 5}
    assert {"K", "NAME", "FLAG", "RATE", "N"}.issubset(bindings.declared)
    assert "LOCAL" not in bindings.declared

    computed = collect_cpp_bindings("K = compute()\npython '''\nx = $K\n'''\n")
    assert "K" in computed.declared
    assert "K" not in computed.literals

    computed_source = "K = compute()\npython '''\nx = $K\n'''\nint main() { return 0; }\n"
    computed_module = parse(computed_source, host="cpp")
    with pytest.raises(HywpyError) as excinfo:
        interpolate_module(computed_module)
    assert excinfo.value.code == "E2002"


def test_cpp_host_interpolates_untyped_top_level_literal_into_python_block() -> None:
    source = "K = 3\npython '''\nresult = range($K)\n'''\nint main() { return 0; }\n"
    module = parse(source, filename="host.hywpy", host="cpp")
    (block,) = module.blocks

    assert interpolate_module(module) == {block: "\nresult = range(3)\n"}


def test_interpolation_skips_cpp_comments_and_python_comments() -> None:
    module = parse(
        "N = 10\n"
        "cpp '''\n"
        "// $UNDEF_LINE\n"
        "/* $UNDEF_BLOCK */\n"
        "int f() { return $N; }\n"
        "'''\n"
        "print(f())\n",
        filename="comment.hywpy",
        host="python",
    )
    (cpp_block,) = module.blocks
    result = interpolate_module(module)[cpp_block]
    assert "// $UNDEF_LINE" in result
    assert "/* $UNDEF_BLOCK */" in result
    assert "return 10;" in result

    python_block_module = parse(
        "python '''\n# $UNDEF_PY\ndef f():\n    return 7\n'''\nint main() { return 0; }\n",
        filename="pycomment.hywpy",
        host="cpp",
    )
    (python_block,) = python_block_module.blocks
    py_result = interpolate_module(python_block_module)[python_block]
    assert "# $UNDEF_PY" in py_result
    assert "return 7" in py_result


def test_interpolation_keeps_dollar_in_defined_variable_comments() -> None:
    module = parse(
        "N = 10\ncpp '''\n// keep $N in comment\nint f() { return 1; }\n'''\n",
        filename="comment_defined.hywpy",
        host="python",
    )
    (block,) = module.blocks
    result = interpolate_module(module)[block]
    assert "// keep $N in comment" in result
