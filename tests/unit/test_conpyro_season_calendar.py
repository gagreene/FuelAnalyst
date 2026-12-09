"""The ConPyro moisture-season calendar, its merged-weather column, and its use by run_conpyro().

The ConPyro calendar (Sp, Sp-Su, Su, F with inclusive cutoffs 531, 615, 831, 1231) is independent of the
three-season calendar that merge_weather_data() uses for FBP fuel-type refinement (summer from 615 and fall from 915 by
default).
"""
import importlib.util
import logging
import os

import numpy as np
import pandas as pd
import pytest

from fuel_analyst.components import season_calendar
from fuel_analyst.tools.merge_wx_data import _add_conpyro_season_column, merge_weather_data

from real_conpyro_fixtures import ROW, make_params, run_conpyro_module  # noqa: F401

# (weather date, ConPyro season, FBP season at the default 615/915 starts); boundary table of the ConPyro plan:
# 31 May / 1 June, 15 / 16 June, 31 August / 1 September, the FBP fall start, year end, and a leap day.
_BOUNDARIES = [
    (20240101, 'Sp', 'Spring'),
    (20240229, 'Sp', 'Spring'),
    (20240531, 'Sp', 'Spring'),
    (20240601, 'Sp-Su', 'Spring'),
    (20240614, 'Sp-Su', 'Spring'),
    (20240615, 'Sp-Su', 'Summer'),
    (20240616, 'Su', 'Summer'),
    (20240831, 'Su', 'Summer'),
    (20240901, 'F', 'Summer'),
    (20240914, 'F', 'Summer'),
    (20240915, 'F', 'Fall'),
    (20241231, 'F', 'Fall'),
]
_CLONE_MOISTURE_EQS = os.path.join(
    os.path.expanduser('~'), 'PycharmProjects', 'conpyro', 'src', 'conpyro', 'components', 'equations', 'moisture_eqs.py')
_CALENDAR_DICT = {1: 531, 2: 615, 3: 831, 4: 1231}
_LABELS = {1: 'Sp', 2: 'Sp-Su', 3: 'Su', 4: 'F'}


