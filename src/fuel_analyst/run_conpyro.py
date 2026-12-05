"""
Deprecated module path, kept so existing imports keep working.

The ConPyro and FOFEM fire-model runner moved to fuel_analyst.fire_models in FuelAnalyst 0.6.0, because a module named
like its function made ``from fuel_analyst import run_conpyro`` return this module instead of the function. Importing
this module gives the fuel_analyst.fire_models module itself (the same object), so its functions and default
dictionaries are available here unchanged, with a DeprecationWarning. Use ``from fuel_analyst import run_conpyro`` for
the function and ``fuel_analyst.fire_models`` for module-level access (default dictionaries, patching in tests).
"""
import runpy
import sys
import warnings

if __name__ == '__main__':
    # python -m fuel_analyst.run_conpyro keeps running the example routine
    runpy.run_module('fuel_analyst.fire_models', run_name='__main__', alter_sys=True)
else:
    warnings.warn(
        'fuel_analyst.run_conpyro is deprecated: the module moved to fuel_analyst.fire_models. Import the function '
        'with "from fuel_analyst import run_conpyro", and use fuel_analyst.fire_models for the default dictionary.',
        DeprecationWarning,
        stacklevel=2,
    )
    from . import fire_models as _fire_models

    sys.modules[__name__] = _fire_models
