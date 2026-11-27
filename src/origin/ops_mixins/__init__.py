"""Composable mixins for OriginOperations."""
from __future__ import annotations

from importlib import import_module
from typing import Any

_MIXIN_MODULES = {
    "GraphObjectsMixin": ".graph_objects",
    "PlottingMixin": ".plotting",
    "ProjectIoMixin": ".project_io",
    "StylingMixin": ".styling",
}

__all__ = sorted(_MIXIN_MODULES)


def __getattr__(name: str) -> Any:
    module_name = _MIXIN_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = import_module(module_name, __name__)
    return getattr(module, name)
