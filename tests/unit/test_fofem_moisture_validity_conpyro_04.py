"""FOFEM moisture limits exclude, never clamp, the moisture that the vendored ConPyro 0.4.0 calculates.

ConPyro 0.4.0 bounds forest weather to FFMC 80-99 and DMC 5-250 before calculating moisture, so a very dry fine fuel
(high FFMC with high DMC) or a wet duff (low DMC) still gives a moisture outside the FOFEM 6.9.4 limits. These
scenarios keep their fire behaviour and mortality, are left out of emissions with a warning, and do not disturb the
valid scenarios of the same plot. Open fuels take their duff moisture from FuelAnalyst's separate weather-DMC
fallback (DMC bounded to 10-200), not from ConPyro's forest bounds.

ConPyro runs once for the module; each backend then runs run_conpyro() on its results with mortality and emissions.
The official FOFEM 6.9.4 batch run is opt-in and Windows-only (FUEL_ANALYST_RUN_FOFEM694_TESTS=1).
"""
import copy
import importlib
import logging
import os
import sys

import numpy as np
import pandas as pd
import pytest

from real_conpyro_fixtures import ROW, make_params

_RUN_FOFEM694 = sys.platform == 'win32' and os.environ.get('FUEL_ANALYST_RUN_FOFEM694_TESTS') == '1'
_MOISTURE_CODES = {'fofem_duff_moisture_invalid', 'fofem_10h_moisture_invalid', 'fofem_1000h_moisture_invalid'}

# Consumption inputs of example plot P15 (examples/results/tutorial/fuel_analyst/fofem_consume_si_df.csv)
_CONSUME = {
    'Litter': 0.325976, 'wfl1Hour': 0.012943, 'wfl10Hour': 0.065039, 'wfl10HourMoisture': 6, 'wfl100Hour': 0.239036,
    'wfl3_6S': 0.432724, 'wfl6_9S': 1.262103, 'wfl9_20S': 0.833894, 'wfl20plusS': 0.0, 'wfl3_6R': 0.356954,
    'wfl6_9R': 0.384206, 'wfl9_20R': 0.0, 'wfl20plusR': 0.0, 'wfl1000HourMoisture': 10, 'Duff': 2.859296,
    'DuffMoisture': 20, 'DuffDepth': 3.75, 'Herbaceous': 0.116992, 'Shrub': 0.003601, 'CrownFoliage': 1.049413,
    'CrownBranch': 1.949545, 'PercentCrownBurned': 0, 'Region': 'InteriorWest', 'CoverGroup': 'GrassGroup',
    'Season': 'Summer', 'FuelCategory': 'Natural', 'SoilFamily': None, 'SoilMoisture': 5, 'LitterLoad_ConsumEq1': -1,
    'PctDuff_ConsumEq2': -1, 'DuffDepth_ConsumEq3': -1, 'MSE_ConsumEq4': -1, 'Herb_ConsumEq5': -1,
    'Shrub_ConsumEq6': -1, 'remove_hereafter': None, 'fuel_bed_depth_m': 0.1,
}
# Two live trees of example plot P15 (examples/results/tutorial/fuel_analyst/master_tree_df.csv)
_TREES = [
    {'status': 'L', 'spp': 'FDI', 'spp_fofem': 'PSME', 'decay_cnfr': 1.0, 'decay_brdlf': 1.0, 'crown_class': 'CD',
     'dens_live_ha': 25.0, 'dens_ha': 25.0, 'dbh': 33.6, 'ba_live_ha': 2.216708, 'ba_ha': 2.216708, 'ht': 26.6,
     'crown_depth': 17.4, 'bark_thick': 2.1168},
    {'status': 'L', 'spp': 'FDI', 'spp_fofem': 'PSME', 'decay_cnfr': 1.0, 'decay_brdlf': 1.0, 'crown_class': 'CD',
     'dens_live_ha': 25.0, 'dens_ha': 25.0, 'dbh': 28.8, 'ba_live_ha': 1.628602, 'ba_ha': 1.628602, 'ht': 21.9,
     'crown_depth': 14.9, 'bark_thick': 1.8144},
]
# Scenario: (plot, weather changes, FOFEM moisture issue or None)
_SCENARIOS = {
    'forest-valid': ('forest', {}, None),
    'forest-dry-fines': ('forest', {'ffmc': 99.5, 'dmc': 300.}, 'fofem_10h_moisture_invalid'),
    'forest-wet-duff': ('forest', {'dmc': 2.}, 'fofem_duff_moisture_invalid'),
    'forest-high-dmc': ('forest', {'dmc': 300.}, None),
    'forest-high-dc': ('forest', {'dc': 2000.}, 'fofem_1000h_moisture_invalid'),
    'grass-valid': ('grass', {}, None),
    'grass-dry-fines': ('grass', {'ffmc': 99.}, 'fofem_10h_moisture_invalid'),
    'grass-wet-duff': ('grass', {'dmc': 2.}, 'fofem_duff_moisture_invalid'),
    'grass-high-dmc': ('grass', {'dmc': 300.}, None),
    'clean-valid': ('clean', {}, None),
}
_EXCLUDED = [name for name, (_, _, issue) in _SCENARIOS.items() if issue]
_VALID = [name for name, (_, _, issue) in _SCENARIOS.items() if not issue]


