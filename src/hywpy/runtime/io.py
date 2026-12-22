"""C++ iostream compatibility layer (``cin`` / ``cout`` / ``endl`` / ``ends`` / ``flush``).

``cout << x`` is implemented with operator overloading on the runtime object.
``cin >> x`` cannot rebind a Python name through an operator, so the frontend
translates it into ``cin.read_int()`` / ``cin.read_float()`` / ... calls driven
by the symbol table.
"""

from __future__ import annotations

import bisect
import functools
import heapq
import io as _io
import math
import os
import random
import struct
import sys
import time
from collections import deque
from typing import Any

_OSTREAM_FIXED = False
_OSTREAM_PRECISION: int | None = None
_OSTREAM_WIDTH: int | None = None
_OSTREAM_HEX = False
_OSTREAM_OCT = False
_OSTREAM_FILL = " "
_OSTREAM_BOOLALPHA = False


def _hywpy_fixed() -> None:
    global _OSTREAM_FIXED
    _OSTREAM_FIXED = True


def _hywpy_scientific() -> None:
    global _OSTREAM_FIXED
    _OSTREAM_FIXED = True


def _hywpy_defaultfloat() -> None:
    global _OSTREAM_FIXED, _OSTREAM_PRECISION
    _OSTREAM_FIXED = False
    _OSTREAM_PRECISION = None


def _hywpy_setprecision(value: Any) -> None:
    global _OSTREAM_PRECISION
    _OSTREAM_PRECISION = int(value)


def _hywpy_setw(value: Any) -> None:
    global _OSTREAM_WIDTH
    _OSTREAM_WIDTH = int(value)


def _hywpy_setfill(value: Any) -> str:
    global _OSTREAM_FILL
    text = str(value)
    _OSTREAM_FILL = text[0] if text else " "
    return _OSTREAM_FILL


def _hywpy_boolalpha() -> None:
    global _OSTREAM_BOOLALPHA
    _OSTREAM_BOOLALPHA = True


def _hywpy_noboolalpha() -> None:
    global _OSTREAM_BOOLALPHA
    _OSTREAM_BOOLALPHA = False


def _hywpy_reset_ios_flags() -> None:
    global \
        _OSTREAM_FIXED, \
        _OSTREAM_PRECISION, \
        _OSTREAM_WIDTH, \
        _OSTREAM_HEX, \
        _OSTREAM_OCT, \
        _OSTREAM_FILL, \
        _OSTREAM_BOOLALPHA
    _OSTREAM_FIXED = False
    _OSTREAM_PRECISION = None
    _OSTREAM_WIDTH = None
    _OSTREAM_HEX = False
    _OSTREAM_OCT = False

    _OSTREAM_FILL = " "
    _OSTREAM_BOOLALPHA = False


def _hywpy_hex() -> None:
    global _OSTREAM_HEX, _OSTREAM_OCT
    _OSTREAM_HEX = True
    _OSTREAM_OCT = False


def _hywpy_oct() -> None:
    global _OSTREAM_HEX, _OSTREAM_OCT
    _OSTREAM_HEX = False
    _OSTREAM_OCT = True


def _hywpy_dec() -> None:
    global _OSTREAM_HEX, _OSTREAM_OCT
    _OSTREAM_HEX = False
    _OSTREAM_OCT = False


def _to_str(item: Any) -> str:
    """Format a value the way C++ ``ostream`` would by default."""
    global _OSTREAM_WIDTH
    text: str
    if isinstance(item, bool):
        text = ("true" if item else "false") if _OSTREAM_BOOLALPHA else ("1" if item else "0")
    elif isinstance(item, _CppChar):
        text = str(item)
    elif isinstance(item, _CppString):
        text = str(item)
    elif isinstance(item, int):
        if _OSTREAM_HEX:
            text = format(item & 0xFFFFFFFFFFFFFFFF, "x")
        elif _OSTREAM_OCT:
            text = format(item & 0xFFFFFFFFFFFFFFFF, "o")
        else:
            text = str(item)
    elif isinstance(item, float):
        precision = _OSTREAM_PRECISION
        if _OSTREAM_FIXED:
            text = format(item, f".{6 if precision is None else precision}f")
        elif precision is not None:
            text = format(item, f".{precision}g")
        elif math.isnan(item):
            text = "nan"
        elif math.isinf(item):
            text = "inf" if item > 0 else "-inf"
        elif item == int(item) and abs(item) < 1e16:
            text = str(int(item))
        else:
            text = format(item, "g")
    else:
        text = str(item)
    if _OSTREAM_WIDTH is not None:
        if len(text) < _OSTREAM_WIDTH:
            text = _OSTREAM_FILL[0] * max(0, _OSTREAM_WIDTH - len(text)) + text
        _OSTREAM_WIDTH = None
    return text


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

    def append(self, value: Any) -> _CppString:
        if isinstance(value, _CppString):
            self._chars.extend(value._chars)
        else:
            self._chars.extend(str(value))
        return self

    def insert(self, position: int, value: Any) -> _CppString:
        index = int(position)
        if isinstance(value, _CppString):
            replacement = list(value._chars)
        else:
            replacement = list(str(value))
        self._chars[index:index] = replacement
        return self

    def erase(self, position: int = 0, count: int | None = None) -> _CppString:
        if count is None:
            del self._chars[int(position) :]
        else:
            del self._chars[int(position) : int(position) + max(int(count), 0)]
        return self

    def replace(self, position: int, count: int, value: Any) -> _CppString:
        start = int(position)
        end = start + max(int(count), 0)
        text = str(value)
        self._chars[start:end] = list(text)
        return self

    def compare(self, other: Any) -> int:
        left = str(self)
        right = str(other)
        return -1 if left < right else (1 if left > right else 0)

    def clear(self) -> None:
        self._chars.clear()

    def at(self, position: int) -> Any:
        return self[int(position)]

    def c_str(self) -> str:
        return str(self)

    def rfind(self, sub: Any, start: int = 0) -> int:
        return str(self).rfind(str(sub), 0, int(start) if start else len(self))

    def resize(self, size: int, value: Any = "\0") -> None:
        target = max(int(size), 0)
        if target < len(self._chars):
            del self._chars[target:]
        else:
            self._chars.extend([self._normalize_char(value)] * (target - len(self._chars)))

    def starts_with(self, value: Any) -> bool:
        return str(self).startswith(str(value))

    def ends_with(self, value: Any) -> bool:
        return str(self).endswith(str(value))

    def remove_prefix(self, count: int) -> None:
        del self._chars[: max(0, int(count))]

    def remove_suffix(self, count: int) -> None:
        amount = max(0, int(count))
        if amount:
            del self._chars[max(0, len(self._chars) - amount) :]


def _hywpy_string_view(value: Any = "") -> _CppString:
    return _hywpy_string(value)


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

    def _emplace_value(self, args: tuple[Any, ...]) -> Any:
        if not args:
            return None
        if len(args) == 1:
            return args[0]
        if len(args) == 2:
            return _CppPair(args[0], args[1])
        return tuple(args)

    def emplace_back(self, *args: Any) -> Any:
        value = self._emplace_value(args)
        self.append(value)
        return value

    def emplace(self, index: Any, *args: Any) -> Any:
        value = self._emplace_value(args)
        list.insert(self, int(index), value)
        return value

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

    def clear(self) -> None:
        list.clear(self)

    def fill(self, value: Any = 0) -> None:
        for index in range(len(self)):
            self[index] = value

    def at(self, index: int) -> Any:
        return self[int(index)]

    def resize(self, size: int, value: Any = 0) -> None:
        target = max(int(size), 0)
        if target < len(self):
            del self[target:]
        else:
            self.extend([value] * (target - len(self)))

    def assign(self, count: int, value: Any = 0) -> None:
        self[:] = [value] * max(int(count), 0)

    def erase(self, index: int) -> None:
        del self[int(index)]

    def insert(self, index: int, value: Any) -> None:
        list.insert(self, int(index), value)


class _CppSet(set):
    """Set with deterministic (sorted) iteration like ``std::set``."""

    def __iter__(self):
        return iter(sorted(super().__iter__()))

    def insert(self, value: Any) -> None:
        self.add(value)

    def erase(self, value: Any) -> None:
        self.discard(value)

    def count(self, value: Any) -> int:
        return 1 if value in self else 0

    def size(self) -> int:
        return len(self)

    def empty(self) -> bool:
        return len(self) == 0


class _CppMapEntry:
    """Mutable ``pair<const K, V>`` view returned by map iterators."""

    __slots__ = ("_owner", "_key")

    def __init__(self, owner: _CppMap, key: Any) -> None:
        self._owner = owner
        self._key = key

    @property
    def first(self) -> Any:
        return self._key

    @property
    def second(self) -> Any:
        return self._owner[self._key]

    @second.setter
    def second(self, value: Any) -> None:
        self._owner[self._key] = value

    def __iter__(self):
        yield self.first
        yield self.second

    def __getitem__(self, index: int) -> Any:
        if index == 0:
            return self.first
        if index == 1:
            return self.second
        raise IndexError(index)

    def __len__(self) -> int:
        return 2

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, _CppMapEntry):
            return self.first == other.first and self.second == other.second
        if isinstance(other, _CppPair):
            return self.first == other.first and self.second == other.second
        return False

    def __repr__(self) -> str:
        return f"({self.first!r}, {self.second!r})"


