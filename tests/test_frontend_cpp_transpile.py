"""Tests for transpiling C++-host hywpy modules to Python source."""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout

import pytest

from hywpy.codegen import GeneratedPython
from hywpy.errors import HywpyError
from hywpy.frontend import (
    parse,
    tokenize_cpp,
    transpile_cpp_host,
)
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


def test_tokenize_cpp_skips_comments_and_preprocessor_lines() -> None:
    code = (
        "#include <iostream>\n"
        "#define ANSWER 42\n"
        "using namespace std;\n"
        "int main() {\n"
        '    std::cout << "// not a comment" << "/* also */";  // real\n'
        "    /* block\n"
        "       comment */\n"
        "    a++; b--; c <= 1.5f;\n"
        "    int hex = 0x1Fu;\n"
        "}\n"
    )

    tokens = tokenize_cpp(code)
    texts = [token.text for token in tokens]

    assert "include" not in texts
    assert "define" not in texts
    assert "real" not in texts
    assert "block" not in texts
    assert '"// not a comment"' in texts
    assert '"/* also */"' in texts
    assert "1.5" in texts
    assert "0x1F" in texts
    assert "++" in texts
    assert "--" in texts
    assert "<=" in texts
    assert "::" in texts
    assert tokens[0].line == 3
    assert tokens[0].column == 1


def test_tokenize_cpp_cleans_numbers_and_handles_line_continuations() -> None:
    code = (
        "#define LONG_MACRO(x) \\\n"
        "    ((x) + 1)\n"
        "float f = 2.5f;\n"
        "double d = .5;\n"
        "long n = 10LL;\n"
        "int e = 1e3;\n"
    )

    texts = [token.text for token in tokenize_cpp(code)]

    assert texts == [
        "float",
        "f",
        "=",
        "2.5",
        ";",
        "double",
        "d",
        "=",
        ".5",
        ";",
        "long",
        "n",
        "=",
        "10",
        ";",
        "int",
        "e",
        "=",
        "1e3",
        ";",
    ]


def test_transpile_assignments_increments_and_decrements() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "\n"
        "int main() {\n"
        "    a = 0\n"
        "    a++\n"
        "    a--\n"
        "    a++\n"
        "    ++a\n"
        "    --a\n"
        "    int b = 5;\n"
        "    b++;\n"
        '    std::string s = "hi";\n'
        '    s += "!";\n'
        '    std::cout << a << ":" << b << ":" << s << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert "a = 0" in generated.source
    assert "a += 1" in generated.source
    assert "a -= 1" in generated.source
    assert "int b" not in generated.source
    assert _execute(generated) == "1:6:hi!\n"


def test_transpile_inline_def_and_explicit_python_block_order() -> None:
    generated = _transpile(
        "const int N = 2;\n"
        "python '''\n"
        "BASE = $N + 3\n"
        "'''\n"
        "#include <iostream>\n"
        "int main() {\n"
        "    def scale(x):\n"
        "        return x * BASE\n"
        "    std::cout << scale(4) << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert "BASE = 2 + 3" in generated.source
    assert "def scale(x):" in generated.source
    assert generated.source.index("BASE = 2 + 3") < generated.source.index("def scale(x):")
    assert _execute(generated) == "20\n"


def test_transpile_control_flow_logic_and_ternary() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    int x = 7;\n"
        "    bool ok = !false && (x > 5 || false);\n"
        '    std::string label = ok ? "yes" : "no";\n'
        "    if (x > 10) {\n"
        '        std::cout << "big" << std::endl;\n'
        "    } else if (x > 5 && ok) {\n"
        "        std::cout << label << std::endl;\n"
        "    } else {\n"
        '        std::cout << "small" << std::endl;\n'
        "    }\n"
        "    return 0;\n"
        "}\n"
    )

    assert "if x > 10:" in generated.source
    assert "elif x > 5 and ok:" in generated.source
    assert "else:" in generated.source
    assert "ok ? " not in generated.source
    assert _execute(generated) == "yes\n"


