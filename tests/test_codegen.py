import json

import pytest

from hywpy.codegen import BRIDGE_IMPORT_COMMENT, dump_source_map, generate_python_entry
from hywpy.frontend.parser import parse

SINGLE_BLOCK = """\
import math

cpp '''
int add(int a, int b) { return a + b; }
'''

print(add(3, 4))
"""

MULTIPLE_BLOCKS = """\
cpp '''
int add(int a, int b) { return a + b; }
'''
x = add(3, 4)
cpp '''
int scale(int x) { return x * 2; }
'''
print(scale(x))
"""


def test_generate_python_entry_replaces_block_with_import():
    module = parse(SINGLE_BLOCK, filename="main.hywpy")

    result = generate_python_entry(module, exported_names=("add",))

    assert result.source == (
        "import math\n"
        "\n"
        f"from _hywpy_ext import add  # {BRIDGE_IMPORT_COMMENT}\n"
        "\n"
        "\n"
        "\n"
        "print(add(3, 4))\n"
    )
    assert result.imported_names == ("add",)
    assert result.line_map == (1, 2, 3, 4, 5, 6, 7)
    compile(result.source, "main.py", "exec")


def test_generate_python_entry_keeps_imports_only_on_first_block():
    module = parse(MULTIPLE_BLOCKS, filename="main.hywpy")

    result = generate_python_entry(module, exported_names=("add", "scale"))

    assert result.source == (
        f"from _hywpy_ext import add, scale  # {BRIDGE_IMPORT_COMMENT}\n"
        "\n"
        "\n"
        "x = add(3, 4)\n"
        "\n"
        "\n"
        "\n"
        "print(scale(x))\n"
    )
    assert result.imported_names == ("add", "scale")
    assert result.line_map == (1, 2, 3, 4, 5, 6, 7, 8)
    compile(result.source, "main.py", "exec")


def test_generate_python_entry_without_blocks_is_unchanged():
    source = 'print("hi")\n'
    module = parse(source, filename="pure.hywpy")

    result = generate_python_entry(module, exported_names=("ignored",))

    assert result.source == source
    assert result.imported_names == ()
    assert result.line_map == (1,)


def test_generate_python_entry_blocks_without_exported_names_become_blank_lines():
    source = """\
cpp '''
struct Point { int x; };
'''
print('ok')
"""
    module = parse(source, filename="struct_only.hywpy")

    result = generate_python_entry(module)

    assert result.source == "\n\n\nprint('ok')\n"
    assert result.imported_names == ()
    assert result.line_map == (1, 2, 3, 4)
    compile(result.source, "main.py", "exec")


def test_generate_python_entry_eof_block_without_newline():
    source = "print('before')\ncpp '''int one() { return 1; }'''"
    module = parse(source, filename="eof.hywpy")

    result = generate_python_entry(module, exported_names=("one",))

    assert result.source == (
        f"print('before')\nfrom _hywpy_ext import one  # {BRIDGE_IMPORT_COMMENT}"
    )
    assert result.imported_names == ("one",)
    assert result.line_map == (1, 2)


def test_generate_python_entry_preserves_indented_block():
    source = """\
def setup():
    cpp '''
    int answer() { return 42; }
    '''
    return answer()
"""
    module = parse(source, filename="indented.hywpy")

    result = generate_python_entry(module, exported_names=("answer",))

    assert result.source == (
        "def setup():\n"
        f"    from _hywpy_ext import answer  # {BRIDGE_IMPORT_COMMENT}\n"
        "\n"
        "\n"
        "    return answer()\n"
    )
    assert result.line_map == (1, 2, 3, 4, 5)
    compile(result.source, "main.py", "exec")


def test_generate_python_entry_custom_extension_name():
    module = parse(
        "cpp '''\nint a() { return 1; }\nint b() { return 2; }\n'''\n",
        filename="custom.hywpy",
    )

    result = generate_python_entry(module, extension_name="_custom_ext", exported_names=["b", "a"])

    assert result.source.startswith(f"from _custom_ext import b, a  # {BRIDGE_IMPORT_COMMENT}\n")
    assert result.imported_names == ("b", "a")
    assert len(result.line_map) == result.source.count("\n")


def test_generate_python_entry_rejects_cpp_host_module():
    module = parse("python '''\nprint(1)\n'''\n", host="cpp", filename="main.hywpy")

    with pytest.raises(ValueError, match="仅支持 Python 宿主模块"):
        generate_python_entry(module)


def test_original_line_maps_generated_line_to_source_line():
    module = parse(SINGLE_BLOCK, filename="main.hywpy")
    result = generate_python_entry(module, exported_names=("add",))

    assert result.original_line(1) == 1
    assert result.original_line(7) == 7
    assert result.original_line(0) is None
    assert result.original_line(8) is None


def test_source_map_payload_and_dump():
    module = parse(SINGLE_BLOCK, filename="main.hywpy")
    result = generate_python_entry(module, exported_names=("add",))

    payload = result.source_map("主程序.hywpy")

    assert payload == {
        "version": 1,
        "source": "主程序.hywpy",
        "lines": [1, 2, 3, 4, 5, 6, 7],
    }
    dumped = dump_source_map(result, source_path="主程序.hywpy")
    assert dumped.endswith("\n")
    assert json.loads(dumped) == payload
    assert "主程序.hywpy" in dumped