class _CppMapIterator:
    """Bidirectional-style iterator over a ``_CppMap`` snapshot."""

    def __init__(
        self,
        owner: _CppMap,
        index: int = 0,
        keys: list[Any] | None = None,
    ) -> None:
        self._owner = owner
        self._index = index
        self._keys = list(owner._iter_keys()) if keys is None else keys

    def __iter__(self) -> _CppMapIterator:
        return self

    def __next__(self) -> _CppMapEntry:
        if self._index >= len(self._keys):
            raise StopIteration
        entry = self.deref()
        self._index += 1
        return entry

    def deref(self) -> _CppMapEntry:
        if self._index < 0 or self._index >= len(self._keys):
            raise IndexError("map iterator out of range")
        return _CppMapEntry(self._owner, self._keys[self._index])

    @property
    def first(self) -> Any:
        return self.deref().first

    @property
    def second(self) -> Any:
        return self.deref().second

    @second.setter
    def second(self, value: Any) -> None:
        self.deref().second = value

    def __add__(self, step: Any) -> _CppMapIterator:
        return _CppMapIterator(self._owner, self._index + int(step), self._keys)

    def __sub__(self, step: Any) -> _CppMapIterator:
        return _CppMapIterator(self._owner, self._index - int(step), self._keys)

    def _at_end(self) -> bool:
        return self._index < 0 or self._index >= len(self._keys)

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, _CppMapIterator) or self._owner is not other._owner:
            return False
        if self._at_end() or other._at_end():
            return self._at_end() and other._at_end()
        if self._keys == other._keys:
            return self._index == other._index
        return self._keys[self._index] == other._keys[other._index]

    def __ne__(self, other: Any) -> bool:
        return not self.__eq__(other)


class _CppMap(dict):
    """Dict with ``std::map`` ordered iteration, count and default-zero lookup."""

    def __missing__(self, key: Any) -> Any:
        return 0

    def _iter_keys(self) -> list[Any]:
        return sorted(dict.keys(self))

    def __iter__(self):
        return iter(self._iter_keys())

    def begin(self) -> _CppMapIterator:
        return _CppMapIterator(self, 0)

    def end(self) -> _CppMapIterator:
        keys = self._iter_keys()
        return _CppMapIterator(self, len(keys), keys)

    def find(self, key: Any) -> _CppMapIterator:
        keys = self._iter_keys()
        if key in self:
            return _CppMapIterator(self, keys.index(key), keys)
        return _CppMapIterator(self, len(keys), keys)

    def count(self, key: Any) -> int:
        return 1 if key in self else 0

    def size(self) -> int:
        return len(self)

    def empty(self) -> bool:
        return len(self) == 0

    def erase(self, key: Any) -> None:
        if isinstance(key, _CppMapIterator):
            if not key._at_end():
                self.pop(key.deref().first, None)
            return
        self.pop(key, None)

    def at(self, key: Any) -> Any:
        return self[key]

    def get(self, key: Any, default: Any = None) -> Any:
        return dict.get(self, key, default)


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


def _hywpy_array(dimensions: Any = (), initial: Any = None) -> _CppVector:
    dims = [max(int(item), 0) for item in list(dimensions or ())]
    values = list(initial) if initial is not None else None
    if not dims:
        dims = [len(values) if values is not None else 0]
    if not dims:
        return _CppVector()

    def build(level: int) -> Any:
        if level == len(dims) - 1:
            return _CppVector([0] * dims[level])
        return _CppVector([build(level + 1) for _ in range(dims[level])])

    array = build(0)
    if values:
        flat: list[Any] = []

        def flatten(node: Any) -> None:
            if isinstance(node, list):
                for child in node:
                    if isinstance(child, list):
                        flatten(child)
                    else:
                        flat.append(child)
            else:
                flat.append(node)

        flatten(values)
        iterator = iter(flat)

        def fill(node: Any, level: int) -> None:
            if level == len(dims) - 1:
                for index in range(len(node)):
                    try:
                        node[index] = next(iterator)
                    except StopIteration:
                        return
            else:
                for child in node:
                    fill(child, level + 1)

        fill(array, 0)
    return array


def _hywpy_array_new(dimensions: Any = ()) -> _CppVector:
    return _hywpy_array(dimensions)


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
        self._eof = False
        self._fail = False

    def reset(self) -> None:
        self._buffer.clear()
        self._eof = False
        self._fail = False

    def _refill(self) -> bool:
        while not self._buffer:
            try:
                line = sys.stdin.readline()
            except (OSError, ValueError):
                self._eof = True
                self._fail = True
                return False
            if line == "":
                self._eof = True
                return False
            self._buffer.extend(line.split())
        return True

    def read_token(self) -> str:
        if not self._buffer and not self._refill():
            self._fail = True
            raise EOFError("cin: 输入提前结束，缺少可读取的 token")
        return self._buffer.popleft()

    def read_tokens(self, count: int) -> list[str]:
        return [self.read_token() for _ in range(count)]

    def read_int(self) -> int:
        token = self.read_token()
        try:
            return int(token, 10)
        except ValueError as exc:
            self._fail = True
            raise ValueError(f"无法将 '{token}' 解析为 int") from exc

    def read_float(self) -> float:
        token = self.read_token()
        try:
            return float(token)
        except ValueError as exc:
            self._fail = True
            raise ValueError(f"无法将 '{token}' 解析为 float") from exc

    def read_bool(self) -> bool:
        token = self.read_token()
        if token in ("1", "true", "True"):
            return True
        if token in ("0", "false", "False"):
            return False
        self._fail = True
        raise ValueError(f"无法将 '{token}' 解析为 bool")

    def read_char(self) -> Any:
        token = self.read_token()
        return _CppChar(token[0] if token else 0)

    def read_int_or_none(self) -> int | None:
        try:
            return self.read_int()
        except (EOFError, ValueError):
            return None

    def read_float_or_none(self) -> float | None:
        try:
            return self.read_float()
        except (EOFError, ValueError):
            return None

    def read_bool_or_none(self) -> bool | None:
        try:
            return self.read_bool()
        except (EOFError, ValueError):
            return None

    def read_token_or_none(self) -> str | None:
        try:
            return self.read_token()
        except EOFError:
            return None

    def getline(self, delim: str = "\n") -> str:
        if self._buffer:
            rest = " ".join(self._buffer)
            self._buffer.clear()
            if delim != "\n":
                index = rest.find(delim)
                if index >= 0:
                    remainder = rest[index + len(delim) :]
                    if remainder:
                        self._buffer.extend([remainder])
                    return rest[:index]
            return rest
        try:
            line = sys.stdin.readline()
        except (OSError, ValueError):
            self._eof = True
            self._fail = True
            return ""
        if line == "":
            self._eof = True
            return ""
        if line.endswith("\n"):
            line = line[:-1]
        if line.endswith("\r"):
            line = line[:-1]
        return line

    def ignore(self, count: int = 1, delim: str = "\n") -> Any:
        if count == 1 and delim != "\n":
            self.getline(delim)
            return self
        if count < 0:
            while self.getline(delim):
                pass
            return self
        for _ in range(max(int(count), 0)):
            self._buffer.clear()
            try:
                char = sys.stdin.read(1)
            except (OSError, ValueError):
                break
            if char == "" or char == delim:
                break
        return self

    def get(self) -> Any:
        if self._buffer:
            token = self._buffer.popleft()
            if token:
                if len(token) > 1:
                    self._buffer.appendleft(token[1:])
                return _CppChar(token[0])
            return _CppChar(0)
        try:
            char = sys.stdin.read(1)
        except (OSError, ValueError):
            self._eof = True
            self._fail = True
            return _CppChar(0)
        if char == "":
            self._eof = True
            return _CppChar(0)
        return _CppChar(char)

    def peek(self) -> Any:
        if not self._buffer and not self._refill():
            return _CppChar(0)
        token = self._buffer.popleft()
        if token:
            self._buffer.appendleft(token)
            return _CppChar(token[0])
        return _CppChar(0)

    def eof(self) -> bool:
        return self._eof and not self._buffer

    def fail(self) -> bool:
        return self._fail

    def good(self) -> bool:
        return not self._fail and not self.eof()

    def clear(self) -> None:
        self._fail = False

    def tie(self, *_args: Any) -> None:
        return None

    def sync_with_stdio(self, *_args: Any) -> None:
        return None


cout = _Cout()
cin = _Cin()


# ---------------------------------------------------------------------------
# Extended C++ standard library compatibility
# ---------------------------------------------------------------------------


class _CppPair:
    """``std::pair`` compatible object with ordered comparison."""

    __slots__ = ("first", "second")

    def __init__(self, first: Any = None, second: Any = None) -> None:
        self.first = first
        self.second = second

    def __iter__(self):
        yield self.first
        yield self.second

    def __getitem__(self, index: int) -> Any:
        if index == 0:
            return self.first
        if index == 1:
            return self.second
        raise IndexError("pair index out of range")

    def __len__(self) -> int:
        return 2

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _CppPair):
            return (self.first, self.second) == (other.first, other.second)
        if isinstance(other, (tuple, list)) and len(other) == 2:
            return (self.first, self.second) == tuple(other)
        return NotImplemented

    def __lt__(self, other: Any) -> bool:
        if isinstance(other, _CppPair):
            return (self.first, self.second) < (other.first, other.second)
        return NotImplemented

    def __le__(self, other: Any) -> bool:
        if isinstance(other, _CppPair):
            return (self.first, self.second) <= (other.first, other.second)
        return NotImplemented

    def __gt__(self, other: Any) -> bool:
        if isinstance(other, _CppPair):
            return (self.first, self.second) > (other.first, other.second)
        return NotImplemented

    def __ge__(self, other: Any) -> bool:
        if isinstance(other, _CppPair):
            return (self.first, self.second) >= (other.first, other.second)
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self.first, self.second))

    def __repr__(self) -> str:
        return f"({self.first}, {self.second})"

    def __str__(self) -> str:
        return f"{self.first} {self.second}"


