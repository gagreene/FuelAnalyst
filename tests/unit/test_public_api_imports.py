"""The package root exposes the fuel_analyst() and run_conpyro() functions, whatever was imported before.

Each check runs in a fresh interpreter, because the answer depends on which modules are already imported.
"""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

_SRC = str(Path(__file__).resolve().parents[2] / 'src')


def _run(code: str) -> subprocess.CompletedProcess:
    """
    Run code in a fresh interpreter that imports FuelAnalyst from this checkout.

    :param code: Python source to run.
    :return: The completed process, with captured output.
    """
    env = dict(os.environ, PYTHONPATH=_SRC + os.pathsep + os.environ.get('PYTHONPATH', ''))
    return subprocess.run([sys.executable, '-c', textwrap.dedent(code)], capture_output=True, text=True, env=env)


def test_root_imports_return_the_functions_in_a_fresh_interpreter():
    result = _run('''
        import types, warnings
        warnings.simplefilter('error', DeprecationWarning)
        from fuel_analyst import fuel_analyst, run_conpyro
        assert isinstance(fuel_analyst, types.FunctionType), type(fuel_analyst)
        assert isinstance(run_conpyro, types.FunctionType), type(run_conpyro)
        assert fuel_analyst.__module__ == 'fuel_analyst.pipeline'
        assert run_conpyro.__module__ == 'fuel_analyst.fire_models'
    ''')
    assert result.returncode == 0, result.stderr


def test_root_imports_return_the_functions_after_the_modules_were_imported():
    result = _run('''
        import types, warnings
        warnings.simplefilter('ignore', DeprecationWarning)
        import fuel_analyst.pipeline, fuel_analyst.fire_models
        import fuel_analyst.fuel_analyst, fuel_analyst.run_conpyro
        from fuel_analyst import fuel_analyst, run_conpyro
        assert isinstance(fuel_analyst, types.FunctionType), type(fuel_analyst)
        assert isinstance(run_conpyro, types.FunctionType), type(run_conpyro)
    ''')
    assert result.returncode == 0, result.stderr


def test_old_module_paths_still_import_and_warn():
    result = _run('''
        import importlib, warnings
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            from fuel_analyst.fuel_analyst import default_conpyro_dict, fuel_analyst
            from fuel_analyst.run_conpyro import default_fire_modelling_dict, run_conpyro
        assert sum(issubclass(w.category, DeprecationWarning) for w in caught) == 2, [str(w.message) for w in caught]
        pipeline = importlib.import_module('fuel_analyst.pipeline')
        fire_models = importlib.import_module('fuel_analyst.fire_models')
        assert importlib.import_module('fuel_analyst.fuel_analyst') is pipeline
        assert importlib.import_module('fuel_analyst.run_conpyro') is fire_models
        assert fuel_analyst is pipeline.fuel_analyst and default_conpyro_dict is pipeline.default_conpyro_dict
        assert run_conpyro is fire_models.run_conpyro
        assert default_fire_modelling_dict is fire_models.default_fire_modelling_dict
    ''')
    assert result.returncode == 0, result.stderr
