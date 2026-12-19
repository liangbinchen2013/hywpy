"""Tests for extracting inline Python ``def`` blocks from C++ host code."""

from __future__ import annotations

from hywpy.frontend.inline_python import (
    extract_inline_python,
    has_inline_python_defs,
)


def test_extracts_inline_def_and_preserves_line_numbers() -> None:
    source = (
        "#include <iostream>\n"  # line 1
        "\n"  # line 2
        "int main() {\n"  # line 3
        "    def add(a, b):            // C++ comment\n"  # line 4
        "        return a + b\n"  # line 5
        "    std::cout << add(3, 5);\n"  # line 6
        "    return 0;\n"  # line 7
        "}\n"  # line 8
    )
    result = extract_inline_python(source)
    assert len(result.functions) == 1
    function = result.functions[0]
    assert function.name == "add"
    assert function.code == "def add(a, b):\n    return a + b\n"
    assert (function.line, function.column) == (4, 5)
    assert function.indent_width == 4
    assert result.host_code == (
        "#include <iostream>\n\nint main() {\n\n\n    std::cout << add(3, 5);\n    return 0;\n}\n"
    )
    assert result.host_code.count("\n") == source.count("\n")


def test_extracts_multiple_defs_and_nested_bodies() -> None:
    source = (
        "int main() {\n"
        "    def classify(x):\n"
        "        if x > 0:\n"
        "            return 'positive'\n"
        "        return 'other'\n"
        "\n"
        "    def greet(name):\n"
        "        return 'hi ' + name\n"
        "    return 0;\n"
        "}\n"
    )
    result = extract_inline_python(source)
    assert [function.name for function in result.functions] == ["classify", "greet"]
    assert result.functions[0].code == (
        "def classify(x):\n    if x > 0:\n        return 'positive'\n    return 'other'\n"
    )
    assert result.functions[0].line == 2
    assert result.functions[1].code == "def greet(name):\n    return 'hi ' + name\n"
    assert result.functions[1].line == 7
    assert "def " not in result.host_code
    assert result.host_code.count("\n") == source.count("\n")


def test_extracts_one_line_suite() -> None:
    source = "int main() {\n    def inc(x): return x + 1\n    return inc(1);\n}\n"
    result = extract_inline_python(source)
    assert result.functions[0].code == "def inc(x): return x + 1\n"
    assert result.functions[0].line == 2
    assert result.host_code == "int main() {\n\n    return inc(1);\n}\n"


def test_extracts_top_level_def() -> None:
    source = "def add(a, b):\n    return a + b\nint main() {\n    return add(1, 2);\n}\n"
    result = extract_inline_python(source)
    assert result.functions[0].code == "def add(a, b):\n    return a + b\n"
    assert (result.functions[0].line, result.functions[0].column) == (1, 1)
    assert result.functions[0].indent_width == 0
    assert result.host_code == "\n\nint main() {\n    return add(1, 2);\n}\n"


def test_ignores_def_in_comments_strings_and_preprocessor() -> None:
    source = (
        "// def fake():\n"
        "/*\n"
        "    def hidden():\n"
        "        return 1\n"
        "*/\n"
        'const char* text = "def nope():\\n";\n'
        "#define HYWP_DEF def macro():\n"
        "int main() { return 0; }\n"
    )
    result = extract_inline_python(source)
    assert result.functions == ()
    assert result.host_code == source


def test_ignores_def_without_colon() -> None:
    source = "int main() {\n    def add(a, b) = 0;\n    return 0;\n}\n"
    result = extract_inline_python(source)
    assert result.functions == ()
    assert result.host_code == source


def test_preserves_python_floor_division_in_body() -> None:
    source = "int main() {\n    def half(x):\n        return x // 2\n    return 0;\n}\n"
    result = extract_inline_python(source)
    assert result.functions[0].code == "def half(x):\n    return x // 2\n"


def test_strips_header_cpp_comment_but_keeps_strings_with_slashes() -> None:
    source = (
        "int main() {\n"
        '    def fetch(url="http://example.com"):  // default url\n'
        "        return url\n"
        "    return 0;\n"
        "}\n"
    )
    result = extract_inline_python(source)
    function = result.functions[0]
    assert function.code == ('def fetch(url="http://example.com"):\n    return url\n')


def test_keeps_python_comment_after_colon_as_block_header() -> None:
    source = "int main() {\n    def add(a, b):  # sum\n        return a + b\n    return 0;\n}\n"
    result = extract_inline_python(source)
    assert result.functions[0].code == "def add(a, b):  # sum\n    return a + b\n"


def test_def_without_body_is_extracted_for_validation() -> None:
    source = "int main() {\n    def add(a, b): // missing\n    return 0;\n}\n"
    result = extract_inline_python(source)
    assert result.functions[0].code == "def add(a, b):\n"
    assert "def add" not in result.host_code


def test_start_line_offsets_reported_lines() -> None:
    source = "int main() {\n    def add(a, b):\n        return a + b\n    return 0;\n}\n"
    result = extract_inline_python(source, start_line=10)
    assert result.functions[0].line == 11
    assert has_inline_python_defs(source) is True
    assert has_inline_python_defs("int main() { return 0; }\n") is False


def test_empty_source() -> None:
    result = extract_inline_python("")
    assert result.host_code == ""
    assert result.functions == ()
