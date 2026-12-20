"""Regression tests for third-round syntax interaction bugs."""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout

import pytest

from hywpy.codegen import GeneratedPython
from hywpy.errors import HywpyError
from hywpy.frontend import parse, transpile_cpp_host
from hywpy.frontend.interpolation import interpolate_module
from hywpy.runtime import cin


def _transpile(source: str, *, filename: str = "test.hywpy") -> GeneratedPython:
    module = parse(source, host="cpp", filename=filename)
    interpolated = interpolate_module(module)
    return transpile_cpp_host(module, block_codes=interpolated)


def _execute(
    generated: GeneratedPython,
    *,
    argv: tuple[str, ...] = (),
    stdin: str = "",
) -> str:
    stdout = io.StringIO()
    old_argv = sys.argv
    old_stdin = sys.stdin
    cin._buffer.clear()
    sys.argv = ["main.py", *argv]
    sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(stdout):
            exec(compile(generated.source, "<generated>", "exec"), {"__name__": "__main__"})
    finally:
        sys.argv = old_argv
        sys.stdin = old_stdin
        cin._buffer.clear()
    return stdout.getvalue()


def test_colon_inline_def_auto_declares_global() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int g = 5\n"
        "def bump():\n"
        "    g += 1\n"
        "int main() {\n"
        "    marker = 0\n"
        "    bump()\n"
        "    std::cout << g << std::endl\n"
        "}\n"
    )

    assert "global g" in generated.source
    assert _execute(generated) == "6\n"


def test_colon_inline_def_single_line_suite_and_assign_global() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int g = 5\n"
        "def bump(): g = 8; return g\n"
        "int main() {\n"
        "    marker = 0\n"
        '    std::cout << bump() << " " << g << std::endl\n'
        "}\n"
    )

    assert "global g" in generated.source
    assert _execute(generated) == "8 8\n"


def test_colon_inline_def_inside_main_multiline_auto_global() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int g = 5\n"
        "int main() {\n"
        "    def bump():\n"
        "        g += 1\n"
        "        return g\n"
        "    marker = 0\n"
        '    std::cout << bump() << " " << g << std::endl\n'
        "}\n"
    )

    assert _execute(generated) == "6 6\n"


def test_toplevel_colon_def_multiline_assign_updates_global() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int g = 5\n"
        "def bump():\n"
        "    g = 8\n"
        "int main() {\n"
        "    marker = 0\n"
        "    bump()\n"
        "    std::cout << g << std::endl\n"
        "}\n"
    )

    assert _execute(generated) == "8\n"


def test_typed_for_loop_variable_does_not_overwrite_global() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int i = 2\n"
        "int main() {\n"
        "    marker = 0\n"
        "    for (int i = 0; i < 3; i++) {\n"
        "        std::cout << i;\n"
        "    }\n"
        '    std::cout << " " << i << std::endl\n'
        "}\n"
    )

    assert _execute(generated) == "012 2\n"


def test_std_helpers_are_not_shadowed_by_user_functions() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int abs(int x) { return -99 }\n"
        "int max(int a, int b) { return -1 }\n"
        "int min(int a, int b) { return -7 }\n"
        "int main() {\n"
        "    marker = 0\n"
        '    std::cout << std::abs(-5) << " " << abs(-5) << std::endl\n'
        '    std::cout << std::max(3, 7) << " " << max(3, 7) << std::endl\n'
        '    std::cout << std::min(3, 9) << " " << min(3, 9) << std::endl\n'
        "}\n"
    )

    assert _execute(generated) == "5 -99\n7 -1\n3 -7\n"


def test_std_to_string_and_size_helpers_are_not_shadowed() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int str(int x) { return -5 }\n"
        "int len(const std::string& s) { return s.size() + 1 }\n"
        "int main() {\n"
        "    marker = 0\n"
        '    std::string s = "hello";\n'
        '    std::string text = "v=" + std::to_string(8);\n'
        '    std::cout << text << " " << str(1) << std::endl\n'
        '    std::cout << len(s) << " " << s.size() << std::endl\n'
        "}\n"
    )

    assert _execute(generated) == "v=8 -5\n6 5\n"


def test_std_cout_print_not_shadowed_by_user_print_function() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int print(int x) { return -3 }\n"
        "int main() {\n"
        "    marker = 0\n"
        "    std::cout << 42 << std::endl\n"
        "}\n"
    )

    assert _execute(generated) == "42\n"


def test_if_block_scope_shadows_global_variable() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int x = 1\n"
        "int main() {\n"
        "    marker = 0\n"
        "    if (true) {\n"
        "        int x = 2\n"
        '        std::cout << x << " "\n'
        "    }\n"
        "    std::cout << x << std::endl\n"
        "}\n"
    )

    assert _execute(generated) == "2 1\n"


def test_bare_brace_and_while_blocks_have_scope() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int z = 1\n"
        "int a = 1\n"
        "int main() {\n"
        "    {\n"
        "        int z = 2\n"
        '        std::cout << z << " "\n'
        "    }\n"
        '    std::cout << z << " "\n'
        "    int i = 0\n"
        "    while (i < 1) {\n"
        "        int a = 9\n"
        '        std::cout << a << " "\n'
        "        i++\n"
        "    }\n"
        "    std::cout << a << std::endl\n"
        "}\n"
    )

    assert _execute(generated) == "2 1 9 1\n"