def _mc_dmc(dmc: float) -> float:
    """
    Convert DMC to duff moisture with the equation shared by ConPyro and FuelAnalyst.

    :param dmc: Duff moisture code.
    :return: Duff moisture content (%).
    """
    return 20 + np.exp((244.72 - dmc) / 43.43)


def _scenario_row(index: int, name: str) -> dict:
    """
    Build one ConPyro input row of plot P15 weather, as forest or as an open grass fuel.

    :param index: Scenario position, which sets a distinct weather date.
    :param name: Scenario name from _SCENARIOS.
    :return: ConPyro input row.
    """
    plot, changes, _ = _SCENARIOS[name]
    row = dict(ROW, unique_id=plot, scenario=name, wx_date=20240609 + index, sros_model=13,
               surface_fuel_type='forest')
    if plot == 'grass':
        row.update(surface_fuel_type='grass_herbs', stand_type=10, sros_model=31, slope=0., canopy_cover=0.,
                   ht_ovrstry_live=0., cbh_ovrstry=0., fsg=0., cbd_ovrstry=0., cfl_ovrstry=0.,
                   herbaceous_fuel_load=0.2, grass_fuel_load=0.05, shrub_fuel_load=0.)
    row.update(changes)
    return row


@pytest.fixture
def real_pyfofem(monkeypatch):
    """
    Provide the installed pyfofem engine for this test, even when another test left a stub in sys.modules.

    :param monkeypatch: pytest monkeypatch fixture; restores sys.modules afterwards.
    :return: The pyfofem.pyfofem module of the installed distribution.
    """
    if getattr(sys.modules.get('pyfofem'), '__file__', None) is None:
        monkeypatch.delitem(sys.modules, 'pyfofem', raising=False)
        monkeypatch.delitem(sys.modules, 'pyfofem.pyfofem', raising=False)
    package = pytest.importorskip('pyfofem', reason='pyfofem (the fofem extra) is not installed')
    engine = importlib.import_module('pyfofem.pyfofem')
    monkeypatch.setitem(sys.modules, 'pyfofem', package)
    monkeypatch.setattr(package, 'pyfofem', engine)
    # An earlier test may have imported the pyfofem adapter while a stub engine was installed.
    monkeypatch.setattr(importlib.import_module('fuel_analyst.components.fofem_emissions'), 'fofem', engine)
    return engine


