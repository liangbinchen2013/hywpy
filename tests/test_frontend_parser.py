"""Tests for the Lark-based hywpy frontend parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from hywpy.errors import HywpyError
from hywpy.frontend import EmbedBlock, HostCode, parse, parse_file

SAMPLE_PYTHON_HOST = (
    "import math\n\ncpp '''\nint add(int a, int b) { return a + b; }\n'''\nprint(add(1, 2))\n"
)


def test_parse_python_host_with_cpp_block() -> None:
    module = parse(SAMPLE_PYTHON_HOST, filename="main.hywpy")

    assert module.host == "python"
    assert module.source_path == "main.hywpy"
    assert len(module.items) == 3

    first, block, last = module.items
    assert isinstance(first, HostCode)
    assert first.language == "python"
    assert first.text == "import math\n\n"
    assert (first.span.line, first.span.column) == (1, 1)

    assert isinstance(block, EmbedBlock)
    assert block.language == "cpp"
    assert block.code == "\nint add(int a, int b) { return a + b; }\n"
    assert block.code_line == 3
    assert block.code_column == 8
    assert block.token_text == "cpp '''\nint add(int a, int b) { return a + b; }\n'''\n"
    assert block.ends_with_newline
    assert block.newline_count == 3
    assert (block.span.line, block.span.column) == (3, 1)
    assert block.span.source_line == "cpp '''"
    add_offset = block.code.index("add")
    assert block.locate(add_offset) == (4, 5)

    assert isinstance(last, HostCode)
    assert last.text == "print(add(1, 2))\n"
    assert last.span.line == 6
    assert module.host_code == "import math\n\nprint(add(1, 2))\n"
    assert module.has_embeds
    assert module.blocks_for("cpp") == (block,)
    assert module.blocks_for("python") == ()


def test_parse_single_line_block() -> None:
    source = "cpp '''int add(int a, int b) { return a + b; }'''\n"

    module = parse(source)

    assert len(module.items) == 1
    block = module.items[0]
    assert isinstance(block, EmbedBlock)
    assert block.code == "int add(int a, int b) { return a + b; }"
    assert (block.code_line, block.code_column) == (1, 8)
    assert block.locate(block.code.index("add")) == (1, 12)


def test_parse_double_quoted_block() -> None:
    source = 'cpp """\nint x = 1;\n"""\n'

    module = parse(source)

    (block,) = module.blocks
    assert block.code == "\nint x = 1;\n"


def test_parse_block_at_eof_without_trailing_newline() -> None:
    module = parse("x = 1\ncpp '''int y;'''")

    assert len(module.items) == 2
    first, block = module.items
    assert isinstance(first, HostCode)
    assert isinstance(block, EmbedBlock)
    assert block.code == "int y;"
    assert not block.ends_with_newline
    assert block.newline_count == 0
    assert (block.span.line, block.span.column) == (2, 1)


def test_parse_indented_block() -> None:
    source = "if True:\n    cpp '''\n    int x;\n    '''\n"

    module = parse(source)

    (block,) = module.blocks
    assert block.code == "\n    int x;\n    "
    assert block.span.line == 2
    assert block.span.column == 1


def test_parse_cpp_host_with_python_block() -> None:
    source = (
        "#include <iostream>\n"
        "\n"
        "python '''\n"
        "import math\n"
        "\n"
        "def process(data):\n"
        "    return sorted(data, reverse=True)\n"
        "'''\n"
        "\n"
        "int main() { return 0; }\n"
    )

    module = parse(source, host="cpp", filename="main.hywpy")

    assert module.host == "cpp"
    assert len(module.items) == 3
    first, block, last = module.items
    assert isinstance(first, HostCode) and first.language == "cpp"
    assert isinstance(block, EmbedBlock)
    assert block.language == "python"
    assert block.code.startswith("\nimport math\n")
    assert "def process(data):" in block.code
    assert block.locate(block.code.index("import")) == (4, 1)
    assert (block.span.line, block.span.column) == (3, 1)
    assert block.span.source_line == "python '''"
    assert isinstance(last, HostCode) and last.language == "cpp"
    assert last.span.line == 9
    assert "int main()" in last.text


def test_cpp_keyword_not_followed_by_triple_quote_is_host_code() -> None:
    source = "cpp = 1\nprint(cpp)\n"

    module = parse(source)

    assert len(module.items) == 1
    assert isinstance(module.items[0], HostCode)
    assert module.items[0].text == source
    assert not module.has_embeds


def test_empty_source_parses_to_empty_module() -> None:
    module = parse("")

    assert module.items == ()
    assert module.host_code == ""
    assert not module.has_embeds


def test_python_host_code_with_cpp_in_a_string_is_tolerated() -> None:
    source = "print('cpp is not a block')\n"

    module = parse(source)

    assert len(module.items) == 1
    assert isinstance(module.items[0], HostCode)


def test_unclosed_cpp_block_reports_e1001_with_location() -> None:
    source = "import math\ncpp '''\nint add() { return 1; }\n"

    with pytest.raises(HywpyError) as excinfo:
        parse(source, filename="broken.hywpy")

    err = excinfo.value
    assert err.code == "E1001"
    assert err.span is not None
    assert err.span.file == "broken.hywpy"
    assert (err.span.line, err.span.column) == (2, 1)
    assert err.span.source_line == "cpp '''"
    assert "未预期的输入" in err.message
    rendered = err.format()
    assert rendered.startswith("error[E1001]: ")
    assert "--> broken.hywpy:2:1" in rendered
    assert "2 | cpp '''" in rendered


def test_unclosed_python_block_in_cpp_host_reports_e1001() -> None:
    source = "int main() { return 0; }\npython '''\nprint(1)\n"

    with pytest.raises(HywpyError) as excinfo:
        parse(source, host="cpp", filename="broken.hywpy")

    assert excinfo.value.code == "E1001"
    assert excinfo.value.span is not None
    assert (excinfo.value.span.line, excinfo.value.span.column) == (2, 1)


def test_invalid_host_reports_e3003() -> None:
    with pytest.raises(HywpyError) as excinfo:
        parse("", host="rust")  # type: ignore[arg-type]

    assert excinfo.value.code == "E3003"


def test_parse_file_reads_utf8_with_bom(tmp_path: Path) -> None:
    path = tmp_path / "main.hywpy"
    path.write_text("print('你好')\n", encoding="utf-8-sig")

    module = parse_file(path)

    assert module.source_path == str(path)
    assert module.host_code == "print('你好')\n"


def test_parse_file_missing_reports_e3001(tmp_path: Path) -> None:
    missing = tmp_path / "missing.hywpy"

    with pytest.raises(HywpyError) as excinfo:
        parse_file(missing)

    assert excinfo.value.code == "E3001"
    assert "源文件不存在" in excinfo.value.message
    assert excinfo.value.hint is not None
