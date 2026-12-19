"""Tests for splitting parsed modules into host fragments and embed blocks."""

from __future__ import annotations

from hywpy.frontend import HostFragment, SplitResult, parse, split


def test_split_python_host_preserves_order() -> None:
    source = "a = 1\ncpp '''int f();'''\nb = 2\ncpp \"\"\"\nint g();\n\"\"\"\n"

    result = split(parse(source))

    assert isinstance(result, SplitResult)
    assert result.host == "python"
    assert [fragment.text for fragment in result.host_fragments] == ["a = 1\n", "b = 2\n"]
    assert all(isinstance(fragment, HostFragment) for fragment in result.host_fragments)
    assert result.host_code == "a = 1\nb = 2\n"
    assert [block.code for block in result.embed_blocks] == ["int f();", "\nint g();\n"]
    assert result.blocks_for("cpp") == result.embed_blocks
    assert result.blocks_for("python") == ()


def test_split_cpp_host_with_python_block() -> None:
    source = "#include <vector>\npython '''import math'''\nint main() { return 0; }\n"

    result = split(parse(source, host="cpp"))

    assert result.host == "cpp"
    assert [fragment.text for fragment in result.host_fragments] == [
        "#include <vector>\n",
        "int main() { return 0; }\n",
    ]
    assert [block.language for block in result.embed_blocks] == ["python"]
    assert result.embed_blocks[0].code == "import math"
    assert result.blocks_for("python") == result.embed_blocks
    assert result.blocks_for("cpp") == ()


def test_split_host_only_module() -> None:
    source = "print('hello')\n"

    result = split(parse(source))

    assert [fragment.text for fragment in result.host_fragments] == [source]
    assert result.embed_blocks == ()
    assert result.host_code == source


def test_split_block_only_module() -> None:
    result = split(parse("cpp '''int x;'''\n"))

    assert result.host_fragments == ()
    assert result.host_code == ""
    assert len(result.embed_blocks) == 1


def test_split_empty_module() -> None:
    result = split(parse(""))

    assert result.host == "python"
    assert result.host_fragments == ()
    assert result.embed_blocks == ()