def _hywpy_pair(first: Any = None, second: Any = None) -> _CppPair:
    return _CppPair(first, second)


def _hywpy_make_pair(first: Any, second: Any) -> _CppPair:
    return _CppPair(first, second)


def _hywpy_tuple(*items: Any) -> tuple[Any, ...]:
    return tuple(items)


def _hywpy_deref(value: Any) -> Any:
    deref = getattr(value, "deref", None)
    if callable(deref):
        return deref()
    return value[0]


class _CppQueue:
    """``std::queue`` wrapper."""

    def __init__(self, items: Any = ()) -> None:
        self._data: deque[Any] = deque(items or ())

    def push(self, value: Any) -> None:
        self._data.append(value)

    def pop(self) -> Any:
        return self._data.popleft()

    def front(self) -> Any:
        return self._data[0]

    def back(self) -> Any:
        return self._data[-1]

    def size(self) -> int:
        return len(self._data)

    def empty(self) -> bool:
        return not self._data

    def __len__(self) -> int:
        return len(self._data)

    def __iter__(self):
        return iter(self._data)

    def __bool__(self) -> bool:
        return bool(self._data)


class _CppStack:
    """``std::stack`` wrapper."""

    def __init__(self, items: Any = ()) -> None:
        self._data: list[Any] = list(items or ())

    def push(self, value: Any) -> None:
        self._data.append(value)

    def pop(self) -> Any:
        return self._data.pop()

    def top(self) -> Any:
        return self._data[-1]

    def size(self) -> int:
        return len(self._data)

    def empty(self) -> bool:
        return not self._data

    def __len__(self) -> int:
        return len(self._data)

    def __bool__(self) -> bool:
        return bool(self._data)

    def __iter__(self):
        return reversed(self._data)


class _ReverseKey:
    """Wrap a value so heap ordering acts as a C++ max-heap."""

    __slots__ = ("value",)

    def __init__(self, value: Any) -> None:
        self.value = value

    def __lt__(self, other: _ReverseKey) -> bool:
        return other.value < self.value

    def __le__(self, other: _ReverseKey) -> bool:
        return other.value <= self.value

    def __gt__(self, other: _ReverseKey) -> bool:
        return other.value > self.value

    def __ge__(self, other: _ReverseKey) -> bool:
        return other.value >= self.value

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _ReverseKey):
            return self.value == other.value
        return NotImplemented


class _ComparatorKey:
    """Heap wrapper using a C++ boolean comparator (``comp(a, b)`` = a before b)."""

    __slots__ = ("value", "comparator")

    def __init__(self, value: Any, comparator: Any) -> None:
        self.value = value
        self.comparator = comparator

    def __lt__(self, other: _ComparatorKey) -> bool:
        return bool(self.comparator(other.value, self.value))


class _CppPriorityQueue:
    """``std::priority_queue`` wrapper; max-heap by default, min-heap when requested."""

    def __init__(
        self,
        items: Any = None,
        min_heap: bool = False,
        comparator: Any = None,
    ) -> None:
        self._min_heap = bool(min_heap)
        self._comparator = comparator
        self._heap: list[Any] = []
        if items is not None:
            for item in list(items):
                self.push(item)

    def _wrap(self, value: Any) -> Any:
        if self._comparator is not None:
            return _ComparatorKey(value, self._comparator)
        return value if self._min_heap else _ReverseKey(value)

    def _unwrap(self, value: Any) -> Any:
        if self._comparator is not None:
            return value.value
        return value if self._min_heap else value.value

    def push(self, value: Any) -> None:
        heapq.heappush(self._heap, self._wrap(value))

    def pop(self) -> None:
        if self._heap:
            heapq.heappop(self._heap)

    def top(self) -> Any:
        if not self._heap:
            raise IndexError("priority_queue is empty")
        return self._unwrap(self._heap[0])

    def size(self) -> int:
        return len(self._heap)

    def empty(self) -> bool:
        return not self._heap

    def __len__(self) -> int:
        return len(self._heap)

    def __bool__(self) -> bool:
        return bool(self._heap)


class _CppDeque(_CppVector):
    """``std::deque`` wrapper."""

    def push_front(self, value: Any) -> None:
        self.insert(0, value)

    def pop_front(self) -> Any:
        return self.pop(0)

    def appendleft(self, value: Any) -> None:
        self.insert(0, value)

    def popleft(self) -> Any:
        return self.pop(0)


class _CppList(_CppDeque):
    """``std::list`` wrapper (Python list semantics plus C++ names)."""


class _CppMultiSet:
    """Sorted multiset with ``std::multiset``-style operations."""

    def __init__(self, items: Any = ()) -> None:
        self._data: list[Any] = sorted(items or ())

    def insert(self, value: Any) -> None:
        bisect.insort(self._data, value)

    def erase(self, value: Any) -> None:
        for index, item in enumerate(self._data):
            if item == value:
                del self._data[index]
                break

    def count(self, value: Any) -> int:
        return self._data.count(value)

    def find(self, value: Any) -> int:
        try:
            return self._data.index(value)
        except ValueError:
            return -1

    def size(self) -> int:
        return len(self._data)

    def empty(self) -> bool:
        return not self._data

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)

    def __iter__(self):
        return iter(self._data)

    def __contains__(self, value: object) -> bool:
        return value in self._data


class _CppUnorderedMap(_CppMap):
    """Insertion-ordered map (``std::unordered_map`` compatible methods)."""

    def _iter_keys(self) -> list[Any]:
        return list(dict.keys(self))

    def __iter__(self):
        return iter(self._iter_keys())


class _CppUnorderedMultiSet:
    """Insertion-ordered multiset (``std::unordered_multiset`` compatible methods)."""

    def __init__(self, items: Any = ()) -> None:
        self._data: list[Any] = list(items or ())

    def insert(self, value: Any) -> None:
        self._data.append(value)

    def erase(self, value: Any) -> None:
        self._data = [item for item in self._data if item != value]

    def count(self, value: Any) -> int:
        return self._data.count(value)

    def find(self, value: Any) -> int:
        try:
            return self._data.index(value)
        except ValueError:
            return -1

    def size(self) -> int:
        return len(self._data)

    def empty(self) -> bool:
        return not self._data

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)

    def __iter__(self):
        return iter(self._data)

    def __contains__(self, value: object) -> bool:
        return value in self._data


class _CppMultiMapIterator:
    """Iterator over ``_CppMultiMap`` pairs."""

    def __init__(
        self,
        owner: _CppMultiMap,
        index: int = 0,
        entries: list[_CppPair] | None = None,
    ) -> None:
        self._owner = owner
        self._index = index
        self._entries = list(owner._data) if entries is None else entries

    def __iter__(self) -> _CppMultiMapIterator:
        return self

    def __next__(self) -> _CppPair:
        if self._index >= len(self._entries):
            raise StopIteration
        entry = self.deref()
        self._index += 1
        return entry

    def deref(self) -> _CppPair:
        if self._index < 0 or self._index >= len(self._entries):
            raise IndexError("multimap iterator out of range")
        return self._entries[self._index]

    @property
    def first(self) -> Any:
        return self.deref().first

    @property
    def second(self) -> Any:
        return self.deref().second

    @second.setter
    def second(self, value: Any) -> None:
        self.deref().second = value

    def __add__(self, step: Any) -> _CppMultiMapIterator:
        return _CppMultiMapIterator(self._owner, self._index + int(step), self._entries)

    def __sub__(self, step: Any) -> _CppMultiMapIterator:
        return _CppMultiMapIterator(self._owner, self._index - int(step), self._entries)

    def _at_end(self) -> bool:
        return self._index < 0 or self._index >= len(self._entries)

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, _CppMultiMapIterator) or self._owner is not other._owner:
            return False
        if self._at_end() or other._at_end():
            return self._at_end() and other._at_end()
        return self._entries[self._index] == other._entries[other._index]

    def __ne__(self, other: Any) -> bool:
        return not self.__eq__(other)


class _CppMultiMap:
    """Sorted multimap storing duplicate keys in insertion order."""

    def __init__(self, items: Any = ()) -> None:
        self._data: list[_CppPair] = []
        if items is not None:
            source = items.items() if isinstance(items, dict) else items
            for item in source:
                self.insert(item)

    def _as_pair(self, entry: Any, value: Any = None) -> _CppPair:
        if value is not None:
            return _CppPair(entry, value)
        if isinstance(entry, _CppPair):
            return entry
        if isinstance(entry, _CppMapEntry):
            return _CppPair(entry.first, entry.second)
        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
            return _CppPair(entry[0], entry[1])
        raise TypeError("multimap entry must be a pair")

    def insert(self, entry: Any, value: Any = None) -> _CppMultiMapIterator:
        pair = self._as_pair(entry, value)
        index = 0
        while index < len(self._data) and self._data[index].first <= pair.first:
            index += 1
        self._data.insert(index, pair)
        return _CppMultiMapIterator(self, index)

    def _lower_index(self, key: Any) -> int:
        index = 0
        while index < len(self._data) and self._data[index].first < key:
            index += 1
        return index

    def _upper_index(self, key: Any) -> int:
        index = 0
        while index < len(self._data) and self._data[index].first <= key:
            index += 1
        return index

    def begin(self) -> _CppMultiMapIterator:
        return _CppMultiMapIterator(self, 0)

    def end(self) -> _CppMultiMapIterator:
        entries = list(self._data)
        return _CppMultiMapIterator(self, len(entries), entries)

    def find(self, key: Any) -> _CppMultiMapIterator:
        index = self._lower_index(key)
        if index < len(self._data) and self._data[index].first == key:
            return _CppMultiMapIterator(self, index)
        return self.end()

    def lower_bound(self, key: Any) -> _CppMultiMapIterator:
        return _CppMultiMapIterator(self, self._lower_index(key))

    def upper_bound(self, key: Any) -> _CppMultiMapIterator:
        return _CppMultiMapIterator(self, self._upper_index(key))

    def equal_range(self, key: Any) -> _CppPair:
        return _CppPair(self.lower_bound(key), self.upper_bound(key))

    def count(self, key: Any) -> int:
        return self._upper_index(key) - self._lower_index(key)

    def erase(self, key: Any) -> Any:
        if isinstance(key, _CppMultiMapIterator):
            if not key._at_end():
                target = key.deref()
                for index, item in enumerate(self._data):
                    if item is target:
                        del self._data[index]
                        return _CppMultiMapIterator(self, index)
            return key
        before = len(self._data)
        self._data = [item for item in self._data if item.first != key]
        return before - len(self._data)

    def size(self) -> int:
        return len(self._data)

    def empty(self) -> bool:
        return not self._data

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)

    def __iter__(self):
        return iter(list(self._data))


