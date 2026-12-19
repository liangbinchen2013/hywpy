"""C++ iostream compatibility layer (``cin`` / ``cout`` / ``endl`` / ``ends`` / ``flush``).

``cout << x`` is implemented with operator overloading on the runtime object.
``cin >> x`` cannot rebind a Python name through an operator, so the frontend
translates it into ``cin.read_int()`` / ``cin.read_float()`` / ... calls driven
by the symbol table.
"""

from __future__ import annotations

import sys
from collections import deque
from typing import Any


def _to_str(item: Any) -> str:
    """Format a value the way C++ ``ostream`` would by default."""
    if isinstance(item, bool):
        return "1" if item else "0"
    return str(item)


class _Manipulator:
    """Base class for iostream manipulators such as ``endl``."""

    def write_to(self, stream: Any) -> None:
        raise NotImplementedError


class _Endl(_Manipulator):
    def write_to(self, stream: Any) -> None:
        stream.write("\n")
        stream.flush()


class _Flush(_Manipulator):
    def write_to(self, stream: Any) -> None:
        stream.flush()


class _Ends(_Manipulator):
    def write_to(self, stream: Any) -> None:
        stream.write("\0")


endl = _Endl()
flush = _Flush()
ends = _Ends()


class _Cout:
    """Minimal stand-in for ``std::cout`` supporting chained ``<<`` writes."""

    def __lshift__(self, item: Any) -> _Cout:
        stream = sys.stdout
        if isinstance(item, _Manipulator):
            item.write_to(stream)
        else:
            stream.write(_to_str(item))
        return self

    def flush(self) -> None:
        sys.stdout.flush()


class _Cin:
    """Whitespace-delimited token reader mimicking ``std::cin >>``."""

    def __init__(self) -> None:
        self._buffer: deque[str] = deque()

    def _refill(self) -> bool:
        while not self._buffer:
            line = sys.stdin.readline()
            if line == "":
                return False
            self._buffer.extend(line.split())
        return True

    def read_token(self) -> str:
        if not self._buffer and not self._refill():
            raise EOFError("cin: 输入提前结束，缺少可读取的 token")
        return self._buffer.popleft()

    def read_tokens(self, count: int) -> list[str]:
        return [self.read_token() for _ in range(count)]

    def read_int(self) -> int:
        token = self.read_token()
        try:
            return int(token, 10)
        except ValueError as exc:
            raise ValueError(f"无法将 '{token}' 解析为 int") from exc

    def read_float(self) -> float:
        token = self.read_token()
        try:
            return float(token)
        except ValueError as exc:
            raise ValueError(f"无法将 '{token}' 解析为 float") from exc

    def read_bool(self) -> bool:
        token = self.read_token()
        if token in ("1", "true", "True"):
            return True
        if token in ("0", "false", "False"):
            return False
        raise ValueError(f"无法将 '{token}' 解析为 bool")


cout = _Cout()
cin = _Cin()