@pytest.fixture(scope='module')
def conpyro_run(tmp_path_factory):
    """
    Run the real vendored ConPyro once on all scenarios.

    :param tmp_path_factory: pytest temporary directory factory.
    :return: Tuple of the ConPyro input frame, the ConPyro results path, and the run directory.
    """
    module = importlib.import_module('fuel_analyst.fire_models')
    root = tmp_path_factory.mktemp('conpyro_04')
    inputs = pd.DataFrame([_scenario_row(i, name) for i, name in enumerate(_SCENARIOS)])
    source = root / 'conpyro_input.csv'
    inputs.to_csv(source, index=False)
    settings = make_params(module, sros_model='use_csv', terrain_wind=False, terrain_ffmc=False)
    with pytest.MonkeyPatch.context() as patch:
        # Same guard as real_conpyro_fixtures.run_conpyro_module: use the real flame_components.
        if getattr(sys.modules.get('flame_components'), '__file__', None) is None:
            patch.delitem(sys.modules, 'flame_components', raising=False)
        patch.setattr(module, 'fc', importlib.import_module('flame_components'))
        module.run_conpyro(str(root / 'conpyro'), str(source), fire_modelling_params=settings)
    return inputs, root / 'conpyro' / 'fire_behavior' / 'conpyro_results.csv', root


def _run_effects(module, conpyro_run, tmp_path, backend):
    """
    Run FOFEM mortality and emissions with run_conpyro() on the ConPyro results.

    :param module: fuel_analyst.fire_models.
    :param conpyro_run: Output of the conpyro_run fixture.
    :param tmp_path: Test directory.
    :param backend: Emissions backend, 'pyfofem' or 'fof_gui'.
    :return: Final results indexed by scenario name.
    """
    _, results_path, _ = conpyro_run
    trees = tmp_path / 'master_tree_df.csv'
    pd.DataFrame([dict(tree, unique_id=plot) for plot in ('forest', 'clean') for tree in _TREES]).to_csv(
        trees, index=False)
    consumption = tmp_path / module.fofem_units.consume_filename('SI')
    pd.DataFrame([dict(_CONSUME, **{'#PlotId': plot}) for plot in ('forest', 'grass', 'clean')]).to_csv(
        consumption, index=False)
    settings = make_params(module)
    settings['conpyro']['run_model'] = False
    settings['fofem_mortality']['run_model'] = True
    settings['fofem_emissions'].update(run_model=True, model_select=backend, emissions_units='SI')
    module.run_conpyro(str(tmp_path / 'out'), str(results_path), in_tree_csv_path=str(trees),
                       in_fofem_consume_csv_path=str(consumption), fire_modelling_params=settings)
    return pd.read_csv(tmp_path / 'out' / 'conpyro_mortality_emissions_results.csv').set_index('scenario')


def _assert_moisture_warnings(caplog):
    """
    Check one FOFEM moisture warning per affected plot and cause, and none for the clean plot.

    :param caplog: pytest log capture.
    :return: None.
    """
    warnings = {(r.unique_id, r.issue_code) for r in caplog.records
                if getattr(r, 'issue_code', None) in _MOISTURE_CODES}
    assert warnings == {(_SCENARIOS[name][0], _SCENARIOS[name][2]) for name in _EXCLUDED}
    assert all(r.levelno == logging.WARNING for r in caplog.records
               if getattr(r, 'issue_code', None) in _MOISTURE_CODES)


def _assert_fire_behaviour_unchanged(result, conpyro_run):
    """
    Check that fire effects keep ConPyro's moisture, weather, and fire behaviour unclamped for every scenario.

    :param result: Final results indexed by scenario name.
    :param conpyro_run: Output of the conpyro_run fixture.
    :return: None.
    """
    _, results_path, _ = conpyro_run
    fire = pd.read_csv(results_path).set_index('scenario')
    assert sorted(result.index) == sorted(_SCENARIOS)
    columns = ['ffmc', 'dmc', 'dc', 'mc_sa', 'mc_dmc', 'hfi', 'fsg', 'fire_type', 'flame_depth_m']
    pd.testing.assert_frame_equal(result.loc[fire.index, columns], fire[columns], check_dtype=False)


