"""Regression tests for fourth-round semantic bugs in the C++ dialect."""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout

from hywpy.codegen import GeneratedPython
from hywpy.frontend import parse, transpile_cpp_host
from hywpy.frontend.interpolation import interpolate_module
from hywpy.runtime import cin


def _transpile(source: str, *, filename: str = "test.hywpy") -> GeneratedPython:
    module = parse(source, host="cpp", filename=filename)
    interpolated = interpolate_module(module)
    return transpile_cpp_host(module, block_codes=interpolated)


def _execute(generated: GeneratedPython, *, argv: tuple[str, ...] = (), stdin: str = "") -> str:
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


def test_colon_def_for_loop_target_does_not_globalize_top_level_variable() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int i = 9\n"
        "def f():\n"
        "    s = 0\n"
        "    for i in range(3):\n"
        "        s += i\n"
        "    return s\n"
        "int main() {\n"
        "    marker = 0\n"
        '    std::cout << f() << " " << i << std::endl\n'
        "}\n"
    )

    function_start = generated.source.index("def f():")
    function_end = generated.source.index("marker = 0", function_start)
    assert "global i" not in generated.source[function_start:function_end]
    assert _execute(generated) == "3 9\n"


def test_colon_def_tuple_for_target_does_not_globalize_top_level_variables() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int k = 9\n"
        "int v = 8\n"
        "def f():\n"
        "    s = 0\n"
        "    for k, v in [(1, 2), (3, 4)]:\n"
        "        s += k + v\n"
        "    return s\n"
        "int main() {\n"
        "    marker = 0\n"
        '    std::cout << f() << " " << k << " " << v << std::endl\n'
        "}\n"
    )

    assert _execute(generated) == "10 9 8\n"


def test_colon_def_loop_target_reassignment_stays_local() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int i = 9\n"
        "def f():\n"
        "    for i in range(3):\n"
        "        i = i + 10\n"
        "    return 0\n"
        "int main() {\n"
        "    marker = 0\n"
        "    f()\n"
        "    std::cout << i << std::endl\n"
        "}\n"
    )

    function_start = generated.source.index("def f():")
    function_end = generated.source.index("marker = 0", function_start)
    assert "global i" not in generated.source[function_start:function_end]
    assert _execute(generated) == "9\n"


def test_colon_def_nested_if_global_assignment_still_globalized() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int g = 5\n"
        "def bump():\n"
        "    if g == 5:\n"
        "        g = 8\n"
        "    return g\n"
        "int main() {\n"
        '    std::cout << bump() << " " << g << std::endl\n'
        "}\n"
    )

    assert "global g" in generated.source
    assert _execute(generated) == "8 8\n"


def test_range_for_reference_uses_protected_len_when_user_shadows_len() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int len(int x){ return -1 }\n"
        "int main(){\n"
        "    std::vector<int> v = {1, 2, 3};\n"
        "    for (auto& x : v) x *= 2;\n"
        '    for (auto x : v) std::cout << x << " ";\n'
        "    std::cout << std::endl;\n"
        "}\n"
    )

    assert "__import__('builtins').range" in generated.source
    assert "__import__('builtins').len" in generated.source
    assert _execute(generated) == "2 4 6 \n"


def test_range_for_reference_protected_len_for_lists_and_strings() -> None:
    list_generated = _transpile(
        "#include <iostream>\n"
        "int len(int x){ return -1 }\n"
        "int main(){\n"
        "    arr = [1, 2, 3]\n"
        "    for (auto& x : arr) x += 10\n"
        '    for (auto x : arr) std::cout << x << " "\n'
        "    std::cout << std::endl\n"
        "}\n"
    )
    assert _execute(list_generated) == "11 12 13 \n"

    string_generated = _transpile(
        "#include <iostream>\n"
        "int len(int x){ return -1 }\n"
        "int main(){\n"
        '    std::string s = "abc";\n'
        "    for (auto& c : s) c = 'X';\n"
        "    std::cout << s << std::endl;\n"
        "}\n"
    )
    assert _execute(string_generated) == "XXX\n"

    raw_generated = _transpile(
        "#include <iostream>\n"
        "int len(int x){ return -1 }\n"
        "int main(){\n"
        '    arr = ["a", "b"]\n'
        '    for (auto& s : arr) s += "!"\n'
        '    for (auto s : arr) std::cout << s << " "\n'
        "    std::cout << std::endl\n"
        "}\n"
    )
    assert _execute(raw_generated) == "a! b! \n"


