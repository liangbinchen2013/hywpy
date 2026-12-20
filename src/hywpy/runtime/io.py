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
    if isinstance(item, _CppChar):
        return str(item)
    if isinstance(item, _CppString):
        return str(item)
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
    if isinstance(left, _CppChar):
        left = left._value
    if isinstance(right, _CppChar):
        right = right._value
    if isinstance(left, int) and isinstance(right, int):
        if right == 0:
            raise ZeroDivisionError("integer division or modulo by zero")
        quotient = abs(left) // abs(right)
        return -quotient if (left < 0) != (right < 0) else quotient
    return left / right


def _hywpy_mod(left: Any, right: Any) -> Any:
    """C++ remainder/floor-division helper matching truncating division."""
    if isinstance(left, _CppChar):
        left = left._value
    if isinstance(right, _CppChar):
        right = right._value
    if isinstance(left, int) and isinstance(right, int):
        return left - _hywpy_div(left, right) * right
    return math.fmod(left, right)


def _hywpy_substr(text: Any, start: int, length: int | None = None) -> Any:
    if isinstance(text, _CppString):
        return text.substr(start, length)
    if start < 0:
        start = max(len(text) + start, 0)
    if length is None:
        return text[start:]
    return text[start : start + max(int(length), 0)]


def _hywpy_empty(value: Any) -> bool:
    return len(value) == 0


class _CppChar:
    """Numeric character wrapper with C++ char arithmetic and casts."""

    __slots__ = ("_value",)

    def __init__(self, value: Any = 0) -> None:
        if isinstance(value, _CppChar):
            value = value._value
        elif isinstance(value, str):
            value = ord(value[0]) if value else 0
        self._value = int(value) & 0xFF

    @staticmethod
    def _as_int(other: Any) -> int | None:
        if isinstance(other, _CppChar):
            return other._value
        if isinstance(other, str):
            return ord(other[0]) if other else None
        if isinstance(other, int) and not isinstance(other, bool):
            return other
        return None

    def __str__(self) -> str:
        return chr(self._value)

    def __repr__(self) -> str:
        return repr(str(self))

    def __format__(self, spec: str) -> str:
        return format(str(self), spec)

    def __int__(self) -> int:
        return self._value

    def __index__(self) -> int:
        return self._value

    def __bool__(self) -> bool:
        return self._value != 0

    def __hash__(self) -> int:
        return hash(self._value)

    def __eq__(self, other: object) -> bool:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return self._value == value

    def __lt__(self, other: Any) -> bool:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return self._value < value

    def __le__(self, other: Any) -> bool:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return self._value <= value

    def __gt__(self, other: Any) -> bool:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return self._value > value

    def __ge__(self, other: Any) -> bool:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return self._value >= value

    def __add__(self, other: Any) -> Any:
        if isinstance(other, str):
            return str(self) + other
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return self._value + value

    def __radd__(self, other: Any) -> Any:
        if isinstance(other, str):
            return other + str(self)
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return value + self._value

    def __sub__(self, other: Any) -> Any:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return self._value - value

    def __rsub__(self, other: Any) -> Any:
        if isinstance(other, str):
            return ord(other[0]) - self._value if other else 0
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return value - self._value

    def __mul__(self, other: Any) -> Any:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return self._value * value

    def __rmul__(self, other: Any) -> Any:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return value * self._value

    def __truediv__(self, other: Any) -> Any:
        if isinstance(other, _CppChar):
            other = other._value
        elif isinstance(other, str):
            other = ord(other[0]) if other else None
        if other is None:
            return NotImplemented
        return _hywpy_div(self._value, other)

    def __rtruediv__(self, other: Any) -> Any:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return _hywpy_div(value, self._value)

    def __floordiv__(self, other: Any) -> Any:
        return self.__truediv__(other)

    def __rfloordiv__(self, other: Any) -> Any:
        return self.__rtruediv__(other)

    def __mod__(self, other: Any) -> Any:
        if isinstance(other, _CppChar):
            other = other._value
        elif isinstance(other, str):
            other = ord(other[0]) if other else None
        if other is None:
            return NotImplemented
        return _hywpy_mod(self._value, other)

    def __rmod__(self, other: Any) -> Any:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        return _hywpy_mod(value, self._value)

    def __iadd__(self, other: Any) -> Any:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        self._value = (self._value + value) & 0xFF
        return self

    def __isub__(self, other: Any) -> Any:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        self._value = (self._value - value) & 0xFF
        return self

    def __imul__(self, other: Any) -> Any:
        value = self._as_int(other)
        if value is None:
            return NotImplemented
        self._value = (self._value * value) & 0xFF
        return self


def _hywpy_char(value: Any = 0) -> _CppChar:
    return _CppChar(value)


