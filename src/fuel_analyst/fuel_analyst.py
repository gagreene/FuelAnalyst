"""
Deprecated module path, kept so existing imports keep working.

The Survey123 orchestrator moved to fuel_analyst.pipeline in FuelAnalyst 0.6.0, because a module named like the
package and its function made ``from fuel_analyst import fuel_analyst`` return this module instead of the function.
Importing this module gives the fuel_analyst.pipeline module itself (the same object), so its functions and default
dictionaries are available here unchanged, with a DeprecationWarning. Use ``from fuel_analyst import fuel_analyst``
for the function and ``fuel_analyst.pipeline`` for module-level access (default dictionaries, patching in tests).
"""
import runpy
import sys
import warnings

if __name__ == '__main__':
    # python -m fuel_analyst.fuel_analyst keeps running the example routine
    runpy.run_module('fuel_analyst.pipeline', run_name='__main__', alter_sys=True)
else:
    warnings.warn(
        'fuel_analyst.fuel_analyst is deprecated: the module moved to fuel_analyst.pipeline. Import the function with '
        '"from fuel_analyst import fuel_analyst", and use fuel_analyst.pipeline for the default dictionaries.',
        DeprecationWarning,
        stacklevel=2,
    )
    from . import pipeline as _pipeline

    sys.modules[__name__] = _pipeline
