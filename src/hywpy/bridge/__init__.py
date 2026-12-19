"""pybind11 bridge: scanning, type validation and binding code generation."""

from hywpy.bridge.binding_gen import (
    DEFAULT_MODULE_NAME,
    TEMPLATES_DIR,
    BindingResult,
    generate_bindings,
    render_template,
)
from hywpy.bridge.cpp_scan import FunctionDecl, Param, scan_functions
from hywpy.bridge.marshalling import (
    MARSHALLING_TABLE,
    MarshallingRule,
    normalize_cpp_type,
    python_type_of,
    split_template_args,
    validate_param_type,
    validate_return_type,
)

__all__ = [
    "DEFAULT_MODULE_NAME",
    "MARSHALLING_TABLE",
    "TEMPLATES_DIR",
    "BindingResult",
    "FunctionDecl",
    "MarshallingRule",
    "Param",
    "generate_bindings",
    "normalize_cpp_type",
    "python_type_of",
    "render_template",
    "scan_functions",
    "split_template_args",
    "validate_param_type",
    "validate_return_type",
]
