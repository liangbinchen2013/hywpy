"""Error types, error-code formatting, and diagnostics for hywpy.

Error code ranges:

- ``E1xxx``: lexical / syntax errors
- ``E2xxx``: semantic errors
- ``E3xxx``: file / configuration errors
- ``E4xxx``: bridge errors
- ``E5xxx``: compilation / linking errors
- ``W2xxx``: warnings
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceSpan:
    """A location in hywpy source code (1-based line and column)."""

    file: str
    line: int
    column: int
    length: int = 1
    source_line: str | None = None


def _severity(code: str) -> str:
    return "warning" if code.startswith("W") else "error"


def format_diagnostic(
    code: str,
    message: str,
    *,
    span: SourceSpan | None = None,
    hint: str | None = None,
) -> str:
    """Render a rustc-style diagnostic with an optional source snippet and hint."""
    lines = [f"{_severity(code)}[{code}]: {message}"]
    hint_prefix = "  "

    if span is not None:
        lines.append(f"  --> {span.file}:{span.line}:{span.column}")
        if span.source_line is not None:
            line_no = str(span.line)
            gutter = " " * len(line_no)
            hint_prefix = f"{gutter} "
            lines.append(f"{gutter} |")
            lines.append(f"{line_no} | {span.source_line}")
            caret_start = max(span.column, 1) - 1
            caret_len = max(span.length, 1)
            lines.append(f"{gutter} | {' ' * caret_start}{'^' * caret_len}")
            lines.append(f"{gutter} |")

    if hint:
        lines.append(f"{hint_prefix}= 提示: {hint}")

    return "\n".join(lines)


class HywpyError(Exception):
    """A fatal hywpy diagnostic carrying an error code and optional source span."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str | None = None,
        span: SourceSpan | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.hint = hint
        self.span = span
        super().__init__(f"{code}: {message}")

    @property
    def severity(self) -> str:
        return _severity(self.code)

    def format(self) -> str:
        return format_diagnostic(
            self.code,
            self.message,
            span=self.span,
            hint=self.hint,
        )