def test_conpyro_moisture_outside_fofem_limits_is_physical_and_unclamped(conpyro_run):
    inputs, results_path, _ = conpyro_run
    fire = pd.read_csv(results_path).set_index('scenario')
    given = inputs.set_index('scenario')

    # The weather columns keep the supplied values; ConPyro bounds forest weather only inside its own calculation.
    for column in ('ffmc', 'dmc', 'dc'):
        assert fire[column].tolist() == pytest.approx(given.loc[fire.index, column].tolist())
    assert (fire['fire_type'] > 0).all() and (fire['hfi'] > 0).all()
    # Forest duff moisture comes from ConPyro's DMC bounds of 5-250; open fuels use FuelAnalyst's 10-200 fallback.
    expected_duff = {
        'forest-valid': _mc_dmc(ROW['dmc']), 'forest-wet-duff': _mc_dmc(5.), 'forest-high-dmc': _mc_dmc(250.),
        'forest-dry-fines': _mc_dmc(250.), 'grass-valid': _mc_dmc(ROW['dmc']), 'grass-wet-duff': _mc_dmc(10.),
        'grass-high-dmc': _mc_dmc(200.),
    }
    assert fire.loc[list(expected_duff), 'mc_dmc'].tolist() == pytest.approx(list(expected_duff.values()))
    # FFMC 99.5 with DMC 300 equals the bounded FFMC 99 with DMC 250 (ConPyro's own bounds)
    # and stays a physical moisture, outside the FOFEM 10-hour limit but not clamped up to it.
    assert 1 < fire.loc['forest-dry-fines', 'mc_sa'] < 3
    assert 1 < fire.loc['grass-dry-fines', 'mc_sa'] < 3
    assert fire.loc['forest-wet-duff', 'mc_dmc'] > 197.2 and fire.loc['grass-wet-duff', 'mc_dmc'] > 197.2
    assert fire.loc[_VALID, 'mc_sa'].between(3, 298).all()
    assert fire.loc[_VALID, 'mc_dmc'].between(10, 197.2, inclusive='left').all()


def test_pyfofem_backend_excludes_invalid_moisture_and_keeps_valid_neighbours(
        conpyro_run, real_pyfofem, tmp_path, monkeypatch, caplog):
    module = importlib.import_module('fuel_analyst.fire_models')
    engine = real_pyfofem
    mortality_calls, emissions_calls = [], []
    real_mortality, real_emissions = engine.run_fofem_mortality, engine.run_fofem_emissions

    def record_mortality(**kwargs):
        mortality_calls.append(copy.deepcopy({k: v for k, v in kwargs['params'].items() if k != 'tree_code_dict'}))
        return real_mortality(**kwargs)

    def record_emissions(**kwargs):
        emissions_calls.append(kwargs)
        return real_emissions(**kwargs)

    monkeypatch.setattr(engine, 'run_fofem_mortality', record_mortality)
    monkeypatch.setattr(engine, 'run_fofem_emissions', record_emissions)
    caplog.set_level(logging.WARNING)

    result = _run_effects(module, conpyro_run, tmp_path, 'pyfofem')

    _assert_moisture_warnings(caplog)
    _assert_fire_behaviour_unchanged(result, conpyro_run)
    # Emissions received only the valid scenarios, with ConPyro's moisture unchanged and within the FOFEM limits.
    assert len(emissions_calls) == 1
    sent = emissions_calls[0]
    assert len(sent['duff_moist']) == len(_VALID)
    assert sorted(sent['dw10_moist']) == pytest.approx(sorted(result.loc[_VALID, 'mc_sa']))
    assert sorted(sent['duff_moist']) == pytest.approx(sorted(result.loc[_VALID, 'mc_dmc']))
    assert ((sent['duff_moist'] >= 10) & (sent['duff_moist'] < 197.2)).all()
    assert ((sent['dw10_moist'] >= 3) & (sent['dw10_moist'] <= 298)).all()
    assert ((sent['dw1000_moist'] >= 1) & (sent['dw1000_moist'] <= 300)).all()
    assert np.isfinite(sent['hfi']).all() and (sent['hfi'] > 0).all()
    # Valid scenarios have emissions; excluded scenarios have none, and their fire rows are kept.
    assert result.loc[_VALID, 'DuffMoisture'].notna().all()
    assert result.loc[_EXCLUDED, ['DuffMoisture', 'wfl10HourMoisture', 'wfl1000HourMoisture']].isna().all().all()
    emission_columns = [c for c in result if c.startswith(('CO2', 'PM2', 'CO_'))]
    assert emission_columns
    assert result.loc[_VALID, emission_columns].notna().any(axis=1).all()
    assert result.loc[_EXCLUDED, emission_columns].isna().all().all()
    # Mortality does not use FOFEM moisture: every forest scenario is modelled from physical fire inputs.
    assert len(mortality_calls) == 1
    params = mortality_calls[0]
    for name in ('fire_intensity', 'instand_ws', 'amb_t'):
        assert np.isfinite(params[name].astype(float)).all()
    assert (params['fire_intensity'] > 0).all() and (params['instand_ws'] >= 0).all()
    forest = [name for name in _SCENARIOS if _SCENARIOS[name][0] in ('forest', 'clean')]
    assert result.loc[forest, 'prop_dead_ba_crnsch'].notna().all()
    assert set(params['fire_intensity']) == set(result.loc[forest, 'hfi'])