class _CppUnorderedSet(_CppSet):
    """Insertion-ordered set (``std::unordered_set`` compatible methods)."""

    def __iter__(self):
        return iter(super(_CppSet, self).__iter__())

    def erase(self, value: Any) -> None:
        self.discard(value)


class _CppBitset:
    """Small ``std::bitset`` compatibility wrapper."""

    def __init__(self, size_or_value: Any = 0, value: Any = None) -> None:
        if value is not None:
            self._size = int(size_or_value)
            self._value = int(value)
        elif isinstance(size_or_value, str):
            text = size_or_value.strip()
            self._size = len(text)
            self._value = int(text, 2) if text else 0
        elif isinstance(size_or_value, int):
            self._value = int(size_or_value)
            self._size = max(self._value.bit_length(), 1)
        else:
            self._value = int(size_or_value)
            self._size = max(self._value.bit_length(), 1)

    def _mask(self) -> int:
        return (1 << self._size) - 1

    def set(self, position: int | None = None, value: Any = True) -> Any:
        if position is None:
            self._value = self._mask()
            return self
        index = int(position)
        if value:
            self._value |= 1 << index
        else:
            self._value &= ~(1 << index)
        self._value &= self._mask()
        return self

    def reset(self, position: int | None = None) -> Any:
        if position is None:
            self._value = 0
        else:
            self._value &= ~(1 << int(position))
            self._value &= self._mask()
        return self

    def flip(self, position: int | None = None) -> Any:
        if position is None:
            self._value = (~self._value) & self._mask()
        else:
            self._value ^= 1 << int(position)
            self._value &= self._mask()
        return self

    def test(self, position: int) -> bool:
        return bool((self._value >> int(position)) & 1)

    def count(self) -> int:
        return bin(self._value & self._mask()).count("1")

    def size(self) -> int:
        return self._size

    def none(self) -> bool:
        return self._value == 0

    def any(self) -> bool:
        return self._value != 0

    def all(self) -> bool:
        return (self._value & self._mask()) == self._mask()

    def to_string(self) -> str:
        return format(self._value & self._mask(), f"0{self._size}b")

    def to_ulong(self) -> int:
        return self._value & self._mask()

    def __getitem__(self, position: int) -> bool:
        return bool((self._value >> int(position)) & 1)

    def __setitem__(self, position: int, value: Any) -> None:
        self.set(position, value)

    def __len__(self) -> int:
        return self._size

    def __str__(self) -> str:
        return self.to_string()

    def __int__(self) -> int:
        return self._value & self._mask()

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _CppBitset):
            return (self._value, self._size) == (other._value, other._size)
        return NotImplemented

    def __and__(self, other: _CppBitset) -> _CppBitset:
        return _CppBitset(self._size, self._value & other._value)

    def __or__(self, other: _CppBitset) -> _CppBitset:
        return _CppBitset(self._size, self._value | other._value)

    def __xor__(self, other: _CppBitset) -> _CppBitset:
        return _CppBitset(self._size, self._value ^ other._value)

    def __invert__(self) -> _CppBitset:
        return _CppBitset(self._size, (~self._value) & self._mask())


def _hywpy_queue(items: Any = ()) -> _CppQueue:
    return _CppQueue(items)


def _hywpy_stack(items: Any = ()) -> _CppStack:
    return _CppStack(items)


def _hywpy_priority_queue(
    items: Any = None,
    min_heap: bool = False,
    comparator: Any = None,
) -> _CppPriorityQueue:
    return _CppPriorityQueue(items, min_heap, comparator)


def _hywpy_deque(items: Any = ()) -> _CppDeque:
    return _CppDeque(items or ())


def _hywpy_list(items: Any = ()) -> _CppList:
    return _CppList(items or ())


def _hywpy_multiset(items: Any = ()) -> _CppMultiSet:
    return _CppMultiSet(items)


def _hywpy_unordered_map(items: Any = ()) -> _CppUnorderedMap:
    if isinstance(items, dict):
        return _CppUnorderedMap(items)
    return _CppUnorderedMap(dict(items))


def _hywpy_multimap(items: Any = ()) -> _CppMultiMap:
    return _CppMultiMap(items)


def _hywpy_unordered_multiset(items: Any = ()) -> _CppUnorderedMultiSet:
    return _CppUnorderedMultiSet(items)


def _hywpy_unordered_set(items: Any = ()) -> _CppUnorderedSet:
    return _CppUnorderedSet(items)


def _hywpy_bitset(size_or_value: Any = 0, value: Any = None) -> _CppBitset:
    if isinstance(size_or_value, _CppBitset):
        return _CppBitset(size_or_value.size(), int(size_or_value))
    return _CppBitset(size_or_value, value)


def _trunc_div(left: int, right: int) -> int:
    if right == 0:
        raise ZeroDivisionError("duration division by zero")
    quotient = abs(left) // abs(right)
    return quotient if (left >= 0) == (right > 0) else -quotient


class _HywpyTimePoint:
    __slots__ = ("_ns",)

    def __init__(self, ns: int) -> None:
        self._ns = int(ns)

    def __add__(self, other: Any) -> _HywpyTimePoint:
        if isinstance(other, _HywpyDuration):
            return _HywpyTimePoint(self._ns + other._ns)
        return NotImplemented

    def __radd__(self, other: Any) -> _HywpyTimePoint:
        return self.__add__(other)

    def __sub__(self, other: Any) -> Any:
        if isinstance(other, _HywpyTimePoint):
            return _HywpyDuration(self._ns - other._ns, "ns")
        if isinstance(other, _HywpyDuration):
            return _HywpyTimePoint(self._ns - other._ns)
        return NotImplemented

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _HywpyTimePoint) and self._ns == other._ns

    def __lt__(self, other: Any) -> bool:
        if isinstance(other, _HywpyTimePoint):
            return self._ns < other._ns
        return NotImplemented

    def __le__(self, other: Any) -> bool:
        if isinstance(other, _HywpyTimePoint):
            return self._ns <= other._ns
        return NotImplemented

    def __gt__(self, other: Any) -> bool:
        if isinstance(other, _HywpyTimePoint):
            return self._ns > other._ns
        return NotImplemented

    def __ge__(self, other: Any) -> bool:
        if isinstance(other, _HywpyTimePoint):
            return self._ns >= other._ns
        return NotImplemented

    def time_since_epoch(self) -> _HywpyDuration:
        return _HywpyDuration(self._ns, "ns")


_DURATION_UNITS = {
    "ns": 1,
    "us": 1_000,
    "ms": 1_000_000,
    "s": 1_000_000_000,
    "min": 60_000_000_000,
    "h": 3_600_000_000_000,
}