def test_for_loops_use_protected_range_when_user_shadows_range() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int range(int x){ return -99 }\n"
        "int main(){\n"
        "    s = 0\n"
        "    for (int i = 0; i < 3; i++) s += i;\n"
        "    std::cout << s << std::endl;\n"
        "    std::vector<int> v = {1, 2, 3};\n"
        "    for (auto& x : v) x *= 2;\n"
        "    s = 0\n"
        "    for i in range(3):\n"
        "        s += i\n"
        "    std::cout << s << std::endl;\n"
        '    for (auto x : v) std::cout << x << " ";\n'
        "    std::cout << std::endl;\n"
        "}\n"
    )

    assert "for i in __import__('builtins').range" in generated.source
    assert _execute(generated).splitlines() == ["3", "3", "2 4 6 "]


def test_nested_subscript_increment_and_decrement_expressions() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int main(){\n"
        "    std::vector<std::vector<int>> m = {{1, 2}, {3, 4}};\n"
        "    int a = m[0][1]++;\n"
        "    int b = ++m[0][1];\n"
        "    int c = m[1][0]--;\n"
        '    std::cout << a << " " << b << " " << c << " " << m[0][1] << " " << m[1][0];\n'
        "    std::cout << std::endl;\n"
        "}\n"
    )

    assert _hywpy_post_path in generated.source
    # m[0][1] starts at 2: post-increment yields 2 (now 3), pre-increment yields 4,
    # and m[1][0] post-decrement yields 3 (now 2).
    assert _execute(generated) == "2 4 3 4 2\n"


_hywpy_post_path = "_hywpy_post_inc_path"
_hywpy_pre_path = "_hywpy_pre_inc_path"


def test_nested_subscript_stream_expressions_and_variable_and_three_dimensions() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int main(){\n"
        "    std::vector<std::vector<int>> m = {{1, 2}, {3, 4}};\n"
        '    std::cout << m[0][1]++ << " " << m[0][1] << std::endl;\n'
        "    int i = 0;\n"
        "    int j = 1;\n"
        "    int x = m[i][j]++;\n"
        '    std::cout << x << " " << m[i][j] << std::endl;\n'
        "    std::vector<std::vector<std::vector<int>>> c = {{{1,2,3},{4,5,6}}};\n"
        "    int y = c[0][0][1]++;\n"
        '    std::cout << y << " " << c[0][0][1] << std::endl;\n'
        "}\n"
    )

    assert _hywpy_post_path in generated.source
    # First post-increment: 2 then 3; second: 3 then 4; 3D element: 2 then 3.
    assert _execute(generated) == "2 3\n3 4\n2 3\n"


def test_nested_subscript_prefix_expression() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int main(){\n"
        "    std::vector<std::vector<int>> m = {{1, 2}, {3, 4}};\n"
        "    int x = ++m[0][1];\n"
        '    std::cout << x << " " << m[0][1] << std::endl;\n'
        "}\n"
    )

    assert _hywpy_pre_path in generated.source
    assert _execute(generated) == "3 3\n"


def test_char_arithmetic_promotes_to_int() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main(){\n"
        "    char c = 'A';\n"
        '    std::cout << (c == 65) << " " << (65 < c) << " " << (c + 1) << std::endl;\n'
        "    std::cout << 'A' + 1 << \" \" << (char)('A' + 2) << std::endl;\n"
        "    int d = c + 1;\n"
        "    int e = c - 1;\n"
        "    int f = 'B' - 'A';\n"
        "    int g = (int)(c * 2);\n"
        '    std::cout << d << " " << e << " " << f << " " << g << std::endl;\n'
        "    c += 1;\n"
        '    std::cout << c << " " << (int)c << std::endl;\n'
        "}\n"
    )

    assert _execute(generated) == "1 0 66\n66 C\n66 64 1 130\nB 66\n"