def test_transpile_while_and_for_loops() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    total = 0;\n"
        "    for (int i = 0; i < 5; i++) {\n"
        "        if (i == 2) {\n"
        "            continue;\n"
        "        }\n"
        "        total += i;\n"
        "    }\n"
        "    int j = 3;\n"
        "    while (j > 0) {\n"
        "        total += j;\n"
        "        j--;\n"
        "    }\n"
        "    for (int k = 1; k <= 3; k++) {\n"
        "        total += k;\n"
        "    }\n"
        "    std::cout << total << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert "for i in __import__('builtins').range(0, 5):" in generated.source
    assert "for k in __import__('builtins').range(1, (3) + (1)):" in generated.source
    assert "while j > 0:" in generated.source
    # 0 + 1 + 3 + 4 = 8; while adds 3 + 2 + 1 = 6; k loop adds 1 + 2 + 3 = 6
    assert _execute(generated) == "20\n"


def test_transpile_cpp_functions_and_default_parameters() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int add(int a, int b = 2) {\n"
        "    return a + b;\n"
        "}\n"
        "void greet(const std::string& name) {\n"
        '    std::cout << "hi " << name << std::endl;\n'
        "}\n"
        "int main() {\n"
        '    greet("hywpy");\n'
        '    std::cout << add(3) << "," << add(3, 4) << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert "def add(a, b=2):" in generated.source
    assert "def greet(name):" in generated.source
    assert _execute(generated) == "hi hywpy\n5,7\n"


def test_transpile_std_cout_variants_and_stream_manipulators() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "using namespace std;\n"
        "int main() {\n"
        '    cout << "a" << "b";\n'
        "    cout << endl;\n"
        '    cout << "x" << flush << "y" << endl;\n'
        '    cout << "tail";\n'
        "    return 0;\n"
        "}\n"
    )

    assert "using" not in generated.source
    assert 'print("a", "b", sep="", end="")' in generated.source
    assert 'print("x", "y", sep="")' in generated.source
    assert _execute(generated) == "ab\nxy\ntail"


def test_transpile_containers_and_size_calls() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "int main() {\n"
        "    std::vector<int> v = {3, 1, 2};\n"
        "    std::vector<int> empty;\n"
        "    std::map<std::string, int> m;\n"
        '    std::cout << v.size() << "," << empty.size() << "," << m.size() << std::endl;\n'
        "    for (auto x : v) {\n"
        "        std::cout << x << std::endl;\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )

    assert "v = [3, 1, 2]" in generated.source
    assert "empty = []" in generated.source
    assert "m = {}" in generated.source
    assert "for x in v:" in generated.source
    assert _execute(generated) == "3,0,0\n3\n1\n2\n"


def test_transpile_expression_increment_uses_walrus() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    a = 0;\n"
        '    std::cout << a++ << "," << a << "," << ++a << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert ":=" in generated.source
    assert _execute(generated) == "0,1,2\n"