class _HywpyDuration:
    __slots__ = ("_ns", "_unit")

    def __init__(self, value: Any, unit: str = "ns") -> None:
        if isinstance(value, _HywpyDuration):
            self._ns = value._ns
        elif isinstance(value, _HywpyTimePoint):
            self._ns = value._ns
        else:
            self._ns = int(float(value) * _DURATION_UNITS.get(unit, 1))
        self._unit = unit

    @classmethod
    def _from_ns(cls, ns: int, unit: str = "ns") -> _HywpyDuration:
        instance = cls.__new__(cls)
        instance._ns = int(ns)
        instance._unit = unit
        return instance

    def count(self) -> int:
        return _trunc_div(self._ns, _DURATION_UNITS.get(self._unit, 1))

    def _common_unit(self, other: _HywpyDuration) -> str:
        if _DURATION_UNITS.get(other._unit, 1) < _DURATION_UNITS.get(self._unit, 1):
            return other._unit
        return self._unit

    def __add__(self, other: Any) -> Any:
        if isinstance(other, _HywpyDuration):
            return _HywpyDuration._from_ns(self._ns + other._ns, self._common_unit(other))
        if isinstance(other, _HywpyTimePoint):
            return _HywpyTimePoint(other._ns + self._ns)
        return NotImplemented

    def __radd__(self, other: Any) -> Any:
        if isinstance(other, _HywpyTimePoint):
            return other + self
        return NotImplemented

    def __sub__(self, other: Any) -> Any:
        if isinstance(other, _HywpyDuration):
            return _HywpyDuration._from_ns(self._ns - other._ns, self._common_unit(other))
        return NotImplemented

    def __neg__(self) -> _HywpyDuration:
        return _HywpyDuration._from_ns(-self._ns, self._unit)

    def __mul__(self, other: Any) -> _HywpyDuration:
        if isinstance(other, (int, float)) and not isinstance(other, bool):
            if isinstance(other, float):
                return _HywpyDuration._from_ns(int(self._ns * other), self._unit)
            return _HywpyDuration._from_ns(self._ns * other, self._unit)
        return NotImplemented

    __rmul__ = __mul__

    def __truediv__(self, other: Any) -> Any:
        if isinstance(other, _HywpyDuration):
            return _trunc_div(self._ns, other._ns)
        if isinstance(other, (int, float)) and not isinstance(other, bool):
            if isinstance(other, float):
                return _HywpyDuration._from_ns(int(self._ns / other), self._unit)
            return _HywpyDuration._from_ns(_trunc_div(self._ns, int(other)), self._unit)
        return NotImplemented

    def __floordiv__(self, other: Any) -> Any:
        if isinstance(other, _HywpyDuration):
            return _trunc_div(self._ns, other._ns)
        if isinstance(other, (int, float)) and not isinstance(other, bool):
            return _HywpyDuration._from_ns(_trunc_div(self._ns, int(other)), self._unit)
        return NotImplemented

    def __mod__(self, other: Any) -> _HywpyDuration:
        if isinstance(other, _HywpyDuration):
            quotient = _trunc_div(self._ns, other._ns)
            return _HywpyDuration._from_ns(self._ns - quotient * other._ns, self._unit)
        return NotImplemented

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _HywpyDuration) and self._ns == other._ns

    def __lt__(self, other: Any) -> bool:
        if isinstance(other, _HywpyDuration):
            return self._ns < other._ns
        return NotImplemented

    def __le__(self, other: Any) -> bool:
        if isinstance(other, _HywpyDuration):
            return self._ns <= other._ns
        return NotImplemented

    def __gt__(self, other: Any) -> bool:
        if isinstance(other, _HywpyDuration):
            return self._ns > other._ns
        return NotImplemented

    def __ge__(self, other: Any) -> bool:
        if isinstance(other, _HywpyDuration):
            return self._ns >= other._ns
        return NotImplemented

    def __str__(self) -> str:
        return str(self.count())

    def __int__(self) -> int:
        return self.count()

    def __float__(self) -> float:
        return self._ns / _DURATION_UNITS.get(self._unit, 1)


_PROCESS_START = time.perf_counter()


def _hywpy_sleep_ms(ms: Any) -> None:
    seconds = float(ms) / 1000.0
    if seconds > 0:
        time.sleep(seconds)


def _hywpy_sleep_us(us: Any) -> None:
    seconds = float(us) / 1_000_000.0
    if seconds > 0:
        time.sleep(seconds)


def _hywpy_sleep_seconds(seconds: Any) -> None:
    delay = float(seconds)
    if delay > 0:
        time.sleep(delay)


def _hywpy_clock() -> int:
    return int((time.perf_counter() - _PROCESS_START) * 1000)


CLOCKS_PER_SEC = 1000


def _hywpy_steady_now() -> _HywpyTimePoint:
    return _HywpyTimePoint(int(time.perf_counter() * 1_000_000_000))


def _hywpy_duration_cast(value: Any, unit: str = "ms") -> _HywpyDuration:
    if isinstance(value, _HywpyDuration):
        return _HywpyDuration(value, unit)
    if isinstance(value, _HywpyTimePoint):
        return _HywpyDuration(value._ns, "ns")
    return _HywpyDuration(value, unit)


def _hywpy_duration_ms(value: Any) -> _HywpyDuration:
    return _HywpyDuration(value, "ms")


def _hywpy_system(command: Any) -> int:
    return os.system(str(command))


def _hywpy_getenv(name: Any, default: Any = None) -> Any:
    return os.environ.get(str(name), default)


class _CppIosFlags:
    """Combined ``std::ios`` open mode flags."""

    __slots__ = ("in_", "out", "app", "ate", "trunc", "binary")

    def __init__(
        self,
        in_: bool = False,
        out: bool = False,
        app: bool = False,
        ate: bool = False,
        trunc: bool = False,
        binary: bool = False,
    ) -> None:
        self.in_ = bool(in_)
        self.out = bool(out)
        self.app = bool(app)
        self.ate = bool(ate)
        self.trunc = bool(trunc)
        self.binary = bool(binary)

    def __or__(self, other: Any) -> _CppIosFlags:
        if not isinstance(other, _CppIosFlags):
            return NotImplemented
        return _CppIosFlags(
            self.in_ or other.in_,
            self.out or other.out,
            self.app or other.app,
            self.ate or other.ate,
            self.trunc or other.trunc,
            self.binary or other.binary,
        )

    __ror__ = __or__

    def mode(self) -> str:
        if self.app or self.ate:
            mode = "a+" if self.in_ else "a"
        elif self.trunc or (self.out and not self.in_):
            mode = "w+" if self.in_ else "w"
        elif self.in_ and self.out:
            mode = "r+"
        elif self.in_:
            mode = "r"
        else:
            mode = "r"
        if self.binary:
            mode += "b"
        return mode

    def __str__(self) -> str:
        return self.mode()

    def __repr__(self) -> str:
        return f"_CppIosFlags({self.mode()!r})"


def _hywpy_ios_flag(name: Any) -> _CppIosFlags:
    key = str(name)
    return _CppIosFlags(
        in_=key == "in",
        out=key == "out",
        app=key == "app",
        ate=key == "ate",
        trunc=key == "trunc",
        binary=key == "binary",
    )


class _HywpyStream(_Cin):
    """C++ ``ifstream`` / ``ofstream`` / ``fstream`` / ``FILE*`` wrapper."""

    def __init__(self, path: Any = None, mode: Any = None, kind: str = "fstream") -> None:
        super().__init__()
        self._kind = kind
        self._file: Any = None
        self._path: str | None = None
        self._mode: str = ""
        self._is_string_stream = False
        self._closed = False
        if path is not None:
            self.open(path, mode)

    def _default_mode(self) -> str:
        if self._kind == "ifstream":
            return "r"
        if self._kind == "ofstream":
            return "w"
        return "r+"

    def open(self, path: Any, mode: Any = None) -> None:
        if isinstance(mode, _CppIosFlags):
            mode = mode.mode()
        text_mode = str(mode) if mode is not None else self._default_mode()
        self.close()
        self._path = str(path)
        self._mode = text_mode
        self._buffer.clear()
        self._eof = False
        self._fail = False
        python_mode = text_mode
        if (
            "+" not in python_mode
            and "r" not in python_mode
            and "w" not in python_mode
            and "a" not in python_mode
        ):
            python_mode = "r"
        if python_mode == "r+" and not os.path.exists(self._path):
            python_mode = "w+"
        try:
            if "b" in python_mode:
                self._file = open(self._path, python_mode)
            else:
                self._file = open(
                    self._path,
                    python_mode,
                    encoding="utf-8",
                    errors="replace",
                    newline="",
                )
            self._closed = False
        except OSError:
            self._file = None
            self._fail = True
            self._closed = True

    def __bool__(self) -> bool:
        return self.is_open() and not self._fail

    def _readline(self) -> str:
        if self._file is None:
            self._eof = True
            return ""
        line = self._file.readline()
        if isinstance(line, bytes):
            line = line.decode("utf-8", "replace")
        if line == "":
            self._eof = True
            return ""
        if line.endswith("\n"):
            line = line[:-1]
        if line.endswith("\r"):
            line = line[:-1]
        return line

    def _refill(self) -> bool:
        while not self._buffer:
            line = self._readline()
            if line == "":
                self._eof = True
                return False
            self._buffer.extend(line.split())
        return True

    def getline(self, delim: str = "\n") -> str:
        if self._buffer:
            rest = " ".join(self._buffer)
            self._buffer.clear()
            return rest
        if self._file is None:
            self._eof = True
            return ""
        raw = self._file.readline()
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        if raw == "":
            self._eof = True
            return ""
        if raw.endswith("\n"):
            raw = raw[:-1]
        if raw.endswith("\r"):
            raw = raw[:-1]
        if delim != "\n" and delim in raw:
            raw = raw.split(delim, 1)[0]
        return raw

    def ignore(self, count: int = 1, delim: str = "\n") -> Any:
        if count == 1 and delim != "\n":
            self.getline(delim)
            return self
        if self._file is None:
            return self
        self._buffer.clear()
        if count < 0:
            while True:
                char = self._file.read(1)
                if char in ("", delim):
                    break
            return self
        for _ in range(max(int(count), 0)):
            char = self._file.read(1)
            if char == "":
                self._eof = True
                break
            if char == delim:
                break
        return self

    def get(self) -> Any:
        if self._buffer:
            token = self._buffer.popleft()
            if token:
                if len(token) > 1:
                    self._buffer.appendleft(token[1:])
                return _CppChar(token[0])
            return _CppChar(0)
        if self._file is None:
            self._eof = True
            return _CppChar(0)
        char = self._file.read(1)
        if char == "":
            self._eof = True
            return _CppChar(0)
        return _CppChar(char)

    def peek(self) -> Any:
        if self._file is None:
            return _CppChar(0)
        self._buffer.clear()
        try:
            position = self._file.tell()
        except (OSError, ValueError):
            return _CppChar(0)
        char = self._file.read(1)
        try:
            self._file.seek(position)
        except (OSError, ValueError):
            pass
        return _CppChar(char) if char else _CppChar(0)

    def write(self, item: Any) -> _HywpyStream:
        if isinstance(item, _Manipulator):
            item.write_to(self)
            return self
        self._write_text(_to_str(item))
        return self

    def _write_text(self, text: str) -> None:
        if self._file is None:
            self._fail = True
            raise ValueError("stream 未打开")
        self._file.write(text)
        try:
            self._file.flush()
        except (OSError, ValueError):
            pass

    def put(self, value: Any) -> _HywpyStream:
        return self.write(value)

    def put_newline(self) -> _HywpyStream:
        self._write_text("\n")
        return self

    def __lshift__(self, item: Any) -> _HywpyStream:
        if isinstance(item, _Manipulator):
            item.write_to(self)
            return self
        return self.write(item)

    def flush(self) -> None:
        if self._file is not None:
            self._file.flush()

    def close(self) -> None:
        if self._file is not None:
            try:
                self._file.close()
            finally:
                self._file = None
        self._closed = True

    def is_open(self) -> bool:
        return self._file is not None and not self._closed

    def eof(self) -> bool:
        return self._eof and not self._buffer

    def fail(self) -> bool:
        return self._fail

    def good(self) -> bool:
        return self.is_open() and not self._fail

    def clear(self) -> None:
        self._fail = False
        self._eof = False
        self._buffer.clear()

    def read(self, count: int = -1) -> Any:
        if self._file is None:
            return "" if count < 0 else b""
        if count < 0:
            data = self._file.read()
        else:
            data = self._file.read(int(count))
        if isinstance(data, bytes):
            return data
        return data


