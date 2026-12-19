"""AST node definitions for hywpy mixed source files."""

from __future__ import annotations

from dataclasses import dataclass

from hywpy.config import Host
from hywpy.errors import SourceSpan


@dataclass(frozen=True)
class HostCode:
    """A fragment of top-level code written in the host language."""

    language: Host
    text: str
    span: SourceSpan


@dataclass(frozen=True)
class EmbedBlock:
    """A fenced block of the other language embedded in host code."""

    language: Host
    code: str
    token_text: str
    span: SourceSpan
    code_line: int
    code_column: int

    @property
    def ends_with_newline(self) -> bool:
        return self.token_text.endswith("\n")

    @property
    def newline_count(self) -> int:
        return self.token_text.count("\n")

    def locate(self, offset: int) -> tuple[int, int]:
        """Map a character offset inside ``code`` to 1-based (line, column)."""
        clamped = max(0, min(offset, len(self.code)))
        before = self.code[:clamped]
        line_delta = before.count("\n")
        line = self.code_line + line_delta
        if line_delta == 0:
            return line, self.code_column + clamped
        return line, clamped - before.rfind("\n")


ModuleItem = HostCode | EmbedBlock


@dataclass(frozen=True)
class Module:
    """A parsed hywpy module: host text and embed blocks in source order."""

    source_path: str
    host: Host
    source: str
    items: tuple[ModuleItem, ...]

    @property
    def blocks(self) -> tuple[EmbedBlock, ...]:
        return tuple(item for item in self.items if isinstance(item, EmbedBlock))

    def blocks_for(self, language: Host) -> tuple[EmbedBlock, ...]:
        return tuple(block for block in self.blocks if block.language == language)

    @property
    def host_code(self) -> str:
        return "".join(item.text for item in self.items if isinstance(item, HostCode))

    @property
    def has_embeds(self) -> bool:
        return any(isinstance(item, EmbedBlock) for item in self.items)

    def source_line(self, line: int) -> str | None:
        lines = self.source.splitlines()
        if 1 <= line <= len(lines):
            return lines[line - 1]
        return None
