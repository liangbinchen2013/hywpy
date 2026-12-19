"""Generate pybind11 module source from embedded C++ blocks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from hywpy.bridge.cpp_scan import FunctionDecl, scan_functions
from hywpy.bridge.marshalling import validate_param_type, validate_return_type
from hywpy.errors import HywpyError, SourceSpan
from hywpy.frontend.ast_nodes import EmbedBlock, Module

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
DEFAULT_MODULE_NAME = "_hywpy_ext"


@dataclass(frozen=True)
class BindingResult:
    """Generated pybind11 module source and the names exported from it."""

    module_name: str
    cpp_source: str
    exported_names: tuple[str, ...]


@dataclass(frozen=True)
class _GeneratedFunction:
    export_name: str
    qualified_name: str


@cache
def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def render_template(template_name: str, **context: object) -> str:
    """Render a bundled Jinja2 template from ``hywpy/templates``."""
    return _environment().get_template(template_name).render(**context)


def generate_bindings(
    module: Module,
    *,
    module_name: str = DEFAULT_MODULE_NAME,
    block_codes: Mapping[EmbedBlock, str] | None = None,
) -> BindingResult:
    """Generate a pybind11 extension module for the C++ blocks in ``module``.

    Every top-level (or namespace-qualified) function definition in a C++ block
    is validated and exported. Unsupported signatures raise ``HywpyError`` with
    a source span pointing into the original ``.hywpy`` file. ``block_codes``
    optionally overrides the embedded code (e.g. after ``$var`` interpolation)
    while diagnostics still use the original block offsets.
    """
    blocks = module.blocks_for("cpp")
    if not blocks:
        return BindingResult(module_name=module_name, cpp_source="", exported_names=())

    generated: list[_GeneratedFunction] = []
    exported_names: list[str] = []
    seen: dict[str, SourceSpan] = {}
    block_views: list[dict[str, str]] = []

    for block in blocks:
        embedded_code = block.code
        if block_codes is not None:
            embedded_code = block_codes.get(block, embedded_code)
        block_views.append(
            {
                "location": f"{module.source_path}:{block.code_line}",
                "code": embedded_code,
            }
        )
        for decl in scan_functions(block.code):
            name_span = _span(module, block, decl.offset, len(decl.name))
            if decl.name in seen:
                raise HywpyError(
                    "E4003",
                    f"重复导出的函数名 '{decl.name}'（不支持函数重载的自动绑定）",
                    hint="请重命名其中一个函数，或手动编写 pybind11 绑定并使用 py::overload_cast",
                    span=name_span,
                )
            seen[decl.name] = name_span
            _validate_function(module, block, decl)
            generated.append(
                _GeneratedFunction(export_name=decl.name, qualified_name=decl.qualified_name)
            )
            exported_names.append(decl.name)

    cpp_source = render_template(
        "pybind_module.cpp.j2",
        blocks=block_views,
        functions=generated,
        module_name=module_name,
    )
    return BindingResult(
        module_name=module_name,
        cpp_source=cpp_source,
        exported_names=tuple(exported_names),
    )


def _validate_function(module: Module, block: EmbedBlock, decl: FunctionDecl) -> None:
    validate_return_type(
        decl.return_type,
        context=f"函数 '{decl.name}' 的返回类型",
        span=_span(module, block, decl.return_offset, len(decl.return_type)),
    )
    for index, param in enumerate(decl.params, start=1):
        label = f"参数 '{param.name}'" if param.name else f"第 {index} 个参数"
        span = _span(module, block, param.offset, max(len(param.type), 1))
        if param.default is not None:
            raise HywpyError(
                "E4003",
                f"函数 '{decl.name}' 的{label}使用了默认参数，自动绑定暂不支持",
                hint="请移除默认值，或手动编写 pybind11 绑定并声明 py::arg(...) 默认值",
                span=span,
            )
        validate_param_type(
            param.type,
            context=f"函数 '{decl.name}' 的{label}",
            span=span,
        )


def _span(module: Module, block: EmbedBlock, offset: int, length: int) -> SourceSpan:
    line, column = block.locate(offset)
    return SourceSpan(
        file=module.source_path,
        line=line,
        column=column,
        length=max(length, 1),
        source_line=module.source_line(line),
    )


__all__ = [
    "DEFAULT_MODULE_NAME",
    "TEMPLATES_DIR",
    "BindingResult",
    "generate_bindings",
    "render_template",
]
