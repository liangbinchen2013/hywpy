"""C++ iostream compatibility layer (``cin`` / ``cout`` / ``endl`` / ``ends`` / ``flush``).

``cout << x`` is implemented with operator overloading on the runtime object.
``cin >> x`` cannot rebind a Python name through an operator, so the frontend
translates it into ``cin.read_int()`` / ``cin.read_float()`` / ... calls driven
by the symbol table.
"""

from __future__ import annotations

import math
import sys
from collections import deque
from typing import Any


def _to_str(item: Any) -> str:
    """Format a value the way C++ ``ostream`` would by default."""
    if isinstance(item, bool):
        return "1" if item else "0"
    if isinstance(item, float):
        if math.isnan(item):
            return "nan"
        if math.isinf(item):
            return "inf" if item > 0 else "-inf"
        if item == int(item) and abs(item) < 1e16:
            return str(int(item))
        return format(item, "g")
    return str(item)


def _hywpy_fmt(item: Any) -> str:
    return _to_str(item)


def _hywpy_div(left: Any, right: Any) -> Any:
    """C++ division: integer operands truncate toward zero."""
    if isinstance(left, int) and isinstance(right, int):
        quotient = abs(left) // abs(right)
        return -quotient if (left < 0) != (right < 0) else quotient
    return left / right


def _hywpy_mod(left: Any, right: Any) -> Any:
    """C++ remainder/floor-division helper matching truncating division."""
    if isinstance(left, int) and isinstance(right, int):
        return left - _hywpy_div(left, right) * right
    return math.fmod(left, right)


def _hywpy_substr(text: str, start: int, length: int | None = None) -> str:
    if start < 0:
        start = max(len(text) + start, 0)
    if length is None:
        return text[start:]
    return text[start : start + max(int(length), 0)]


def _hywpy_empty(value: Any) -> bool:
    return len(value) == 0


class _CppVector(list):
    """List with the commonly used ``std::vector`` method names."""

    def push_back(self, value: Any) -> None:
        self.append(value)

    def pop_back(self) -> Any:
        return self.pop()

    def size(self) -> int:
        return len(self)

    def empty(self) -> bool:
        return len(self) == 0

    def front(self) -> Any:
        return self[0]

    def back(self) -> Any:
        return self[-1]


class _CppSet(set):
    """Set with deterministic (sorted) iteration like ``std::set``."""

    def __iter__(self):
        return iter(sorted(super().__iter__()))

    def insert(self, value: Any) -> None:
        self.add(value)

    def count(self, value: Any) -> int:
        return 1 if value in self else 0

    def size(self) -> int:
        return len(self)

    def empty(self) -> bool:
        return len(self) == 0


class _CppMap(dict):
    """Dict with ``std::map`` ordered iteration, count and default-zero lookup."""

    def __missing__(self, key: Any) -> Any:
        return 0

    def __iter__(self):
        return iter(sorted(super().__iter__()))

    def count(self, key: Any) -> int:
        return 1 if key in self else 0

    def size(self) -> int:
        return len(self)

    def empty(self) -> bool:
        return len(self) == 0


def _hywpy_vec(*args: Any) -> _CppVector:
    if not args:
        return _CppVector()
    if len(args) == 1:
        first = args[0]
        if isinstance(first, int) and not isinstance(first, bool):
            return _CppVector([0] * max(first, 0))
        if isinstance(first, (list, tuple, _CppVector)):
            return _CppVector(first)
        return _CppVector(first)
    if len(args) == 2 and isinstance(args[0], int) and not isinstance(args[0], bool):
        return _CppVector([args[1]] * max(args[0], 0))
    return _CppVector(args)


def _hywpy_set(items: Any = ()) -> _CppSet:
    return _CppSet(items)


def _hywpy_map(items: Any = ()) -> _CppMap:
    if isinstance(items, dict):
        return _CppMap(items)
    return _CppMap(dict(items))


def _hywpy_printf(fmt: str, *args: Any) -> int:
    output: list[str] = []
    arg_index = 0
    index = 0
    while index < len(fmt):
        char = fmt[index]
        if char != "%":
            output.append(char)
            index += 1
            continue
        if index + 1 < len(fmt) and fmt[index + 1] == "%":
            output.append("%")
            index += 2
            continue
        end = index + 1
        while end < len(fmt) and fmt[end] in "-+ #0123456789.*lh":
            end += 1
        if end >= len(fmt) or arg_index >= len(args):
            output.append(fmt[index : end + 1])
            index = end + 1
            continue
        conversion = fmt[end]
        spec_body = fmt[index + 1 : end].replace("ll", "").replace("l", "").replace("h", "")
        value = args[arg_index]
        arg_index += 1
        try:
            if conversion in "di":
                rendered = ("%" + spec_body + "d") % int(value)
            elif conversion == "u":
                rendered = ("%" + spec_body + "d") % int(value)
            elif conversion in "fFeEgG":
                rendered = ("%" + spec_body + conversion) % float(value)
            elif conversion == "c":
                rendered = chr(value) if isinstance(value, int) else str(value)[:1]
            elif conversion == "s":
                rendered = str(value)
            elif conversion in "xXo":
                rendered = ("%" + spec_body + conversion) % int(value)
            else:
                rendered = str(value)
        except (TypeError, ValueError):
            rendered = str(value)
        output.append(rendered)
        index = end + 1
    text = "".join(output)
    sys.stdout.write(text)
    sys.stdout.flush()
    return len(text)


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
