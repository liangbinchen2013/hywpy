"""Lark-based parser turning hywpy source into host code and embed block nodes."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path

from lark import Lark, Token
from lark.exceptions import UnexpectedCharacters, UnexpectedInput, UnexpectedToken

from hywpy.config import Host
from hywpy.errors import HywpyError, SourceSpan
from hywpy.frontend.ast_nodes import EmbedBlock, HostCode, Module, ModuleItem

_GRAMMAR_PATH = Path(__file__).with_name("grammar.lark")
_GRAMMAR_TEXT = _GRAMMAR_PATH.read_text(encoding="utf-8")

_START_RULES: dict[Host, str] = {"python": "python_host", "cpp": "cpp_host"}
_BLOCK_LANGUAGE: dict[str, Host] = {"CPP_BLOCK": "cpp", "PY_BLOCK": "python"}
_HOST_TOKEN_LANGUAGE: dict[str, Host] = {"PY_HOST_CODE": "python", "CPP_HOST_CODE": "cpp"}

_OPENING_RE = re.compile(r"^[ \t]*(?:cpp|python)[ \t]+('''|\"\"\")")


@cache
def _parser(host: Host) -> Lark:
    return Lark(_GRAMMAR_TEXT, start=_START_RULES[host], parser="lalr")


def _line_at(lines: list[str], line: int) -> str | None:
    if 1 <= line <= len(lines):
        return lines[line - 1]
    return None


def _token_span(token: Token, lines: list[str], filename: str) -> SourceSpan:
    text = str(token)
    first_line = text.split("\n", 1)[0]
    return SourceSpan(
        file=filename,
        line=token.line,
        column=token.column,
        length=max(len(first_line), 1),
        source_line=_line_at(lines, token.line),
    )


def _build_host_code(token: Token, lines: list[str], filename: str) -> HostCode:
    return HostCode(
        language=_HOST_TOKEN_LANGUAGE[token.type],
        text=str(token),
        span=_token_span(token, lines, filename),
    )


def _build_block(token: Token, lines: list[str], filename: str) -> EmbedBlock:
    text = str(token)
    opening = _OPENING_RE.match(text)
    if opening is None:  # pragma: no cover - guarded by the grammar terminals
        raise HywpyError(
            "E1001",
            "无法识别的嵌入块起始标记",
            span=_token_span(token, lines, filename),
        )

    quote = opening.group(1)
    body_start = opening.end()
    body_end = text.rfind(quote, body_start)
    code = text[body_start:body_end]
    prefix = text[:body_start]

    newlines_before = prefix.count("\n")
    code_line = token.line + newlines_before
    if newlines_before:
        code_column = len(prefix) - prefix.rfind("\n")
    else:
        code_column = token.column + len(prefix)

    return EmbedBlock(
        language=_BLOCK_LANGUAGE[token.type],
        code=code,
        token_text=text,
        span=_token_span(token, lines, filename),
        code_line=code_line,
        code_column=code_column,
    )


def _describe_unexpected(exc: UnexpectedInput, source: str) -> str:
    if isinstance(exc, UnexpectedCharacters):
        pos = getattr(exc, "pos_in_stream", None)
        char = source[pos] if pos is not None and 0 <= pos < len(source) else "?"
        return f"未预期的输入 '{char}'"
    if isinstance(exc, UnexpectedToken):
        return f"未预期的 token '{exc.token}'"
    return "无法解析源码"  # pragma: no cover - defensive fallback


def parse(source: str, *, host: Host = "python", filename: str = "<string>") -> Module:
    """Parse hywpy source for the given host language."""
    if host not in _START_RULES:
        raise HywpyError(
            "E3003",
            f"宿主语言 '{host}' 无效，可选值: cpp | python",
        )

    lines = source.splitlines()
    try:
        tree = _parser(host).parse(source)
    except UnexpectedInput as exc:
        line = exc.line or 1
        column = exc.column or 1
        line_text = _line_at(lines, line)
        span = SourceSpan(
            file=filename,
            line=line,
            column=column,
            length=1,
            source_line=line_text,
        )
        raise HywpyError(
            "E1001",
            _describe_unexpected(exc, source),
            hint="请检查该位置附近是否有非法字符，或嵌入块是否缺少成对的 ''' / \"\"\" 结束符",
            span=span,
        ) from exc

    items: list[ModuleItem] = []
    tokens = list(tree.scan_values(lambda value: isinstance(value, Token)))
    for token in tokens:
        if token.type in _HOST_TOKEN_LANGUAGE:
            items.append(_build_host_code(token, lines, filename))
        elif token.type in _BLOCK_LANGUAGE:
            items.append(_build_block(token, lines, filename))

    return Module(
        source_path=filename,
        host=host,
        source=source,
        items=tuple(items),
    )


def parse_file(path: str | Path, *, host: Host = "python") -> Module:
    """Read a source file and parse it."""
    source_path = Path(path)
    try:
        source = source_path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise HywpyError(
            "E3001",
            f"源文件不存在: {source_path}",
            hint="请检查文件路径是否正确",
        ) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise HywpyError(
            "E3001",
            f"无法读取源文件 {source_path}: {exc}",
        ) from exc

    return parse(source, host=host, filename=str(path))
