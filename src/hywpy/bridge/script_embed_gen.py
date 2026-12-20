"""Generate a C++ executable that embeds and runs a Python entry script."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from hywpy.bridge.binding_gen import render_template
from hywpy.bridge.embed_gen import _raw_string_literal

RUNTIME_IO_SOURCE = Path(__file__).resolve().parent.parent / "runtime" / "io.py"


@dataclass(frozen=True)
class ScriptEmbedResult:
    """Generated C++ wrapper source and the embedded Python script."""

    script: str
    cpp_source: str


def generate_script_executable(script: str) -> ScriptEmbedResult:
    """Generate C++ source embedding ``script`` and its hywpy runtime."""
    runtime_source = RUNTIME_IO_SOURCE.read_text(encoding="utf-8")
    cpp_source = render_template(
        "embed_script.cpp.j2",
        script_literal=_raw_string_literal(script),
        runtime_literal=_raw_string_literal(runtime_source),
    )
    return ScriptEmbedResult(script=script, cpp_source=cpp_source)


__all__ = [
    "ScriptEmbedResult",
    "generate_script_executable",
]
