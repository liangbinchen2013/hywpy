"""Tests for the top-level C++ function scanner used by auto-binding."""

from __future__ import annotations

from hywpy.bridge.cpp_scan import FunctionDecl, Param, scan_functions


def test_scans_simple_function_with_offsets() -> None:
    code = "int add(int a, int b) {\n    return a + b;\n}\n"
    decls = scan_functions(code)
    assert decls == [
        FunctionDecl(
            name="add",
            qualified_name="add",
            return_type="int",
            return_offset=code.index("int add"),
            params=(
                Param("int", "a", code.index("int a,")),
                Param("int", "b", code.index("int b)")),
            ),
            offset=code.index("add"),
        )
    ]


def test_parses_templates_const_refs_and_names() -> None:
    code = "std::vector<int> sort_desc(const std::vector<int>& values) {\n    return values;\n}\n"
    (decl,) = scan_functions(code)
    assert decl.return_type == "std::vector<int>"
    assert decl.name == "sort_desc"
    assert decl.params == (
        Param("const std::vector<int>&", "values", code.index("const std::vector<int>&")),
    )


def test_parses_unnamed_and_default_params() -> None:
    code = (
        "int clamp(int value, int low = 0, std::map<std::string, int> table) {\n"
        "    return value;\n"
        "}\n"
    )
    (decl,) = scan_functions(code)
    assert decl.params == (
        Param("int", "value", code.index("int value")),
        Param("int", "low", code.index("int low"), "0"),
        Param("std::map<std::string, int>", "table", code.index("std::map")),
    )

    (unnamed,) = scan_functions("int noop(int, double) { return 0; }")
    assert [param.name for param in unnamed.params] == [None, None]
    assert [param.type for param in unnamed.params] == ["int", "double"]


def test_treats_void_parameter_list_as_empty() -> None:
    (decl,) = scan_functions("int nothing(void) { return 0; }")
    assert decl.params == ()
    (empty,) = scan_functions("int also_empty() { return 0; }")
    assert empty.params == ()


def test_skips_comments_strings_and_preprocessor_lines() -> None:
    code = (
        "// int fake() { return 1; }\n"
        "/* int also_fake() { return 2; } */\n"
        "#define MACRO(x) int macro_fn() { return 3; }\n"
        'const char* message = "int bogus() { return 4; }";\n'
        "int real(int x) {\n"
        '    const char* brace = "}";\n'
        "    return x + 1;\n"
        "}\n"
        "int after() { return 0; }\n"
    )
    decls = scan_functions(code)
    assert [decl.name for decl in decls] == ["real", "after"]
    assert decls[0].params == (Param("int", "x", code.index("int x")),)


def test_scans_namespaces_with_qualified_names() -> None:
    code = (
        "namespace math {\n"
        "int add(int a, int b) { return a + b; }\n"
        "namespace inner {\n"
        "double half(double value) { return value / 2; }\n"
        "}\n"
        "}\n"
        "int top() { return 1; }\n"
    )
    decls = scan_functions(code)
    assert [(decl.name, decl.qualified_name) for decl in decls] == [
        ("add", "math::add"),
        ("half", "math::inner::half"),
        ("top", "top"),
    ]
    assert decls[0].offset == code.index("add")


def test_skips_classes_structs_templates_main_and_lambdas() -> None:
    code = (
        "class Widget {\n"
        "public:\n"
        "    Widget() {}\n"
        "    int size() { return 1; }\n"
        "};\n"
        "struct Point { int x; int y; };\n"
        "template <typename T>\n"
        "T identity(T value) { return value; }\n"
        "auto square = [](int x) { return x * x; };\n"
        "std::vector<int> values = {1, 2, 3};\n"
        "int main() { return 0; }\n"
        "int keep() { return 1; }\n"
    )
    assert [decl.name for decl in scan_functions(code)] == ["keep"]


def test_strips_storage_specifiers_from_return_type() -> None:
    code = "static inline int helper(int x) {\n    return x;\n}\n"
    (decl,) = scan_functions(code)
    assert decl.return_type == "int"
    assert decl.return_offset == code.index("int helper")
    assert decl.name == "helper"


def test_parses_multiline_signature_and_offsets() -> None:
    code = "int\nmultiply(\n    int a,\n    int b\n)\n{\n    return a * b;\n}\n"
    (decl,) = scan_functions(code)
    assert decl.name == "multiply"
    assert decl.return_type == "int"
    assert decl.return_offset == code.index("int")
    assert decl.offset == code.index("multiply")
    assert decl.params == (
        Param("int", "a", code.index("int a")),
        Param("int", "b", code.index("int b")),
    )


def test_returns_empty_when_no_functions() -> None:
    assert scan_functions("") == []
    assert scan_functions("int value = 42;\n") == []