def test_transpile_main_argc_and_argv() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main(int argc, char** argv) {\n"
        "    std::cout << argc << std::endl;\n"
        "    if (argc > 1) {\n"
        "        std::cout << argv[1] << std::endl;\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )

    assert "import sys as _hywpy_sys" in generated.source
    assert "argc = __import__('builtins').len(_hywpy_sys.argv)" in generated.source
    assert "argv = _hywpy_sys.argv" in generated.source
    assert _execute(generated, argv=("alpha", "beta")) == "3\nalpha\n"


def test_transpile_without_main_arguments_does_not_import_sys() -> None:
    generated = _transpile("int main() { return 0; }\n")

    assert "import sys" not in generated.source


def test_transpile_py_call_and_cast_bridge_syntax() -> None:
    generated = _transpile(
        "python '''\n"
        "def scale(x):\n"
        "    return x * 10\n"
        "'''\n"
        "int main() {\n"
        '    std::cout << py::call("scale", 5).cast<int>() << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert "scale(5)" in generated.source
    assert "py::" not in generated.source
    assert ".cast" not in generated.source
    assert _execute(generated) == "50\n"


def test_transpile_cin_uses_typed_reader() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    int a = 0;\n"
        "    double b;\n"
        "    std::string s;\n"
        "    std::cin >> a >> b >> s;\n"
        '    std::cout << s << ":" << a << ":" << b << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert "from hywpy.runtime import cin as _hywpy_cin" in generated.source
    assert "a = _hywpy_cin.read_int()" in generated.source
    assert "b = _hywpy_cin.read_float()" in generated.source
    assert "s = _hywpy_cin.read_token()" in generated.source
    assert _execute(generated, stdin="7 2.5 hello\n") == "hello:7:2.5\n"


def test_transpile_cin_import_is_emitted_once() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    a = 0;\n"
        "    b = 0;\n"
        "    std::cin >> a;\n"
        "    std::cin >> b;\n"
        "    return 0;\n"
        "}\n"
    )

    assert generated.source.count("from hywpy.runtime import cin as _hywpy_cin") == 1


def test_transpile_supports_semicolonless_lines_and_block_comments() -> None:
    generated = _transpile(
        "/* header comment */\n"
        "int main() {\n"
        "    a = 0\n"
        "    a++\n"
        "    // C++ comment\n"
        "    std::cout << a << std::endl\n"
        "    return 0\n"
        "}\n"
    )

    assert _execute(generated) == "1\n"


def test_transpile_one_line_main_body() -> None:
    generated = _transpile(
        "#include <iostream>\nint main() { a = 4; a++; std::cout << a << std::endl; return 0; }\n"
    )

    assert _execute(generated) == "5\n"


def test_transpile_range_for_with_reverse_range() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    total = 0;\n"
        "    for (int i = 4; i >= 2; i--) {\n"
        "        total = total * 10 + i;\n"
        "    }\n"
        "    std::cout << total << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert "for i in __import__('builtins').range(4, (2) + (-1), -1):" in generated.source
    assert _execute(generated) == "432\n"


def test_transpile_step_two_for_loop_uses_range() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    total = 0;\n"
        "    for (int i = 1; i < 9; i += 2) {\n"
        "        total += i;\n"
        "    }\n"
        "    std::cout << total << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert "for i in __import__('builtins').range(1, 9, 2):" in generated.source
    assert _execute(generated) == "16\n"


def test_transpile_complex_for_condition_falls_back_to_while() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    total = 0;\n"
        "    for (int i = 1; i * i < 20; i++) {\n"
        "        total += i;\n"
        "    }\n"
        "    std::cout << total << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert "while i * i < 20:" in generated.source
    assert "i += 1" in generated.source
    assert _execute(generated) == "10\n"


def test_transpile_source_map_tracks_original_lines() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "\n"
        "int main() {\n"
        "    def add(a, b):\n"
        "        return a + b\n"
        "    a = 0;\n"
        "    a++;\n"
        "    std::cout << add(3, 5) << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    lines = generated.source.splitlines()
    assert len(generated.line_map) == len(lines)
    assert generated.original_line(1) == 4
    assert generated.original_line(2) == 5
    add_index = next(i for i, line in enumerate(lines, 1) if "a = 0" in line)
    assert generated.original_line(add_index) == 6
    print_index = next(i for i, line in enumerate(lines, 1) if "print" in line)
    assert generated.original_line(print_index) == 8


def test_transpile_missing_main_raises_e1003() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("python '''\nprint(1)\n'''\nint helper() { return 1; }\n")

    error = excinfo.value
    assert error.code == "E1003"
    assert "缺少 main()" in error.message
    assert error.span is not None
    assert error.span.line == 1
    assert "C++ 宿主程序必须定义" in (error.hint or "")


def test_transpile_unclosed_brace_reports_opening_span() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("int main() {\n    if (true) {\n        std::cout << 1;\n    }\n")

    error = excinfo.value
    assert error.code == "E1003"
    assert "缺少匹配的 '}'" in error.message
    assert error.span is not None
    assert error.span.line == 1
    assert error.span.source_line == "int main() {"


def test_transpile_unsupported_do_while_raises_e1003() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("int main() {\n    do { } while (true);\n}\n")

    assert excinfo.value.code == "E1003"
    assert "do...while" in excinfo.value.message
    assert excinfo.value.span is not None
    assert excinfo.value.span.line == 2


def test_transpile_control_statement_requires_parentheses() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("int main() {\n    if true { }\n}\n")

    assert excinfo.value.code == "E1003"
    assert "缺少 '('" in excinfo.value.message


def test_transpile_else_without_if_raises_e1003() -> None:
    with pytest.raises(HywpyError) as excinfo:
        _transpile("int main() {\n    else { }\n}\n")

    assert excinfo.value.code == "E1003"
    assert "else 没有对应的 if" in excinfo.value.message


def test_transpile_rejects_python_host_module() -> None:
    module = parse("print(1)\n", host="python")

    with pytest.raises(ValueError, match="C\\+\\+ 宿主"):
        transpile_cpp_host(module)


def test_transpile_global_declarations_and_empty_blocks() -> None:
    generated = _transpile(
        "const int N = 10;\n"
        "double rate = 2.5;\n"
        "bool enabled = true;\n"
        "int uninitialized;\n"
        "int main() {\n"
        "    ;\n"
        "    if (enabled) {\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )

    assert "N = 10" in generated.source
    assert "rate = 2.5" in generated.source
    assert "enabled = True" in generated.source
    assert "uninitialized = 0" in generated.source
    assert "pass" in generated.source
    assert _execute(generated) == ""


def test_tokenize_cpp_recognizes_floor_division_but_skips_comments() -> None:
    code = (
        "int main() {\n"
        "    // full line comment\n"
        "    mid = (l + r) // 2\n"
        "    int x = 1; // trailing comment\n"
        "    if (x > 0) // control header comment\n"
        "        x++;\n"
        "    return 0;\n"
        "}\n"
    )

    texts = [token.text for token in tokenize_cpp(code)]

    assert texts.count("//") == 1
    assert texts.index("//") == texts.index("2") - 1
    assert "full" not in texts
    assert "trailing" not in texts
    assert "control" not in texts


def test_transpile_braced_python_def_functions_and_floor_division() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "def build(node, l, r, arr, tree) {\n"
        "    if(l == r) {\n"
        "        tree[node] = arr[l]\n"
        "        return\n"
        "    }\n"
        "    mid = (l + r) // 2\n"
        "    build(node * 2, l, mid, arr, tree)\n"
        "    build(node * 2 + 1, mid + 1, r, arr, tree)\n"
        "    tree[node] = tree[node * 2] + tree[node * 2 + 1]\n"
        "}\n"
        "int main() {\n"
        "    arr = [1, 2, 3, 4, 5]\n"
        "    tree = [0] * 20\n"
        "    build(1, 0, 4, arr, tree)\n"
        "    std::cout << tree[1] << std::endl;\n"
        "    return 0\n"
        "}\n"
    )

    assert "def build(node, l, r, arr, tree):" in generated.source
    assert "mid = ( l + r ) // 2" in generated.source
    assert _execute(generated) == "15\n"


def test_transpile_user_segment_tree_program_end_to_end() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "#include <vector>\n"
        "\n"
        "def build(node, l, r, arr, tree) {\n"
        "    if(l == r) {\n"
        "        tree[node] = arr[l]\n"
        "        return\n"
        "    }\n"
        "    mid = (l + r) // 2\n"
        "    build(node * 2, l, mid, arr, tree)\n"
        "    build(node * 2 + 1, mid + 1, r, arr, tree)\n"
        "    tree[node] = tree[node * 2] + tree[node * 2 + 1]\n"
        "}\n"
        "\n"
        "def update(node, l, r, idx, val, tree) {\n"
        "    if(l == r) {\n"
        "        tree[node] = val\n"
        "        return\n"
        "    }\n"
        "    mid = (l + r) // 2\n"
        "    if(idx <= mid) {\n"
        "        update(node * 2, l, mid, idx, val, tree)\n"
        "    } else {\n"
        "        update(node * 2 + 1, mid + 1, r, idx, val, tree)\n"
        "    }\n"
        "    tree[node] = tree[node * 2] + tree[node * 2 + 1]\n"
        "}\n"
        "\n"
        "def query(node, l, r, ql, qr, tree) {\n"
        "    if(ql <= l && r <= qr) {\n"
        "        return tree[node]\n"
        "    }\n"
        "    mid = (l + r) // 2\n"
        "    res = 0\n"
        "    if(ql <= mid) {\n"
        "        res = res + query(node * 2, l, mid, ql, qr, tree)\n"
        "    }\n"
        "    if(qr > mid) {\n"
        "        res = res + query(node * 2 + 1, mid + 1, r, ql, qr, tree)\n"
        "    }\n"
        "    return res\n"
        "}\n"
        "\n"
        "int main(){\n"
        "    n = 0\n"
        "    std::cin >> n;\n"
        "    arr = []\n"
        "    for(int i = 0; i < n; i++) {\n"
        "        x = 0\n"
        "        std::cin >> x;\n"
        "        arr.append(x)\n"
        "    }\n"
        "    tree = [0] * (4 * n)\n"
        "    build(1, 0, n - 1, arr, tree)\n"
        "    q = 0\n"
        "    std::cin >> q;\n"
        "    for(int i = 0; i < q; i++) {\n"
        "        op = 0\n"
        "        std::cin >> op;\n"
        "        if(op == 1) {\n"
        "            idx = 0\n"
        "            val = 0\n"
        "            std::cin >> idx;\n"
        "            std::cin >> val;\n"
        "            update(1, 0, n - 1, idx, val, tree)\n"
        "        } else {\n"
        "            l = 0\n"
        "            r = 0\n"
        "            std::cin >> l;\n"
        "            std::cin >> r;\n"
        "            ans = query(1, 0, n - 1, l, r, tree)\n"
        "            std::cout << ans;\n"
        "        }\n"
        "    }\n"
        "}\n"
    )

    assert generated.source.startswith("def build(node, l, r, arr, tree):")
    assert generated.source.count("// 2") == 3
    assert (
        _execute(
            generated,
            stdin="5\n1 2 3 4 5\n3\n1 2 10\n2 1 5\n2 1 3\n",
        )
        == "2116"
    )