def _load_clone_calc_season():
    """Load calc_season from the sibling ConPyro clone without importing the clone's package."""
    if not os.path.isfile(_CLONE_MOISTURE_EQS):
        pytest.skip('ConPyro clone not found next to this repository')
    spec = importlib.util.spec_from_file_location('_clone_moisture_eqs', _CLONE_MOISTURE_EQS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.calc_season


def _plot_weather_files(tmp_path, dates, fuel_type='O1b M1 M3 D1'):
    """Write one plot per weather date (keyed by unique_id), returning the plot, weather, and output paths."""
    ids = [f'p{i}' for i in range(len(dates))]
    plot_path, wx_path, out_path = tmp_path / 'plots.csv', tmp_path / 'wx.csv', tmp_path / 'out.csv'
    pd.DataFrame({'unique_id': ids, 'fbp_fuel_type': [fuel_type] * len(dates)}).to_csv(plot_path, index=False)
    pd.DataFrame({'unique_id': ids, 'wx_date': dates, 'fwi': 10}).to_csv(wx_path, index=False)
    return str(plot_path), str(wx_path), str(out_path)


@pytest.mark.parametrize(('wx_date', 'conpyro', 'fbp'), _BOUNDARIES)
def test_calendar_boundaries(wx_date, conpyro, fbp):
    month_day = int(str(wx_date)[4:])
    assert season_calendar.calc_conpyro_season(month_day) == conpyro


def test_calendar_returns_missing_for_invalid_month_day():
    result = season_calendar.calc_conpyro_season(pd.Series([np.nan, 1301, 0, 531]))
    assert result.isna().tolist() == [True, True, True, False]
    assert result.iloc[3] == 'Sp'


def test_calendar_matches_the_conpyro_clone_algorithm_on_every_day():
    calc_season = _load_clone_calc_season()
    reference = np.zeros(1, dtype=np.int8)
    for month_day in pd.date_range('2024-01-01', '2024-12-31').strftime('%m%d').astype(int):
        expected = _LABELS[int(calc_season(reference, int(month_day), _CALENDAR_DICT)[0])]
        assert season_calendar.calc_conpyro_season(int(month_day)) == expected, month_day


def test_calendar_matches_vendored_conpyro_once_revendored():
    from fuel_analyst._vendor.conpyro import conpyro
    vendored = conpyro.ConPyro().season_cutoff_dates_dict
    if vendored != _CALENDAR_DICT:
        pytest.skip(f'Vendored ConPyro still has the previous calendar {vendored}; re-vendor the ConPyro release')
    assert vendored == _CALENDAR_DICT


def test_parse_month_day_accepts_numbers_text_and_iso_and_rejects_impossible_dates():
    dates = pd.Series([20240229, '20240831', 20240831.0, '2024-08-31', '20230229', 'abc', None, 2024083])
    expected = [229, 831, 831, 831, np.nan, np.nan, np.nan, np.nan]
    assert season_calendar.parse_month_day(dates).tolist() == pytest.approx(expected, nan_ok=True)


def test_merge_writes_conpyro_season_beside_the_fbp_calendar(tmp_path):
    dates = [d for d, _, _ in _BOUNDARIES]
    plot_path, wx_path, out_path = _plot_weather_files(tmp_path, dates)
    merge_weather_data(
        plot_path, 'unique_id', wx_path, 'unique_id', ['wx_date', 'fwi'], out_path,
        add_season=True, refine_fbp_seasonally=True, summer_start=615, fall_start=915,
    )
    result = pd.read_csv(out_path)
    assert result['conpyro_season'].tolist() == [c for _, c, _ in _BOUNDARIES]
    assert result['season'].tolist() == [f for _, _, f in _BOUNDARIES]
    columns = result.columns.tolist()
    assert columns.index('conpyro_season') == columns.index('season') + 1 == columns.index('wx_date') + 2
    # FBP refinement still follows the FBP calendar (O1a in Spring; M1/M3/D1 become M2/M4/D2 in Summer only)
    expected = {'Spring': 'O1a M1 M3 D1', 'Summer': 'O1b M2 M4 D2', 'Fall': 'O1b M1 M3 D1'}
    assert result['fbp_fuel_type'].tolist() == [expected[f] for _, _, f in _BOUNDARIES]


def test_merge_custom_fbp_starts_do_not_change_the_conpyro_calendar(tmp_path):
    plot_path, wx_path, out_path = _plot_weather_files(tmp_path, [20240701, 20240901])
    merge_weather_data(
        plot_path, 'unique_id', wx_path, 'unique_id', ['wx_date', 'fwi'], out_path,
        add_season=True, refine_fbp_seasonally=True, summer_start=701, fall_start=801,
    )
    result = pd.read_csv(out_path)
    assert result['season'].tolist() == ['Summer', 'Fall']
    assert result['conpyro_season'].tolist() == ['Su', 'F']


def test_merge_omits_conpyro_season_when_season_output_is_disabled(tmp_path):
    plot_path, wx_path, out_path = _plot_weather_files(tmp_path, [20240701])
    merge_weather_data(
        plot_path, 'unique_id', wx_path, 'unique_id', ['wx_date', 'fwi'], out_path,
        add_season=False, refine_fbp_seasonally=True,
    )
    result = pd.read_csv(out_path)
    assert 'season' not in result.columns and 'conpyro_season' not in result.columns


def test_conpyro_season_column_is_blank_and_logged_for_an_invalid_date(caplog):
    df = pd.DataFrame({'unique_id': ['a', 'b'], 'wx_date': [20230229, 20240601], 'season': ['x', 'y']})
    with caplog.at_level(logging.WARNING):
        result = _add_conpyro_season_column(df, 'unique_id')
    assert result['conpyro_season'].isna().tolist() == [True, False]
    assert result['conpyro_season'].iloc[1] == 'Sp-Su'
    assert [r.unique_id for r in caplog.records if r.issue_code == 'conpyro_season_invalid_wx_date'] == ['a']


def test_conpyro_season_column_is_noop_without_weather_date():
    df = pd.DataFrame({'value': [1]})
    assert _add_conpyro_season_column(df.copy()).equals(df)


def test_resolve_csv_seasons_prefers_dedicated_then_canonical_then_date():
    df = pd.DataFrame({
        'wx_date': [20240601, 20240601, 20240901, 20240901, 20240614],
        'season': ['Fall', 'Su', 'Summer', 'Spring', None],
        'conpyro_season': ['Sp', None, None, None, None],
    })
    labels, reasons = season_calendar.resolve_csv_seasons(df)
    # dedicated column wins; a canonical legacy label is kept; ambiguous or blank labels follow the date
    assert labels.tolist() == ['Sp', 'Su', 'F', 'F', 'Sp-Su']
    assert reasons.eq('').all()


def test_resolve_csv_seasons_accepts_the_alias_and_case_variants():
    df = pd.DataFrame({'conpyro_season': ['T', ' su ', 'SP-SU', 'f'], 'wx_date': [np.nan] * 4})
    assert season_calendar.resolve_csv_seasons(df)[0].tolist() == ['Sp-Su', 'Su', 'Sp-Su', 'F']


def test_resolve_csv_seasons_flags_unusable_rows_without_guessing():
    df = pd.DataFrame({
        'wx_date': [20230229, 'bad', 20240601, 20240601],
        'season': ['Summer', None, 'Fall/Winter', 'Su'],
        'conpyro_season': [None, None, 'Spring', None],
    })
    labels, reasons = season_calendar.resolve_csv_seasons(df)
    assert labels.isna().tolist() == [True, True, True, False]
    assert 'not a valid YYYYMMDD date' in reasons.iloc[0] and "'Summer'" in reasons.iloc[0]
    assert 'blank' in reasons.iloc[1]
    assert "conpyro_season value 'Spring'" in reasons.iloc[2]
    assert reasons.iloc[3] == ''


def test_resolve_csv_seasons_uses_a_supplied_date_for_every_row():
    df = pd.DataFrame({'season': ['Spring', 'Summer']})
    assert season_calendar.resolve_csv_seasons(df, 20240901)[0].tolist() == ['F', 'F']


def _fire_input(tmp_path, dates, **columns):
    """Write the real row once per weather date, with extra season columns, and return the CSV path."""
    frame = pd.DataFrame([dict(ROW, wx_date=d) for d in dates]).drop(columns=['season'])
    for name, values in columns.items():
        frame[name] = values
    path = tmp_path / 'fire_input.csv'
    frame.to_csv(path, index=False)
    return str(path)


def _run_season(module, tmp_path, name, source, season):
    settings = make_params(module)
    settings['conpyro']['input_params']['season'] = season
    settings['conpyro']['input_params']['model_terrain_effects_on_ffmc'] = False
    out_dir = tmp_path / name
    module.run_conpyro(str(out_dir), source, fire_modelling_params=settings)
    return pd.read_csv(out_dir / 'fire_behavior' / 'conpyro_results.csv').sort_values('wx_date').reset_index(drop=True)


def test_run_conpyro_use_csv_matches_date_derived_seasons_for_every_input_form(run_conpyro_module, tmp_path):
    dates = [d for d, _, _ in _BOUNDARIES if d != 20240229]
    conpyro = [c for d, c, _ in _BOUNDARIES if d != 20240229]
    fbp = [f for d, _, f in _BOUNDARIES if d != 20240229]
    derived = _run_season(run_conpyro_module, tmp_path, 'derived', _fire_input(tmp_path, dates), None)
    variants = {
        # dedicated column, with the FBP label beside it for readback
        'dedicated': _fire_input(tmp_path, dates, conpyro_season=conpyro, season=fbp),
        # older prepared CSV: only the three-season FBP label, which is ambiguous, so the date decides
        'older': _fire_input(tmp_path, dates, season=fbp),
        # legacy CSV with explicit canonical Python labels
        'canonical': _fire_input(tmp_path, dates, season=conpyro),
    }
    # the moisture season matters on both sides of the boundaries tested here
    assert derived['mc_sa'].nunique() > 1
    for name, source in variants.items():
        result = _run_season(run_conpyro_module, tmp_path, name, source, 'use_csv')
        for column in ('mc_sa', 'hros', 'hfi', 'fire_type'):
            np.testing.assert_allclose(result[column], derived[column], rtol=1e-12, err_msg=f'{name} {column}')


def test_run_conpyro_one_september_is_fall_not_summer(run_conpyro_module, tmp_path):
    result = _run_season(run_conpyro_module, tmp_path, 'sept', _fire_input(tmp_path, [20240831, 20240901]), None)
    fall = _run_season(
        run_conpyro_module, tmp_path, 'fall', _fire_input(tmp_path, [20240831, 20240901]), 'F')
    summer = _run_season(
        run_conpyro_module, tmp_path, 'summer', _fire_input(tmp_path, [20240831, 20240901]), 'Su')
    assert result['mc_sa'].iloc[0] == pytest.approx(summer['mc_sa'].iloc[0])
    assert result['mc_sa'].iloc[1] == pytest.approx(fall['mc_sa'].iloc[1])
    assert fall['mc_sa'].iloc[1] != pytest.approx(summer['mc_sa'].iloc[1])


def test_run_conpyro_use_csv_logs_an_unusable_season_row_and_continues(run_conpyro_module, tmp_path, caplog):
    dates = [20240601, 20240602]
    source = _fire_input(tmp_path, dates, season=['Fall/Winter', 'Su'], conpyro_season=['Zz', None],
                         unique_id=['bad_row', 'good_row'])
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.fire_models'):
        result = _run_season(run_conpyro_module, tmp_path, 'bad', source, 'use_csv')
    messages = [r for r in caplog.records if getattr(r, 'issue_code', None) == 'conpyro_season_unresolved']
    assert [r.unique_id for r in messages] == ['bad_row']
    assert "conpyro_season value 'Zz'" in messages[0].getMessage()
    assert len(result) == 2 and result['hros'].notna().all()


def test_run_conpyro_use_csv_requires_a_season_column(run_conpyro_module, tmp_path):
    source = _fire_input(tmp_path, [20240601])
    with pytest.raises(ValueError, match="'season'"):
        _run_season(run_conpyro_module, tmp_path, 'missing', source, 'use_csv')
