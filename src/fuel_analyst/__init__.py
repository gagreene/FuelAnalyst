"""FuelAnalyst public API."""

import sys
import types
from importlib import import_module
from typing import TYPE_CHECKING

__all__ = [
    'fuel_analyst',
    'extract_weather_data',
    'process_fbp_fuel_type',
    'merge_weather_data',
    'run_conpyro',
]

_API_MAP = {
    'fuel_analyst': ('pipeline', 'fuel_analyst'),
    'extract_weather_data': ('tools.extract_nrcan_wx', 'extract_weather_data'),
    'process_fbp_fuel_type': ('tools.fbp_fuel_type', 'process_fbp_fuel_type'),
    'merge_weather_data': ('tools.merge_wx_data', 'merge_weather_data'),
    'run_conpyro': ('fire_models', 'run_conpyro'),
}

if TYPE_CHECKING:
    from .pipeline import fuel_analyst
    from .tools.extract_nrcan_wx import extract_weather_data
    from .tools.fbp_fuel_type import process_fbp_fuel_type
    from .tools.merge_wx_data import merge_weather_data
    from .fire_models import run_conpyro


class _FuelAnalystPackage(types.ModuleType):
    """Package module that keeps the public function names bound to the functions."""

    def __setattr__(self, name: str, value) -> None:
        """
        Ignore the import system binding a deprecated same-named submodule over a public function name.

        Importing fuel_analyst.fuel_analyst or fuel_analyst.run_conpyro (deprecated module paths) makes Python set the
        package attribute of the same name to that module, which would make ``from fuel_analyst import fuel_analyst``
        return a module. The function stays available through __getattr__ instead.

        :param name: Attribute name.
        :param value: Value to bind.
        :return: None. Binds every other attribute normally.
        """
        if name in _API_MAP and isinstance(value, types.ModuleType):
            return
        super().__setattr__(name, value)


def __dir__() -> list[str]:
    """
    Return the sorted public API names exposed by this package.

    :return: Sorted list of public API names.
    """
    return sorted(__all__)


def __getattr__(name: str):
    """
    Lazily load public API callables on first access.

    :param name: Public attribute name to load.
    :return: Requested public API callable.
    """
    if name not in _API_MAP:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')

    module_name, attr_name = _API_MAP[name]
    module = import_module(f'.{module_name}', __name__)
    return getattr(module, attr_name)


sys.modules[__name__].__class__ = _FuelAnalystPackage