def test_gui_backend_dispatches_only_valid_moisture(conpyro_run, real_pyfofem, tmp_path, monkeypatch, caplog):
    # The real pyfofem engine still models mortality; only the batch worker is recorded.
    module = importlib.import_module('fuel_analyst.fire_models')
    emissions = importlib.import_module('fuel_analyst.components.fofem_gui_emissions')
    dispatched = []

    def record_worker(row, out_dir, consume_model, emissions_units, fofem_dir):
        dispatched.append(row)
        return {'test_emissions': row['DuffMoisture']}

    monkeypatch.setattr(emissions, '_get_fofem_dir', lambda: str(tmp_path))
    monkeypatch.setattr(emissions, '_model_emissions', record_worker)
    caplog.set_level(logging.WARNING)

    result = _run_effects(module, conpyro_run, tmp_path, 'fof_gui')

    _assert_moisture_warnings(caplog)
    _assert_fire_behaviour_unchanged(result, conpyro_run)
    sent = pd.DataFrame(dispatched)
    assert len(sent) == len(_VALID)
    assert sorted(sent['wfl10HourMoisture']) == pytest.approx(sorted(result.loc[_VALID, 'mc_sa']))
    assert sorted(sent['DuffMoisture']) == pytest.approx(sorted(result.loc[_VALID, 'mc_dmc']))
    assert sent['wfl1000HourMoisture'].between(1, 300).all()
    assert result.loc[_VALID, 'test_emissions'].tolist() == pytest.approx(result.loc[_VALID, 'mc_dmc'].tolist())
    assert result.loc[_EXCLUDED, 'test_emissions'].isna().all()


@pytest.mark.windows_fofem694
@pytest.mark.skipif(not _RUN_FOFEM694, reason='opt-in Windows-only test: set FUEL_ANALYST_RUN_FOFEM694_TESTS=1 '
                                              'on Windows to run the official FOFEM 6.9.4 batch runtime')
def test_official_fofem694_backend_excludes_invalid_moisture(conpyro_run, real_pyfofem, tmp_path, caplog):
    module = importlib.import_module('fuel_analyst.fire_models')
    emissions = importlib.import_module('fuel_analyst.components.fofem_gui_emissions')
    try:
        emissions._get_fofem_dir()
    except (FileNotFoundError, OSError) as error:
        pytest.skip(f'FOFEM 6.9.4 batch runtime unavailable: {error}')
    caplog.set_level(logging.WARNING)

    result = _run_effects(module, conpyro_run, tmp_path, 'fof_gui')

    _assert_moisture_warnings(caplog)
    _assert_fire_behaviour_unchanged(result, conpyro_run)
    assert 'fofem_gui_error' not in result or result.loc[_VALID, 'fofem_gui_error'].isna().all()
    loads = [c for c in result if c.startswith('LitPre')]
    assert loads
    assert result.loc[_VALID, loads].notna().all().all()
    assert result.loc[_EXCLUDED, loads].isna().all().all()