def test_transpile_functions_globalize_mutated_top_level_variables() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int total = 0;\n"
        "int bump(int x) {\n"
        "    total = total + x;\n"
        "    return total;\n"
        "}\n"
        "int main() {\n"
        '    std::cout << bump(2) << " " << bump(3) << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert "def bump(x):\n    global total\n    total = total + x\n" in generated.source
    assert _execute(generated) == "2 5\n"


def test_transpile_functions_keep_parameters_and_locals_local() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int value = 10;\n"
        "int same(int value) {\n"
        "    value = value + 1;\n"
        "    local = value * 2;\n"
        "    return local;\n"
        "}\n"
        "int main() {\n"
        '    std::cout << same(2) << ":" << value << std::endl;\n'
        "    return 0;\n"
        "}\n"
    )

    assert "global value" not in generated.source
    assert "global local" not in generated.source
    assert _execute(generated) == "6:10\n"


def test_transpile_python_colon_for_loop_with_cpp_builtins() -> None:
    generated = _transpile(
        "#include <bits/stdc++.h>\n"
        "using namespace std;\n"
        "int main(){\n"
        "    a = 15\n"
        "    int sum = 0;\n"
        "    cin >> a;\n"
        "    for i in range(1,a):\n"
        "        sum += i;\n"
        "    cout << sum << '\\n';\n"
        "}\n"
    )

    assert "for i in __import__('builtins').range" in generated.source
    assert "    sum += i" in generated.source
    assert _execute(generated, stdin="6\n") == "15\n"


