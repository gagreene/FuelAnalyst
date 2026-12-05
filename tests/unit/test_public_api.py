import fuel_analyst
from fuel_analyst import components


def test_package_lazy_api_exposes_documented_entry_points():
    # Other tests import fuel_analyst.pipeline and the deprecated module paths first; the names still give functions
    for name in ('fuel_analyst', 'run_conpyro', 'process_fbp_fuel_type', 'extract_weather_data', 'merge_weather_data'):
        assert callable(getattr(fuel_analyst, name)), name
    assert 'fuel_analyst' in dir(fuel_analyst)


def test_component_lazy_api_loads_fuelanalyst_modules():
    assert components.helper.__name__.endswith('.helper')
    assert components.woody_debris.__name__.endswith('.woody_debris')
    assert 'trees' in dir(components)
