"""Split a parsed hywpy module into per-language fragments and embed blocks."""

from __future__ import annotations

from dataclasses import dataclass

from hywpy.config import Host
from hywpy.errors import SourceSpan
from hywpy.frontend.ast_nodes import EmbedBlock, HostCode, Module


@dataclass(frozen=True)
class HostFragment:
    text: str
    span: SourceSpan


@dataclass(frozen=True)
class SplitResult:
    host: Host
    host_fragments: tuple[HostFragment, ...]
    embed_blocks: tuple[EmbedBlock, ...]

    @property
    def host_code(self) -> str:
        return "".join(fragment.text for fragment in self.host_fragments)

    def blocks_for(self, language: Host) -> tuple[EmbedBlock, ...]:
        return tuple(block for block in self.embed_blocks if block.language == language)


def split(module: Module) -> SplitResult:
    """Split a module into host fragments and embedded blocks, preserving order."""
    fragments: list[HostFragment] = []
    blocks: list[EmbedBlock] = []
    for item in module.items:
        if isinstance(item, HostCode):
            fragments.append(HostFragment(text=item.text, span=item.span))
        else:
            blocks.append(item)
    return SplitResult(
        host=module.host,
        host_fragments=tuple(fragments),
        embed_blocks=tuple(blocks),
    )