def test_transpile_python_colon_if_elif_else_while_and_one_line_suite() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    int score = 0;\n"
        "    for i in range(1, 5):\n"
        "        if i % 2 == 0:\n"
        "            score += i\n"
        "        elif i == 3:\n"
        "            score += 10\n"
        "        else:\n"
        "            score += 1\n"
        "    int x = 3;\n"
        "    while x > 0:\n"
        "        score += x;\n"
        "        x -= 1\n"
        "    if score > 20: score += 1\n"
        "    std::cout << score << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    assert "_hywpy_mod(i, 2) == 0:" in generated.source
    assert "elif i == 3:" in generated.source
    assert "while x > 0:" in generated.source
    assert _execute(generated) == "24\n"


def test_transpile_python_colon_header_nested_inside_braced_cpp_block() -> None:
    generated = _transpile(
        "#include <iostream>\n"
        "int main() {\n"
        "    total = 0;\n"
        "    for (int i = 0; i < 3; i++) {\n"
        "        for j in range(1, i + 2):\n"
        "            if (j % 2 == 0) {\n"
        "                total += j;\n"
        "            } else:\n"
        "                total += 1;\n"
        "    }\n"
        "    std::cout << total << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )

    # i=0 adds 1; i=1 adds 1 + 2; i=2 adds 1 + 2 + 1 => 8
    assert _execute(generated) == "8\n"