class _HywpyStringStream(_HywpyStream):
    """``std::stringstream`` / ``istringstream`` / ``ostringstream``."""

    def __init__(self, initial: Any = None, kind: str = "stringstream") -> None:
        super().__init__(None, None, kind=kind)
        self._is_string_stream = True
        text = str(initial) if initial is not None else ""
        self._file = _io.StringIO()
        self._file.write(text)
        if kind in {"istringstream", "stringstream"}:
            self._file.seek(0)
        self._closed = False

    def open(self, path: Any = None, mode: Any = None) -> None:
        return None

    def close(self) -> None:
        return None

    def is_open(self) -> bool:
        return True

    def good(self) -> bool:
        return not self._fail and not self._eof

    def fail(self) -> bool:
        return self._fail

    def str(self, value: Any = None) -> str:
        if value is not None:
            self._file = _io.StringIO(str(value))
            self._buffer.clear()
            self._eof = False
            self._fail = False
            return ""
        if isinstance(self._file, _io.StringIO):
            return self._file.getvalue()
        return ""

    def _readline(self) -> str:
        if isinstance(self._file, _io.StringIO):
            line = self._file.readline()
        else:
            line = ""
        if line == "":
            self._eof = True
            return ""
        if line.endswith("\n"):
            line = line[:-1]
        if line.endswith("\r"):
            line = line[:-1]
        return line

    def _write_text(self, text: str) -> None:
        if not isinstance(self._file, _io.StringIO):
            return
        position = self._file.tell()
        self._file.seek(0, _io.SEEK_END)
        self._file.write(text)
        self._file.seek(position)

    def seekg(self, position: Any = 0, whence: Any = 0) -> None:
        if isinstance(self._file, _io.StringIO):
            origin = {0: _io.SEEK_SET, 1: _io.SEEK_CUR, 2: _io.SEEK_END}.get(
                int(whence), _io.SEEK_SET
            )
            self._file.seek(int(position), origin)
            self._buffer.clear()
            self._eof = False

    def seekp(self, position: Any = 0, whence: Any = 0) -> None:
        self.seekg(position, whence)

    def tellg(self) -> int:
        if isinstance(self._file, _io.StringIO):
            return self._file.tell()
        return 0

    def tellp(self) -> int:
        return self.tellg()


def _hywpy_ifstream(path: Any = None, mode: Any = None) -> _HywpyStream:
    return _HywpyStream(path, mode if mode is not None else "r", kind="ifstream")


def _hywpy_ofstream(path: Any = None, mode: Any = None) -> _HywpyStream:
    return _HywpyStream(path, mode if mode is not None else "w", kind="ofstream")


def _hywpy_fstream(path: Any = None, mode: Any = None) -> _HywpyStream:
    return _HywpyStream(path, mode if mode is not None else "r+", kind="fstream")


def _hywpy_stringstream(initial: Any = None) -> _HywpyStringStream:
    return _HywpyStringStream(initial, kind="stringstream")


def _hywpy_istringstream(initial: Any = None) -> _HywpyStringStream:
    return _HywpyStringStream(initial, kind="istringstream")


def _hywpy_ostringstream(initial: Any = None) -> _HywpyStringStream:
    return _HywpyStringStream(initial, kind="ostringstream")


def _hywpy_sizeof(value: Any) -> int:
    if isinstance(value, (bool, _CppChar)):
        return 1
    if isinstance(value, int):
        return 4
    if isinstance(value, float):
        return 8
    if isinstance(value, (str, _CppString)):
        return len(value)
    if isinstance(value, (list, tuple)):
        if not value:
            return 0
        return len(value) * _hywpy_sizeof(value[0])
    return 4


def _binary_read_value(chunk: bytes, size: int, sample: Any = None) -> Any:
    if size == 1 and isinstance(sample, _CppChar):
        return _CppChar(chunk[0])
    if isinstance(sample, float):
        if size == 4:
            return struct.unpack("<f", chunk)[0]
        if size == 8:
            return struct.unpack("<d", chunk)[0]
    if isinstance(sample, _CppChar) and size == 1:
        return _CppChar(chunk[0])
    if size == 4:
        return struct.unpack("<i", chunk)[0]
    if size == 8:
        return struct.unpack("<q", chunk)[0]
    if size == 2:
        return struct.unpack("<h", chunk)[0]
    if size == 1:
        return chunk[0]
    return int.from_bytes(chunk, "little", signed=False)


def _binary_write_value(value: Any, size: int) -> bytes:
    if isinstance(value, _CppChar):
        value = int(value)
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, float):
        if size == 4:
            return struct.pack("<f", value)
        if size == 8:
            return struct.pack("<d", value)
    if isinstance(value, str):
        return value.encode("utf-8")[:size].ljust(size, b"\0")
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)[:size].ljust(size, b"\0")
    number = int(value)
    return (number & ((1 << (size * 8)) - 1)).to_bytes(size, "little")


def _hywpy_fread(buffer: Any, size: Any, count: Any, stream: Any) -> int:
    item_size = max(1, int(size))
    item_count = max(0, int(count))
    if item_count == 0:
        return 0
    file_obj = getattr(stream, "_file", None)
    if file_obj is None:
        return 0
    try:
        data = file_obj.read(item_size * item_count)
    except (OSError, ValueError):
        if stream is not None:
            stream._fail = True
        return 0
    if isinstance(data, str):
        data = data.encode("utf-8", errors="replace")
    if not data:
        if stream is not None:
            stream._eof = True
        return 0
    read_items = len(data) // item_size
    if len(data) < item_size * item_count and stream is not None:
        stream._eof = True
    if isinstance(buffer, _CppString):
        chars = [
            _CppChar(
                data[index * item_size]
                if item_size == 1
                else data[index * item_size : (index + 1) * item_size]
            )
            for index in range(read_items)
        ]
        buffer._chars[:read_items] = chars
        return read_items
    sample = None
    if isinstance(buffer, list):
        for candidate in buffer:
            if candidate is not None:
                sample = candidate
                break
    values = [
        _binary_read_value(
            data[index * item_size : (index + 1) * item_size],
            item_size,
            sample,
        )
        for index in range(read_items)
    ]
    if isinstance(buffer, list):
        if len(buffer) < read_items:
            buffer.extend([None] * (read_items - len(buffer)))
        buffer[:read_items] = values
    return read_items


def _hywpy_fwrite(buffer: Any, size: Any, count: Any, stream: Any) -> int:
    item_size = max(1, int(size))
    item_count = max(0, int(count))
    if item_count == 0:
        return 0
    if isinstance(buffer, (str, _CppString)):
        raw = str(buffer).encode("utf-8")
        payload = raw[: item_size * item_count]
    elif isinstance(buffer, (bytes, bytearray)):
        payload = bytes(buffer)[: item_size * item_count]
    else:
        items = list(buffer) if hasattr(buffer, "__iter__") else [buffer]
        available = min(item_count, len(items))
        payload = b"".join(_binary_write_value(item, item_size) for item in items[:available])
    if not payload:
        return 0
    file_obj = getattr(stream, "_file", None)
    if file_obj is None:
        return 0
    try:
        file_obj.write(payload)
        if hasattr(file_obj, "flush"):
            file_obj.flush()
    except (OSError, ValueError, TypeError):
        if stream is not None:
            stream._fail = True
        return 0
    return len(payload) // item_size


def _hywpy_fopen(path: Any, mode: Any = "r") -> _HywpyStream:
    raw_mode = str(mode)
    mode_text = raw_mode.replace("b", "")
    if "r" in mode_text and "+" not in mode_text:
        kind = "ifstream"
    elif "a" in mode_text or "w" in mode_text:
        kind = "ofstream" if "+" not in mode_text else "fstream"
    else:
        kind = "fstream"
    return _HywpyStream(path, raw_mode, kind=kind)


def _hywpy_fclose(stream: Any) -> int:
    if stream is not None and hasattr(stream, "close"):
        stream.close()
    return 0