def test_range_for_reference_mutates_vector_and_string() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int main() {\n"
        "    marker = 0\n"
        "    std::vector<int> v = {1, 2, 3}\n"
        "    for (auto &x : v) {\n"
        "        x *= 2\n"
        "    }\n"
        "    for (int& x : v) {\n"
        "        x += 10\n"
        "    }\n"
        '    for (int x : v) std::cout << x << " ";\n'
        "    std::cout << std::endl\n"
        '    std::string s = "abc";\n'
        "    for (auto& c : s) c = 'X'\n"
        "    std::cout << s << std::endl\n"
        '    std::string t = "abc";\n'
        "    for (char& c : t) c = 'Y'\n"
        "    std::cout << t << std::endl\n"
        "}\n"
    )

    assert _execute(generated) == "12 14 16 \nXXX\nYYY\n"


def test_range_for_reference_mutates_nested_container_elements() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int main() {\n"
        "    marker = 0\n"
        "    std::vector<std::vector<int>> g = {{1, 2}, {3, 4}}\n"
        "    for (auto& row : g) {\n"
        "        row[0] += 10\n"
        "    }\n"
        '    std::cout << g[0][0] << " " << g[1][0] << std::endl\n'
        "}\n"
    )

    assert _execute(generated) == "11 13\n"


def test_value_copy_does_not_mutate_nested_or_plain_list() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int main() {\n"
        "    marker = 0\n"
        "    std::vector<int> v = {1, 2, 3}\n"
        "    for (auto x : v) {\n"
        "        x += 10\n"
        "    }\n"
        "    for (int i = 0; i < 3; i++) v[i] *= 2\n"
        '    std::cout << v[0] << " " << v[1] << " " << v[2] << std::endl\n'
        "}\n"
    )

    assert _execute(generated) == "2 4 6\n"


def test_range_for_value_copy_does_not_mutate_container() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int main() {\n"
        "    marker = 0\n"
        "    std::vector<int> v = {1, 2, 3}\n"
        "    for (auto x : v) {\n"
        "        x += 10\n"
        "    }\n"
        '    for (int x : v) std::cout << x << " ";\n'
        "    std::cout << std::endl\n"
        "}\n"
    )

    assert _execute(generated) == "1 2 3 \n"


def test_char_arithmetic_increment_and_int_cast() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    char c = 'B'\n"
        "    int d = c - 'A'\n"
        "    std::cout << d << std::endl\n"
        "    char first = 'A'\n"
        "    first++\n"
        "    std::cout << first << std::endl\n"
        "    char third = 'A'\n"
        "    third = third + 2\n"
        '    std::cout << third << " " << (int)third << std::endl\n'
        "    std::cout << (char)66 << std::endl\n"
        "}\n"
    )

    assert _execute(generated) == "1\nB\nC 67\nB\n"


def test_subscript_increment_expressions_on_lists_and_vectors() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int main() {\n"
        "    arr = [1, 2, 3]\n"
        "    int x = arr[0]++\n"
        "    int y = ++arr[1]\n"
        '    std::cout << x << " " << arr[0] << " " << y << " " << arr[1] << std::endl\n'
        '    std::cout << arr[0]++ << " " << arr[0] << " " << ++arr[1] << " " << arr[1]\n'
        "    std::cout << std::endl\n"
        "    std::vector<int> v = {1, 2}\n"
        "    int p = v[0]++\n"
        "    int q = ++v[1]\n"
        '    std::cout << p << " " << v[0] << " " << q << " " << v[1] << std::endl\n'
        "}\n"
    )

    assert _execute(generated) == "1 2 3 3\n2 3 4 4\n1 2 3 3\n"


def test_string_index_assignment_and_npos_comparison() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        '    std::string s = "abc"\n'
        "    std::cout << s[1]\n"
        "    s[1] = 'Z'\n"
        '    std::cout << " " << s << std::endl\n'
        '    std::cout << s.find("c") << " " << (s.find("z") == std::string::npos)'
        ' << " " << (s.find("Z") != std::string::npos) << std::endl\n'
        "}\n"
    )

    assert _execute(generated) == "b aZc\n2 1 1\n"


@pytest.mark.parametrize(
    "source",
    [
        "int main() {\n    // $UNDEF_COMMENT\n    return 0;\n}\n",
        "int main() {\n    /* $UNDEF_BLOCK */\n    return 0;\n}\n",
    ],
)
def test_dialect_comments_are_not_scanned_for_interpolation(source: str) -> None:
    generated = _transpile(source)

    assert "$UNDEF" not in generated.source
    assert "int main" not in generated.source
    assert "return" in generated.source or generated.source.count("\n") >= 1


def test_python_comments_in_inline_def_are_not_scanned_for_interpolation() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    def note():\n"
        "        # $UNDEF_PY_COMMENT\n"
        "        return 1\n"
        "    std::cout << note() << std::endl\n"
        "}\n"
    )

    assert _execute(generated) == "1\n"


def test_enum_and_union_report_e1003() -> None:
    for keyword, body in (
        ("enum", "enum Color { RED, GREEN };"),
        ("union", "union U { int a; float b; };"),
    ):
        with pytest.raises(HywpyError) as excinfo:
            _transpile(f"int main() {{\n    {body}\n    return 0;\n}}\n")
        assert excinfo.value.code == "E1003"
        assert keyword in excinfo.value.message
