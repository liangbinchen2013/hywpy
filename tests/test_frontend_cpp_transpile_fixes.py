"""Regression tests for C++-style transpiler bugs fixed in v0.2."""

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


def test_integer_division_and_modulo_follow_cpp_truncation() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    int a = 7, b = 2;\n"
        "    std::cout << a / b << std::endl;\n"
        '    std::cout << -7 / 2 << " " << -7 % 2 << std::endl;\n'
        "    int d = 7; d /= 2; std::cout << d << std::endl;\n"
        "    d = 7; d %= 2; std::cout << d << std::endl;\n"
        "    double x = 7.0 / 2; std::cout << x << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert _execute(generated) == "3\n-3 -1\n3\n1\n3.5\n"


def test_dialect_primitive_types_casts_and_containers() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    long long big = 100\n"
        "    char ch = 'A'\n"
        "    std::vector<int> a(5)\n"
        "    std::vector<int> b(4, 7)\n"
        "    std::vector<int> c = {1, 2, 3}\n"
        "    c.push_back(4)\n"
        "    std::vector<std::vector<int>> m = {{1, 2}, {3, 4}}\n"
        '    std::cout << big << " " << ch << std::endl;\n'
        '    std::cout << a.size() << " " << b.size() << " " << c.size() << std::endl;\n'
        '    std::cout << (int)c.size() << " " << m[1][0] << std::endl;\n'
        "    c.pop_back()\n"
        "    std::cout << c.size();\n"
        "    return 0;\n"
        "}\n"
    )

    assert _execute(generated) == "100 A\n5 4 4\n4 3\n3"


def test_dialect_map_set_and_string_helpers() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    std::map<std::string, int> mp;\n"
        '    mp["a"] = 1\n'
        '    mp["b"] += 2\n'
        '    mp["a"] += 5\n'
        '    std::cout << mp["a"] << " " << mp["b"] << " " << mp["c"] << std::endl;\n'
        "    std::set<int> st;\n"
        "    st.insert(3); st.insert(1); st.insert(3);\n"
        '    std::cout << st.size() << " " << st.count(3) << " " << st.count(2) << std::endl;\n'
        '    std::string s = "hello world";\n'
        '    std::cout << s.size() << " " << s.substr(0, 5) << " " << s.empty() << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert _execute(generated) == "6 2 0\n2 1 0\n11 hello 0\n"


def test_dialect_stl_functions_printf_casts_and_ternary() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "#include <algorithm>\n"
        "int main() {\n"
        "    std::vector<int> v = {3, 1, 2};\n"
        "    std::sort(v.begin(), v.end());\n"
        "    for (int x : v) std::cout << x;\n"
        "    std::cout << std::endl;\n"
        "    int a = 1, b = 2;\n"
        "    std::swap(a, b);\n"
        "    std::cout << a << b << std::abs(-5) << std::endl;\n"
        '    std::cout << (a < b ? 1 : 2) << " " << (a > 1 ? (b < 3 ? 1 : 2) : 3) << std::endl;\n'
        '    printf("%d %s\\n", 42, "ok");\n'
        "    return 0;\n"
        "}\n"
    )

    assert _execute(generated) == "123\n215\n2 1\n42 ok\n"


def test_subscript_increment_and_decrement_lvalues() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    std::vector<int> arr = {1, 2, 3};\n"
        "    arr[0]++;\n"
        "    ++arr[1];\n"
        "    --arr[2];\n"
        "    std::cout << arr[0] << arr[1] << arr[2] << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert _execute(generated) == "232\n"


