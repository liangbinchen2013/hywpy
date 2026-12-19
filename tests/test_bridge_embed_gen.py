"""Tests for C++ host executable generation with embedded Python."""

from __future__ import annotations

import pytest

from hywpy.bridge import HOST_ENTRY_NAME, generate_embedded_executable
from hywpy.errors import HywpyError
from hywpy.frontend import parse


def _module(source: str, filename: str = "embed.hywpy"):
    return parse(source, host="cpp", filename=filename)


def test_generates_embed_executable_for_simple_cpp_host() -> None:
    module = _module(
        "#include <iostream>\n"
        "#include <vector>\n"
        "\n"
        "python '''\n"
        "def process(data):\n"
        "    return sorted(data, reverse=True)\n"
        "'''\n"
        "\n"
        "int main() {\n"
        "    return 0;\n"
        "}\n"
    )
    result = generate_embedded_executable(module)
    assert result.host_main_params == 0
    assert result.embedded_script == ("def process(data):\n    return sorted(data, reverse=True)\n")
    assert "int hywpy_host_main() {" in result.cpp_source
    assert "int main(int argc, char** argv) {" in result.cpp_source
    assert "return hywpy_host_main();" in result.cpp_source
    assert "return hywpy_host_main(argc, argv);" not in result.cpp_source
    assert "int main() {" not in result.cpp_source
    assert "#include <pybind11/embed.h>" in result.cpp_source
    assert "namespace py = pybind11;" in result.cpp_source
    assert "hywpy_bridge::CallResult call(" in result.cpp_source
    assert 'R"HYWPY_PY(' in result.cpp_source
    assert "def process(data):" in result.cpp_source
    assert result.cpp_source.index("#include <iostream>") < result.cpp_source.index(
        "int main(int argc"
    )


def test_main_parameters_are_forwarded() -> None:
    module = _module(
        "python '''\nx = 1\n'''\n"
        "int main(int argc, char** argv) {\n"
        "    return argc > 0 ? 0 : 1;\n"
        "}\n"
    )
    result = generate_embedded_executable(module)
    assert result.host_main_params == 2
    assert "return hywpy_host_main(argc, argv);" in result.cpp_source


def test_main_with_one_parameter_forwards_argc() -> None:
    module = _module("int main(int argc) { return 0; }\n")
    result = generate_embedded_executable(module)
    assert result.host_main_params == 1
    assert "return hywpy_host_main(argc);" in result.cpp_source
    assert result.embedded_script == ""
    assert 'R"HYWPY_PY()HYWPY_PY"' in result.cpp_source


def test_main_multiline_signature_and_void_parameter() -> None:
    module = _module("int main(\n    void\n) {\n    return 0;\n}\n")
    result = generate_embedded_executable(module)
    assert result.host_main_params == 0
    assert "int hywpy_host_main(\n    void\n) {" in result.cpp_source


def test_multiple_python_blocks_are_concatenated_in_order() -> None:
    module = _module(
        "python '''\nA = 1\n'''\n"
        "int helper() { return 0; }\n"
        "python '''\nB = 2\n'''\n"
        "int main() { return helper(); }\n"
    )
    result = generate_embedded_executable(module)
    assert result.embedded_script == "A = 1\n\nB = 2\n"
    assert "int helper() { return 0; }" in result.cpp_source
    assert 'R"HYWPY_PY(A = 1\n\nB = 2\n)HYWPY_PY"' in result.cpp_source


def test_block_codes_override_python_blocks() -> None:
    module = _module("const int N = 3;\npython '''\nvalue = $N\n'''\nint main() { return 0; }\n")
    (block,) = module.blocks
    result = generate_embedded_executable(
        module,
        block_codes={block: "value = 3\n"},
    )
    assert result.embedded_script == "value = 3\n"
    assert "value = 3" in result.cpp_source
    assert "$N" not in result.cpp_source


def test_raw_string_delimiter_avoids_script_contents() -> None:
    module = _module("python '''\ntext = ')HYWPY_PY\"'\n'''\nint main() { return 0; }\n")
    result = generate_embedded_executable(module)
    assert 'R"HYWPY_PY_(' in result.cpp_source
    assert ')HYWPY_PY_"' in result.cpp_source


def test_main_in_comments_and_strings_is_not_renamed_or_detected() -> None:
    module = _module(
        "// int main() { return 1; }\n"
        'const char* text = "int main() {";\n'
        "python '''\nvalue = 1\n'''\n"
        "int main() {\n"
        "    return 0;\n"
        "}\n"
    )
    result = generate_embedded_executable(module)
    assert "// int main() { return 1; }" in result.cpp_source
    assert 'const char* text = "int main() {";' in result.cpp_source
    assert "int hywpy_host_main() {" in result.cpp_source
    assert result.host_main_params == 0


def test_missing_host_main_reports_e5001() -> None:
    module = _module("python '''\nx = 1\n'''\nint helper() { return 1; }\n")
    with pytest.raises(HywpyError) as excinfo:
        generate_embedded_executable(module)
    error = excinfo.value
    assert error.code == "E5001"
    assert "main()" in error.message
    assert error.hint is not None


def test_python_host_module_is_rejected() -> None:
    module = parse("cpp '''\nint f() { return 1; }\n'''\n", host="python")
    with pytest.raises(ValueError, match="C\\+\\+ 宿主"):
        generate_embedded_executable(module)


def test_header_line_numbers_are_preserved_for_host_code() -> None:
    source = (
        "#include <iostream>\n"  # line 1
        "python '''\n"  # line 2
        "x = 1\n"  # line 3
        "y = 2\n"  # line 4
        "'''\n"  # line 5
        "int main() {\n"  # line 6
        "    return 0;\n"  # line 7
        "}\n"  # line 8
    )
    module = _module(source)
    result = generate_embedded_executable(module)
    host_part = result.cpp_source.split("namespace py = pybind11;\n", 1)[1]
    lines = host_part.splitlines()
    assert lines[1] == "#include <iostream>"
    assert lines[6] == "int hywpy_host_main() {"


def test_host_entry_name_constant() -> None:
    assert HOST_ENTRY_NAME == "hywpy_host_main"
