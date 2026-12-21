"""hywpy runtime helpers.

All helpers live in :mod:`hywpy.runtime.io` so compiled executables can embed
that single module.  New helpers are exposed lazily through ``__getattr__``.
"""

from __future__ import annotations

from typing import Any

import hywpy.runtime.io as _io
from hywpy.runtime.io import (
    _Cin,
    _Cout,
    _CppChar,
    _CppMap,
    _CppPair,
    _CppSet,
    _CppString,
    _CppVector,
    _hywpy_char,
    _hywpy_div,
    _hywpy_empty,
    _hywpy_fmt,
    _hywpy_map,
    _hywpy_mod,
    _hywpy_post_inc,
    _hywpy_post_inc_path,
    _hywpy_pre_inc,
    _hywpy_pre_inc_path,
    _hywpy_printf,
    _hywpy_set,
    _hywpy_string,
    _hywpy_substr,
    _hywpy_vec,
    cin,
    cout,
    endl,
    ends,
    flush,
)


def __getattr__(name: str) -> Any:
    try:
        return getattr(_io, name)
    except AttributeError as exc:
        raise AttributeError(f"module 'hywpy.runtime' has no attribute {name!r}") from exc


__all__ = [
    "_Cin",
    "_Cout",
    "_CppChar",
    "_CppMap",
    "_CppPair",
    "_CppSet",
    "_CppString",
    "_CppVector",
    "_hywpy_char",
    "_hywpy_div",
    "_hywpy_empty",
    "_hywpy_fmt",
    "_hywpy_map",
    "_hywpy_mod",
    "_hywpy_post_inc",
    "_hywpy_post_inc_path",
    "_hywpy_pre_inc",
    "_hywpy_pre_inc_path",
    "_hywpy_printf",
    "_hywpy_set",
    "_hywpy_string",
    "_hywpy_substr",
    "_hywpy_vec",
    "cin",
    "cout",
    "endl",
    "ends",
    "flush",
]