def test_for_loops_with_multiple_vars_double_step_and_complex_condition() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    for (int i = 0, j = 3; i < j; i++, j--) {\n"
        '        std::cout << i << ":" << j << " ";\n'
        "    }\n"
        "    std::cout << std::endl;\n"
        '    for (double x = 0.0; x < 1.0; x += 0.25) std::cout << x << " ";\n'
        "    std::cout << std::endl;\n"
        "    int n = 4;\n"
        "    for (int i = 0; i < (n + 1) / 2; i++) std::cout << i;\n"
        "    std::cout << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert _execute(generated) == "0:3 1:2 \n0 0.25 0.5 0.75 \n01\n"


def test_typed_locals_do_not_shadow_global_injection() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int counter = 0\n"
        "void shadow() {\n"
        "    int counter = 100;\n"
        "    counter++;\n"
        "    std::cout << counter << std::endl;\n"
        "}\n"
        "int main() {\n"
        "    shadow();\n"
        "    std::cout << counter << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert "global counter\n    counter = 100" not in generated.source
    assert _execute(generated) == "101\n0\n"


def test_function_defined_after_main_is_hoisted() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    std::cout << later(3) << std::endl;\n"
        "    return 0;\n"
        "}\n"
        "int later(int x) { return x * 2; }\n"
    )

    assert generated.source.index("def later(x):") < generated.source.index("later ( 3 )")
    assert _execute(generated) == "6\n"


def test_typed_function_colon_body_and_inline_interpolation() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "N = 5\n"
        "int sum_to(int n):\n"
        "    s = 0\n"
        "    for i in range(1, n + 1):\n"
        "        s += i\n"
        "    return s\n"
        "def scale(x) { return x * $N }\n"
        "int main() {\n"
        '    std::cout << sum_to(4) << " " << scale(3) << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert _execute(generated) == "10 15\n"


def test_bool_and_float_cout_and_cin_format_like_cpp() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    bool flag = false;\n"
        "    std::cin >> flag;\n"
        "    double z = 3.0;\n"
        "    float h = 0.5;\n"
        '    std::cout << flag << " " << z << " " << h << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert _execute(generated, stdin="true\n") == "1 3 0.5\n"


def test_argv_zero_uses_source_filename() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main(int argc, char** argv) {\n"
        '    std::cout << argc << " " << argv[0] << " " << argv[1] << std::endl;\n'
        "    return 0;\n"
        "}\n",
        filename="args.hywpy",
    )

    output = _execute(generated, argv=("alpha",))
    assert output.startswith("2 ")
    assert "args.hywpy" in output
    assert output.rstrip().endswith(" alpha")


@pytest.mark.parametrize(
    ("keyword", "fragment"),
    [("union", "union"), ("template", "template"), ("namespace", "namespace")],
)
def test_unsupported_cpp_constructs_report_e1003(keyword: str, fragment: str) -> None:
    if keyword == "union":
        body = "union U { int a; float b; };\nint main() { return 0; }"
    elif keyword == "namespace":
        body = "namespace ns { int x = 1; }\nint main() { return 0; }"
    else:
        body = "template <typename T> T id(T x) { return x; } int main() { return 0; }"
    with pytest.raises(HywpyError) as excinfo:
        _transpile("#include <iostream>\n" + body)

    assert excinfo.value.code == "E1003"
    assert fragment in excinfo.value.message


def test_unmatched_parenthesis_before_closing_brace_reports_bracket_error() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("int main() {\n    if (a > 0) {\n        b = (1 + }\n    return 0;\n}\n")

    error = excinfo.value
    assert error.code == "E1003"
    assert "圆括号 '(' 未闭合" in error.message
    assert "遇到 '}'" in error.message
    assert error.span is not None
    assert error.span.line == 3
    assert error.span.column == 13
    assert error.hint is not None and "是否成对" in error.hint


def test_unmatched_parenthesis_at_end_of_statement_reports_bracket_error() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("int main() {\n    std::cout << (1 + 2;\n}\n")

    error = excinfo.value
    assert error.code == "E1003"
    assert "圆括号 '(' 未闭合" in error.message
    assert error.span is not None
    assert error.span.line == 2
    assert error.span.column == 18


def test_inheritance_reports_clear_e1003() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("class Derived : public Base { };\nint main() { return 0; }\n")
    assert excinfo.value.code == "E1003"
    assert "继承" in excinfo.value.message