def _hywpy_freopen(path: Any, mode: Any, target: Any = "stdin") -> Any:
    """Redirect ``stdin`` / ``stdout`` / ``stderr`` like C ``freopen``."""

    target_name = str(target)
    raw_mode = str(mode)
    mode_text = raw_mode.replace("b", "")
    binary = "b" in raw_mode
    if "r" in mode_text and "+" not in mode_text:
        kind = "ifstream"
    elif "a" in mode_text:
        kind = "ofstream"
    else:
        kind = "ofstream" if "r+" not in mode_text else "fstream"
    if "+" in mode_text and target_name == "stdin":
        python_mode = "r+" if "r" in mode_text else "w+"
    else:
        python_mode = mode_text or "r"
    if binary and "b" not in python_mode:
        python_mode += "b"
    filename = str(path)
    open_options: dict[str, Any] = (
        {} if binary else {"encoding": "utf-8", "errors": "replace", "newline": ""}
    )
    try:
        if target_name == "stdin":
            stream = open(filename, python_mode, **open_options)
            try:
                sys.stdin.flush()
            except (OSError, ValueError):
                pass
            sys.stdin = stream
            cin.reset()
        elif target_name == "stderr":
            stream = open(filename, python_mode, **open_options)
            sys.stderr = stream
        else:
            if hasattr(sys.stdout, "flush"):
                try:
                    sys.stdout.flush()
                except (OSError, ValueError):
                    pass
            stream = open(filename, python_mode, **open_options)
            sys.stdout = stream
        return _HywpyStream(filename, python_mode, kind=kind)
    except OSError as exc:
        raise OSError(f"freopen 无法打开文件 '{filename}': {exc}") from exc


def _hywpy_format(fmt: Any, *args: Any) -> str:
    """Format a C ``printf``-style string and return the text."""
    text = str(fmt)
    output: list[str] = []
    arg_index = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char != "%":
            output.append(char)
            index += 1
            continue
        if index + 1 < len(text) and text[index + 1] == "%":
            output.append("%")
            index += 2
            continue
        end = index + 1
        while end < len(text) and text[end] in "-+ #0123456789.*lhzu":
            end += 1
        if end >= len(text) or arg_index >= len(args):
            output.append(text[index : end + 1])
            index = end + 1
            continue
        conversion = text[end]
        spec_body = (
            text[index + 1 : end]
            .replace("ll", "")
            .replace("hh", "")
            .replace("l", "")
            .replace("h", "")
            .replace("z", "")
        )
        value = args[arg_index]
        arg_index += 1
        try:
            if conversion in "di":
                output.append(("%" + spec_body + "d") % int(value))
            elif conversion == "u":
                output.append(("%" + spec_body + "d") % (int(value) & 0xFFFFFFFFFFFFFFFF))
            elif conversion in "fFeEgG":
                output.append(("%" + spec_body + conversion) % float(value))
            elif conversion == "c":
                output.append(
                    chr(int(value)) if isinstance(value, (int, _CppChar)) else str(value)[:1]
                )
            elif conversion == "s":
                output.append(str(value))
            elif conversion in "xXo":
                output.append(("%" + spec_body + conversion) % int(value))
            elif conversion == "p":
                output.append("0x" + format(int(value), "x"))
            else:
                output.append(str(value))
        except (TypeError, ValueError):
            output.append(str(value))
        index = end + 1
    return "".join(output)


def _hywpy_sprintf(fmt: Any, *args: Any) -> str:
    return _hywpy_format(fmt, *args)


def _hywpy_fprintf(stream: Any, fmt: Any, *args: Any) -> int:
    text = _hywpy_format(fmt, *args)
    if stream is None:
        sys.stdout.write(text)
        return len(text)
    if isinstance(stream, _HywpyStream):
        stream._write_text(text)
    elif hasattr(stream, "write"):
        stream.write(text)
    else:
        sys.stdout.write(text)
    return len(text)


def _hywpy_fputs(text: Any, stream: Any = None) -> int:
    rendered = str(text)
    if isinstance(stream, _HywpyStream):
        stream._write_text(rendered)
    elif stream is not None and stream is not sys.stdout and hasattr(stream, "write"):
        stream.write(rendered)
    else:
        sys.stdout.write(rendered)
    return 0


def _hywpy_fgets(stream: Any, _size: int = 0) -> str:
    if isinstance(stream, _HywpyStream):
        return stream.getline()
    line = sys.stdin.readline()
    if line.endswith("\n"):
        line = line[:-1]
    return line


def _hywpy_gets() -> str:
    line = sys.stdin.readline()
    if line.endswith("\n"):
        line = line[:-1]
    if line.endswith("\r"):
        line = line[:-1]
    return line


# --------------------------------------------------------------------------
# Algorithm / numeric / string / C library helpers
# --------------------------------------------------------------------------


def _hywpy_strlen(value: Any) -> int:
    return len(str(value))


def _hywpy_strcmp(left: Any, right: Any) -> int:
    a = str(left)
    b = str(right)
    return -1 if a < b else (1 if a > b else 0)


def _hywpy_strncmp(left: Any, right: Any, count: int) -> int:
    a = str(left)[: int(count)]
    b = str(right)[: int(count)]
    return -1 if a < b else (1 if a > b else 0)


def _hywpy_strcpy(_dest: Any, source: Any) -> Any:
    return source if isinstance(source, _CppString) else _hywpy_string(source)


def _hywpy_strncpy(_dest: Any, source: Any, count: int) -> Any:
    text = str(source)[: max(int(count), 0)]
    return _hywpy_string(text)


def _hywpy_strcat(dest: Any, source: Any) -> Any:
    if isinstance(dest, _CppString):
        dest += source
        return dest
    return str(dest) + str(source)


def _hywpy_memset(container: Any, value: Any, count: int) -> Any:
    if isinstance(value, _CppChar):
        fill_value = value._value
    elif isinstance(value, int) and not isinstance(value, bool):
        fill_value = value & 0xFF
    else:
        fill_value = None
    limit = min(int(count), len(container))
    if isinstance(container, list):
        replacement = _hywpy_char(fill_value) if fill_value is not None else value
        for index in range(limit):
            container[index] = replacement
    elif isinstance(container, _CppString):
        char = chr(fill_value) if fill_value is not None else str(value)[:1]
        for index in range(limit):
            container[index] = char
    elif isinstance(container, bytearray):
        if fill_value is not None:
            for index in range(limit):
                container[index] = fill_value
    return container


def _hywpy_memcpy(dest: Any, source: Any, count: int) -> Any:
    limit = max(int(count), 0)
    if isinstance(dest, list):
        for index in range(min(limit, len(source), len(dest))):
            dest[index] = source[index]
    return dest


def _hywpy_strstr(text: Any, needle: Any) -> Any:
    haystack = str(text)
    sub = str(needle)
    index = haystack.find(sub)
    if index < 0:
        return None
    return _hywpy_string(haystack[index:])


def _hywpy_strchr(text: Any, char: Any) -> Any:
    haystack = str(text)
    target = str(char) if isinstance(char, (str, _CppChar)) else chr(int(char))
    if len(target) > 1:
        target = target[0]
    index = haystack.find(target)
    if index < 0:
        return None
    return _hywpy_string(haystack[index:])


def _hywpy_strrchr(text: Any, char: Any) -> Any:
    haystack = str(text)
    target = str(char) if isinstance(char, (str, _CppChar)) else chr(int(char))
    if len(target) > 1:
        target = target[0]
    index = haystack.rfind(target)
    if index < 0:
        return None
    return _hywpy_string(haystack[index:])


_HYWPY_STRTOK_STATE: dict[str, Any] = {"text": "", "pos": 0}


def _hywpy_strtok(text: Any, delim: Any) -> Any:
    if text is not None:
        _HYWPY_STRTOK_STATE["text"] = str(text)
        _HYWPY_STRTOK_STATE["pos"] = 0
    source = str(_HYWPY_STRTOK_STATE["text"])
    pos = int(_HYWPY_STRTOK_STATE["pos"])
    delimiters = set(str(delim))
    while pos < len(source) and source[pos] in delimiters:
        pos += 1
    if pos >= len(source):
        _HYWPY_STRTOK_STATE["pos"] = pos
        return None
    end = pos
    while end < len(source) and source[end] not in delimiters:
        end += 1
    token = source[pos:end]
    _HYWPY_STRTOK_STATE["pos"] = end
    return _hywpy_string(token)


def _hywpy_isdigit(value: Any) -> int:
    text = str(value)
    return 1 if text and text[0].isdigit() else 0


def _hywpy_isalpha(value: Any) -> int:
    text = str(value)
    return 1 if text and text[0].isalpha() else 0


def _hywpy_isalnum(value: Any) -> int:
    text = str(value)
    return 1 if text and text[0].isalnum() else 0


def _hywpy_isspace(value: Any) -> int:
    text = str(value)
    return 1 if text and text[0].isspace() else 0


def _hywpy_isupper(value: Any) -> int:
    text = str(value)
    return 1 if text and text[0].isupper() else 0


def _hywpy_islower(value: Any) -> int:
    text = str(value)
    return 1 if text and text[0].islower() else 0


def _hywpy_tolower(value: Any) -> _CppChar:
    text = str(value)
    return _CppChar(text[0].lower() if text else 0)


def _hywpy_toupper(value: Any) -> _CppChar:
    text = str(value)
    return _CppChar(text[0].upper() if text else 0)


def _hywpy_atoi(value: Any) -> int:
    text = str(value).lstrip()
    sign = -1 if text.startswith("-") else 1
    if text[:1] in "+-":
        text = text[1:]
    digits = ""
    for char in text:
        if char.isdigit():
            digits += char
        else:
            break
    return sign * int(digits) if digits else 0


def _hywpy_atoll(value: Any) -> int:
    return _hywpy_atoi(value)