class _CppString:
    """Mutable ``std::string`` compatibility wrapper."""

    npos = -1

    @staticmethod
    def _normalize_char(value: Any) -> str:
        if isinstance(value, _CppChar):
            return str(value)
        if isinstance(value, int):
            return chr(value & 0xFF)
        if isinstance(value, str):
            return value[:1] if value else ""
        return str(value)[:1]

    def __init__(self, value: Any = "", count: Any = None) -> None:
        if count is not None:
            text = str(value)
            self._chars = [self._normalize_char(text)] * max(int(count), 0)
            return
        if isinstance(value, _CppString):
            self._chars = list(value._chars)
        elif isinstance(value, str):
            self._chars = list(value)
        elif isinstance(value, _CppChar):
            self._chars = [str(value)]
        elif isinstance(value, (list, tuple)):
            self._chars = [self._normalize_char(item) for item in value]
        else:
            self._chars = list(str(value))

    def __str__(self) -> str:
        return "".join(self._chars)

    def __repr__(self) -> str:
        return repr(str(self))

    def __format__(self, spec: str) -> str:
        return format(str(self), spec)

    def __len__(self) -> int:
        return len(self._chars)

    def __bool__(self) -> bool:
        return bool(self._chars)

    def __iter__(self):
        return iter(str(self))

    def __contains__(self, item: object) -> bool:
        text = self._coerce(item)
        if text is None:
            return False
        return text in str(self)

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, slice):
            return _CppString(self._chars[key])
        return _CppChar(self._chars[int(key)])

    def __setitem__(self, key: Any, value: Any) -> None:
        if isinstance(key, slice):
            replacement = list(_CppString(value))
            self._chars[key] = replacement
            return
        self._chars[int(key)] = self._normalize_char(value)

    def __delitem__(self, key: Any) -> None:
        del self._chars[key]

    @staticmethod
    def _coerce(other: Any) -> str | None:
        if isinstance(other, (_CppString, _CppChar, str)):
            return str(other)
        return None

    def __add__(self, other: Any) -> Any:
        if isinstance(other, _CppString):
            return _CppString(self._chars + other._chars)
        if isinstance(other, _CppChar):
            return _CppString(self._chars + [str(other)])
        if isinstance(other, str):
            return _CppString(self._chars + list(other))
        return NotImplemented

    def __radd__(self, other: Any) -> Any:
        if isinstance(other, _CppChar):
            return _CppString([str(other), *self._chars])
        if isinstance(other, str):
            return _CppString(list(other) + self._chars)
        return NotImplemented

    def __iadd__(self, other: Any) -> _CppString:
        if isinstance(other, _CppString):
            self._chars.extend(other._chars)
        elif isinstance(other, _CppChar):
            self._chars.append(str(other))
        elif isinstance(other, str):
            self._chars.extend(other)
        else:
            return NotImplemented
        return self

    def __mul__(self, other: Any) -> _CppString:
        return _CppString(str(self) * int(other))

    def __rmul__(self, other: Any) -> _CppString:
        return _CppString(str(self) * int(other))

    def __eq__(self, other: object) -> bool:
        text = self._coerce(other)
        if text is None:
            return NotImplemented
        return str(self) == text

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        if result is NotImplemented:
            return NotImplemented
        return not result

    def __lt__(self, other: Any) -> bool:
        text = self._coerce(other)
        if text is None:
            return NotImplemented
        return str(self) < text

    def __le__(self, other: Any) -> bool:
        text = self._coerce(other)
        if text is None:
            return NotImplemented
        return str(self) <= text

    def __gt__(self, other: Any) -> bool:
        text = self._coerce(other)
        if text is None:
            return NotImplemented
        return str(self) > text

    def __ge__(self, other: Any) -> bool:
        text = self._coerce(other)
        if text is None:
            return NotImplemented
        return str(self) >= text

    def __hash__(self) -> int:
        return hash(str(self))

    def find(self, sub: Any, start: int = 0) -> int:
        return str(self).find(str(sub), int(start))

    def substr(self, start: int, length: int | None = None) -> _CppString:
        if start < 0:
            start = max(len(self) + start, 0)
        if length is None:
            return _CppString(self._chars[start:])
        return _CppString(self._chars[start : start + max(int(length), 0)])

    def empty(self) -> bool:
        return not self._chars

    def size(self) -> int:
        return len(self._chars)

    def length(self) -> int:
        return len(self._chars)

    def push_back(self, value: Any) -> None:
        self._chars.append(self._normalize_char(value))

    def pop_back(self) -> None:
        self._chars.pop()


def _hywpy_string(value: Any = "", count: Any = None) -> _CppString:
    if count is not None:
        if isinstance(value, int) and not isinstance(value, bool):
            return _CppString(count, value)
        return _CppString(value, count)
    if isinstance(value, _CppString):
        return _CppString(value)
    return _CppString(value)


def _hywpy_inc_value(value: Any, delta: int) -> Any:
    if isinstance(value, _CppChar):
        return _CppChar(value._value + delta)
    return value + delta


def _hywpy_post_inc(container: Any, key: Any, delta: int = 1) -> Any:
    old = container[key]
    container[key] = _hywpy_inc_value(old, delta)
    return old


def _hywpy_pre_inc(container: Any, key: Any, delta: int = 1) -> Any:
    new = _hywpy_inc_value(container[key], delta)
    container[key] = new
    return new


def _hywpy_post_inc_path(root: Any, keys: list[Any], delta: int = 1) -> Any:
    parent = root
    for key in keys[:-1]:
        parent = parent[key]
    last = keys[-1]
    old = parent[last]
    parent[last] = _hywpy_inc_value(old, delta)
    return old


def _hywpy_pre_inc_path(root: Any, keys: list[Any], delta: int = 1) -> Any:
    parent = root
    for key in keys[:-1]:
        parent = parent[key]
    last = keys[-1]
    new = _hywpy_inc_value(parent[last], delta)
    parent[last] = new
    return new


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