def _hywpy_atof(value: Any) -> float:
    text = str(value).lstrip()
    matched = ""
    allowed = "0123456789+-.eE"
    for index, char in enumerate(text):
        if char in allowed and not (char in "+-" and index > 0 and text[index - 1] not in "eE"):
            matched += char
        else:
            break
    try:
        return float(matched)
    except ValueError:
        return 0.0


class _CppError(Exception):
    """``std::exception``-style error object with ``what()``."""

    def __init__(self, message: Any = "") -> None:
        self.message = str(message)
        super().__init__(self.message)

    def what(self) -> str:
        return self.message

    def __str__(self) -> str:
        return self.message


class _CppThrown(Exception):
    """Python carrier for arbitrary C++ ``throw`` values."""

    def __init__(self, value: Any) -> None:
        self.value = value
        super().__init__(str(value))

    def __str__(self) -> str:
        return str(self.value)


def _hywpy_make_error(message: Any = "") -> _CppError:
    return _CppError(message)


def _hywpy_throw(value: Any) -> None:
    raise _CppThrown(value)


def _hywpy_exception_value(exc: BaseException) -> Any:
    return exc.value if isinstance(exc, _CppThrown) else exc


def _hywpy_exception_matches(exc: BaseException, kind: str) -> bool:
    value = _hywpy_exception_value(exc)
    if kind == "any":
        return True
    if kind == "error":
        return isinstance(value, _CppError)
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "char":
        return isinstance(value, _CppChar)
    if kind == "float":
        return isinstance(value, float)
    if kind == "string":
        return isinstance(value, (str, _CppString, _CppChar))
    return True


def _hywpy_lower_bound(sequence: Any, value: Any) -> int:
    return bisect.bisect_left(list(sequence), value)


def _hywpy_upper_bound(sequence: Any, value: Any) -> int:
    return bisect.bisect_right(list(sequence), value)


def _hywpy_count(sequence: Any, value: Any) -> int:
    return list(sequence).count(value)


def _hywpy_find(sequence: Any, value: Any) -> int:
    try:
        return list(sequence).index(value)
    except ValueError:
        return -1


def _hywpy_iter_deref(sequence: Any, index: Any) -> Any:
    position = int(index)
    if position < 0 or position >= len(sequence):
        raise IndexError("iterator does not reference a valid element")
    return sequence[position]


def _hywpy_max_element(sequence: Any, comparator: Any = None) -> int:
    items = list(sequence)
    if not items:
        return -1
    best = 0
    for index in range(1, len(items)):
        chosen = items[best]
        current = items[index]
        better = chosen < current if comparator is None else comparator(chosen, current)
        if better:
            best = index
    return best


def _hywpy_min_element(sequence: Any, comparator: Any = None) -> int:
    items = list(sequence)
    if not items:
        return -1
    best = 0
    for index in range(1, len(items)):
        chosen = items[best]
        current = items[index]
        better = current < chosen if comparator is None else comparator(current, chosen)
        if better:
            best = index
    return best


def _hywpy_fill(container: Any, value: Any) -> Any:
    if isinstance(container, list):
        for index in range(len(container)):
            container[index] = value
    return container


def _hywpy_reverse(container: Any) -> Any:
    if isinstance(container, list):
        container.reverse()
    elif isinstance(container, _CppString):
        container._chars.reverse()
    return container


def _hywpy_erase_unique(container: Any) -> int:
    length = _hywpy_unique(container)
    if isinstance(container, _CppVector):
        del container[length:]
    elif isinstance(container, list):
        del container[length:]
    return length


def _hywpy_cmp_to_key(comparator: Any) -> Any:
    if comparator is None:
        return functools.cmp_to_key(lambda left, right: (left > right) - (left < right))

    def compare(left: Any, right: Any) -> int:
        if comparator(left, right):
            return -1
        if comparator(right, left):
            return 1
        return 0

    return functools.cmp_to_key(compare)


def _hywpy_sorted_copy(sequence: Any, comparator: Any = None) -> list[Any]:
    items = list(sequence)
    if comparator is None:
        return sorted(items)
    return sorted(items, key=_hywpy_cmp_to_key(comparator))


def _hywpy_nth_element(container: Any, nth: Any, comparator: Any = None) -> Any:
    ordered = _hywpy_sorted_copy(container, comparator)
    if isinstance(container, list):
        container[:] = ordered
    elif isinstance(container, _CppString):
        container._chars[:] = ordered
    return container


def _hywpy_partial_sort(container: Any, middle: Any, comparator: Any = None) -> Any:
    return _hywpy_nth_element(container, middle, comparator)


def _hywpy_inplace_merge(container: Any, middle: Any, comparator: Any = None) -> Any:
    return _hywpy_nth_element(container, middle, comparator)


def _hywpy_rotate(container: Any, middle: Any) -> Any:
    length = len(container)
    if length == 0:
        return container
    shift = int(middle) % length
    if shift == 0:
        return container
    if isinstance(container, _CppString):
        container._chars[:] = container._chars[shift:] + container._chars[:shift]
    elif isinstance(container, list):
        container[:] = container[shift:] + container[:shift]
    return container


def _hywpy_merge(left: Any, right: Any, comparator: Any = None) -> list[Any]:
    return _hywpy_sorted_copy(list(left) + list(right), comparator)


def _hywpy_merge_into(left: Any, right: Any, destination: Any, comparator: Any = None) -> Any:
    merged = _hywpy_merge(left, right, comparator)
    if isinstance(destination, list):
        destination.extend(merged)
    return destination


def _hywpy_exit(code: Any = 0) -> None:
    raise SystemExit(int(code))


def _hywpy_assert(condition: Any, message: Any = "") -> None:
    if not condition:
        raise AssertionError(str(message) if message not in (None, "") else "assertion failed")


def _hywpy_unique(container: Any) -> int:
    if not isinstance(container, list) or not container:
        return 0
    write = 1
    for read in range(1, len(container)):
        if container[read] != container[write - 1]:
            container[write] = container[read]
            write += 1
    return write


def _hywpy_accumulate(sequence: Any, initial: Any = 0) -> Any:
    total = initial
    for item in sequence:
        total = total + item
    return total


def _hywpy_iota(container: Any, start: Any = 0) -> None:
    value = start
    for index in range(len(container)):
        container[index] = value
        value += 1


def _hywpy_next_permutation(sequence: Any) -> bool:
    items = sequence
    n = len(items)
    if n < 2:
        return False
    i = n - 2
    while i >= 0 and not (items[i] < items[i + 1]):
        i -= 1
    if i < 0:
        items.reverse()
        return False
    j = n - 1
    while not (items[i] < items[j]):
        j -= 1
    items[i], items[j] = items[j], items[i]
    items[i + 1 :] = reversed(items[i + 1 :])
    return True


def _hywpy_prev_permutation(sequence: Any) -> bool:
    items = sequence
    n = len(items)
    if n < 2:
        return False
    i = n - 2
    while i >= 0 and not (items[i] > items[i + 1]):
        i -= 1
    if i < 0:
        items.reverse()
        return False
    j = n - 1
    while not (items[i] > items[j]):
        j -= 1
    items[i], items[j] = items[j], items[i]
    items[i + 1 :] = reversed(items[i + 1 :])
    return True


def _hywpy_gcd(left: Any, right: Any) -> int:
    return math.gcd(int(left), int(right))


def _hywpy_lcm(left: Any, right: Any) -> int:
    a = int(left)
    b = int(right)
    if a == 0 or b == 0:
        return 0
    return abs(a * b) // math.gcd(a, b)


_RANDOM = random.Random()


def _hywpy_srand(seed: Any) -> None:
    _RANDOM.seed(int(seed))


def _hywpy_rand() -> int:
    return _RANDOM.randint(0, 32767)


RAND_MAX = 32767


class _HywpyMersenne:
    """Simple ``std::mt19937``-like generator."""

    def __init__(self, seed: Any = None) -> None:
        self._rng = random.Random()
        if seed is None:
            self._rng.seed()
        elif isinstance(seed, (int, float)):
            self._rng.seed(int(seed) & 0xFFFFFFFF)
        else:
            self._rng.seed(str(seed))

    def __call__(self) -> int:
        return self._rng.getrandbits(32)

    def seed(self, value: Any = None) -> None:
        self.__init__(value)

    def min(self) -> int:
        return 0

    def max(self) -> int:
        return 0xFFFFFFFF


class _HywpyUniformInt:
    def __init__(self, low: Any = 0, high: Any = 0) -> None:
        self.low = int(low)
        self.high = int(high)

    def __call__(self, generator: Any = _RANDOM) -> int:
        rng = generator._rng if isinstance(generator, _HywpyMersenne) else generator
        return rng.randint(self.low, self.high)


class _HywpyUniformReal:
    def __init__(self, low: Any = 0.0, high: Any = 1.0) -> None:
        self.low = float(low)
        self.high = float(high)

    def __call__(self, generator: Any = _RANDOM) -> float:
        rng = generator._rng if isinstance(generator, _HywpyMersenne) else generator
        return rng.uniform(self.low, self.high)


def _hywpy_mt19937(seed: Any = None) -> _HywpyMersenne:
    return _HywpyMersenne(seed)


def _hywpy_uniform_int(low: Any, high: Any) -> _HywpyUniformInt:
    return _HywpyUniformInt(low, high)


def _hywpy_uniform_real(low: Any, high: Any) -> _HywpyUniformReal:
    return _HywpyUniformReal(low, high)


def _hywpy_seed_from_clock() -> int:
    return time.perf_counter_ns() & 0xFFFFFFFF


def _hywpy_time(_target: Any = None) -> int:
    return int(time.time())
