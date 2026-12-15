"""The crown fire occurrence threshold, the ladder inputs, and the crowning diagnostics of run_conpyro().

The ConPyro release that accepts cf_thresh and returns the crowning diagnostics (crowning_fsg, crowning_sfc_raw,
crowning_sfc) is not vendored yet. The wrapper tests use a stub ConPyro or the vendored copy and pass with either
release; the tests marked by requires_crowning_api run the real ConPyro and are skipped until it is vendored.
run_conpyro is imported lazily (see real_conpyro_fixtures.py).
"""
import copy
import inspect
import logging
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from fuel_analyst.components._default_configs import default_fire_modelling_dict
from fuel_analyst._vendor.conpyro import conpyro as vendored_conpyro
from real_conpyro_fixtures import ROW, make_params, run_conpyro_module  # noqa: F401  (the fixture is used by name)

CROWNING_DIAGNOSTICS = ['crowning_fsg', 'crowning_sfc_raw', 'crowning_sfc']
LADDER_COHORT_OUTPUTS = ['fsg_live_ladder', 'sfc_live_ladder', 'fsg_dead_ladder', 'sfc_dead_ladder']
_HAS_CROWNING_API = 'cf_thresh' in inspect.signature(vendored_conpyro.ConPyro.initialize).parameters
requires_crowning_api = pytest.mark.skipif(
    not _HAS_CROWNING_API, reason='the vendored ConPyro predates cf_thresh and the crowning diagnostics',
)
# Ladder cases of one mixed batch: (unique_id, cfl_midstry, ht_midstry_live, cbh_midstry, dead_branch_fl, ht_dead)
_LADDER_CASES = [
    ('known_zero', 0.0, np.nan, np.nan, 0.0, np.nan),
    ('valid_live', 0.3, 3.0, 1.0, 0.0, np.nan),
    ('valid_snag', 0.0, np.nan, np.nan, 0.5, 4.0),
    ('positive_load_blank_geometry', 0.3, np.nan, 1.0, 0.0, np.nan),
    ('unknown_load', np.nan, 3.0, 1.0, 0.0, np.nan),
]


def _ladder_frame() -> pd.DataFrame:
    """
    Build one weather scenario per ladder case of _LADDER_CASES, all on the same date.

    :return: ConPyro input rows copied from ROW with the case's ladder inputs and a strong wind.
    """
    rows = []
    for unique_id, live_load, live_ht, live_cbh, dead_load, dead_ht in _LADDER_CASES:
        rows.append(dict(
            ROW, unique_id=unique_id, plot_id=unique_id, ws=25.0, cfl_midstry=live_load, ht_midstry_live=live_ht,
            cbh_midstry=live_cbh, dead_branch_fl_midstry=dead_load, ht_midstry_dead=dead_ht,
        ))
    return pd.DataFrame(rows)


def _run(module, tmp_path, frame: pd.DataFrame, **input_params) -> pd.DataFrame:
    """
    Run run_conpyro() on a frame with only ConPyro enabled.

    :param module: fuel_analyst.fire_models with the real flame_components.
    :param tmp_path: Folder for the input CSV and the outputs.
    :param frame: ConPyro input rows.
    :param input_params: ConPyro input settings to change.
    :return: conpyro_results.csv contents indexed by unique_id. Writes the input and outputs under tmp_path.
    """
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = tmp_path / 'conpyro_input.csv'
    frame.to_csv(source, index=False)
    params = make_params(module)
    params['conpyro']['input_params'].update(input_params)
    params['conpyro']['output_params']['out_request'] = (
        params['conpyro']['output_params']['out_request'] + CROWNING_DIAGNOSTICS + LADDER_COHORT_OUTPUTS
    )
    module.run_conpyro(out_dir=str(tmp_path / 'out'), in_conpyro_csv_path=str(source), fire_modelling_params=params)
    return pd.read_csv(tmp_path / 'out' / 'fire_behavior' / 'conpyro_results.csv').set_index('unique_id')


def _stub_conpyro(captured: dict, accepts_threshold: bool) -> SimpleNamespace:
    """
    Build a stand-in for the vendored conpyro module that records the initialize() keywords.

    :param captured: Dictionary that receives the keywords of every initialize() call.
    :param accepts_threshold: Whether the stub's initialize() declares cf_thresh.
    :return: Namespace with a ConPyro class; return_params() gives each scenario's row position for 'fsg' and a
        scalar NaN for any other name.
    """
    class Stub:
        """ConPyro stand-in."""

        def __init__(self):
            """
            Create the stand-in.

            :return: None.
            """
            self.rows = 0

        def _record(self, **kwargs):
            """
            Record initialize() keywords.

            :param kwargs: Keywords passed by the wrapper.
            :return: None.
            """
            captured.update(kwargs)
            self.rows = len(kwargs['ws'])

        def return_params(self, out_request):
            """
            Return one output per requested name.

            :param out_request: Requested names.
            :return: Row positions for 'fsg', a scalar NaN for other names.
            """
            return [np.arange(self.rows, dtype=float) if name == 'fsg' else np.nan for name in out_request]

        def run_conpyro(self):
            """
            Do nothing.

            :return: None.
            """

    if accepts_threshold:
        def initialize(self, *, cf_thresh=0.5, **kwargs):
            """
            Record the keywords, including cf_thresh.

            :param cf_thresh: Crown fire occurrence threshold.
            :param kwargs: Other keywords.
            :return: None.
            """
            self._record(cf_thresh=cf_thresh, **kwargs)
    else:
        def initialize(self, **kwargs):
            """
            Record the keywords.

            :param kwargs: Keywords.
            :return: None.
            """
            self._record(**kwargs)
    Stub.initialize = initialize
    return SimpleNamespace(ConPyro=Stub)


def test_defaults_turn_smoothing_and_ladders_off_with_threshold_half():
    """The 0.6.0 defaults match the R reference configuration."""
    params = default_fire_modelling_dict['conpyro']['input_params']
    assert params['smooth_ros'] is False
    assert params['process_ladder'] is False
    assert params['cf_thresh'] == 0.5


@pytest.mark.parametrize('setting, expected', [(None, 0.5), (0.35, 0.35), (1, 1.0)])
def test_scalar_threshold_and_old_dictionaries(run_conpyro_module, setting, expected):
    """A dictionary written before cf_thresh existed, or None, means 0.5."""
    frame = pd.DataFrame({'cf_thresh': [0.1, 0.2]})
    assert run_conpyro_module._get_cf_thresh(frame, {}) == 0.5
    assert run_conpyro_module._get_cf_thresh(frame, {'cf_thresh': setting}) == expected


def test_csv_threshold_is_aligned_row_by_row_and_keeps_blank_cells(run_conpyro_module):
    """'use_csv' gives each row its own value; a blank cell stays NaN for ConPyro's 0.5 rule."""
    frame = pd.DataFrame({'cf_thresh': [0.2, np.nan, 0.9, '0.4']})
    values = run_conpyro_module._get_cf_thresh(frame, {'cf_thresh': 'use_csv'})
    assert values.dtype == float
    np.testing.assert_array_equal(values, [0.2, np.nan, 0.9, 0.4])


@pytest.mark.parametrize('setting', [True, -0.1, 1.5, float('nan'), float('inf'), 'half', [0.5]])
def test_invalid_scalar_threshold_is_rejected(run_conpyro_module, setting):
    """Only a finite number from 0 to 1 or 'use_csv' is accepted."""
    with pytest.raises(ValueError, match='cf_thresh must be a finite number'):
        run_conpyro_module._validate_cf_thresh(pd.DataFrame(), {'cf_thresh': setting})


@pytest.mark.parametrize('cell', ['high', 1.2, -0.5, True])
def test_invalid_csv_threshold_is_rejected(run_conpyro_module, monkeypatch, cell):
    """Nonnumeric, boolean, and out-of-range cells stop the run before ConPyro."""
    monkeypatch.setattr(run_conpyro_module, '_conpyro_supports', lambda parameter: True)
    frame = pd.DataFrame({'unique_id': ['a', 'b'], 'cf_thresh': pd.Series([0.5, cell], dtype=object)})
    with pytest.raises(ValueError, match="plots: \\['b'\\]"):
        run_conpyro_module._validate_cf_thresh(frame, {'cf_thresh': 'use_csv'})


def test_blank_csv_threshold_is_reported_per_plot(run_conpyro_module, monkeypatch, caplog):
    """Blank cells keep ConPyro's 0.5 rule and are logged once per plot with their count."""
    monkeypatch.setattr(run_conpyro_module, '_conpyro_supports', lambda parameter: True)
    frame = pd.DataFrame({'unique_id': ['a', 'a', 'b', 'c'], 'cf_thresh': [np.nan, ' ', 0.3, np.nan]})
    with caplog.at_level(logging.WARNING):
        run_conpyro_module._validate_cf_thresh(frame, {'cf_thresh': 'use_csv'})
    messages = {record.unique_id: record.getMessage() for record in caplog.records
                if getattr(record, 'issue_code', '') == 'conpyro_cf_thresh_missing'}
    assert sorted(messages) == ['a', 'c']
    assert 'for 2 scenario(s)' in messages['a'] and 'for 1 scenario(s)' in messages['c']


@pytest.mark.parametrize('setting', [0.4, 'use_csv'])
def test_non_default_threshold_needs_a_conpyro_that_accepts_it(run_conpyro_module, monkeypatch, setting):
    """The older vendored ConPyro has a fixed 0.5 threshold, so another value stops the run; 0.5 still runs."""
    monkeypatch.setattr(run_conpyro_module, '_conpyro_supports', lambda parameter: False)
    frame = pd.DataFrame({'unique_id': ['a'], 'cf_thresh': [0.5]})
    with pytest.raises(ValueError, match='needs a ConPyro release'):
        run_conpyro_module._validate_cf_thresh(frame, {'cf_thresh': setting})
    run_conpyro_module._validate_cf_thresh(frame, {'cf_thresh': 0.5})
    run_conpyro_module._validate_cf_thresh(frame, {})


def test_missing_threshold_column_is_reported(run_conpyro_module, tmp_path):
    """'use_csv' requires a cf_thresh column."""
    frame = pd.DataFrame([ROW])
    with pytest.raises(ValueError, match='cf_thresh'):
        _run(run_conpyro_module, tmp_path, frame, cf_thresh='use_csv')


@pytest.mark.parametrize('accepts_threshold', [True, False])
def test_threshold_and_ladder_inputs_reach_conpyro_row_by_row(run_conpyro_module, monkeypatch, accepts_threshold):
    """Mixed rows keep their own threshold and ladder values; NaN stays NaN and zero stays zero."""
    captured = {}
    monkeypatch.setattr(run_conpyro_module, 'conpyro', _stub_conpyro(captured, accepts_threshold))
    frame = _ladder_frame()
    frame['cf_thresh'] = [0.1, np.nan, 0.9, 0.5, 0.0]
    params = copy.deepcopy(make_params(run_conpyro_module)['conpyro']['input_params'])
    params.update(cf_thresh='use_csv', process_ladder=True)
    result = run_conpyro_module._single_run_fire_behavior(
        (ROW['wx_date'], 1200, frame, params, ['fsg', 'crowning_fsg']))

    if accepts_threshold:
        np.testing.assert_array_equal(captured['cf_thresh'], [0.1, np.nan, 0.9, 0.5, 0.0])
    else:
        assert 'cf_thresh' not in captured
    np.testing.assert_array_equal(captured['cfl_midstry'], [0.0, 0.3, 0.0, 0.3, np.nan])
    np.testing.assert_array_equal(captured['ht_midstry_live'], [np.nan, 3.0, np.nan, np.nan, 3.0])
    np.testing.assert_array_equal(captured['dead_branch_fl'], [0.0, 0.0, 0.5, 0.0, 0.0])
    np.testing.assert_array_equal(captured['ht_midstry_dead'], [np.nan, np.nan, 4.0, np.nan, np.nan])
    assert captured['cfl_midstry'].dtype == float
    # A name the stub does not hold is written as a missing column for every row
    assert result['fsg'].tolist() == [0.0, 1.0, 2.0, 3.0, 4.0]
    assert result['crowning_fsg'].isna().all() and len(result) == len(frame)


def test_unknown_ladder_cohorts_are_reported_only_with_ladders_on(run_conpyro_module, caplog):
    """A blank load, or a positive load with blank geometry, is unknown; a zero load with blank geometry is not."""
    frame = _ladder_frame()
    with caplog.at_level(logging.WARNING):
        run_conpyro_module._log_unknown_ladder_inputs(frame, {'process_ladder': False})
    assert not caplog.records
    with caplog.at_level(logging.WARNING):
        run_conpyro_module._log_unknown_ladder_inputs(frame, {'process_ladder': True})
    flagged = sorted(record.unique_id for record in caplog.records
                     if getattr(record, 'issue_code', '') == 'conpyro_ladder_inputs_unknown')
    assert flagged == ['positive_load_blank_geometry', 'unknown_load']


def test_crowning_diagnostics_can_be_requested_with_any_vendored_conpyro(run_conpyro_module, tmp_path):
    """Requested crowning names are written as columns, with ladder processing on, by either ConPyro release."""
    result = _run(run_conpyro_module, tmp_path, _ladder_frame(), process_ladder=True)
    assert set(CROWNING_DIAGNOSTICS + LADDER_COHORT_OUTPUTS) <= set(result.columns)
    assert len(result) == len(_LADDER_CASES)


def test_crowning_diagnostics_are_written_for_empty_results(run_conpyro_module, tmp_path):
    """With every plot skipped the results still carry the requested crowning columns."""
    frame = pd.DataFrame([dict(ROW, stand_type=None)])
    result = _run(run_conpyro_module, tmp_path, frame, process_ladder=True)
    assert result.empty
    assert set(CROWNING_DIAGNOSTICS) <= set(result.columns)


@requires_crowning_api
def test_mixed_ladder_batch_gives_usable_neighbours_and_unknown_masks(run_conpyro_module, tmp_path):
    """Each scenario of one ConPyro run gets its own ladder outcome; the input FSG is returned unchanged."""
    frame = _ladder_frame()
    result = _run(run_conpyro_module, tmp_path, frame, process_ladder=True)
    fsg = ROW['fsg']
    assert result['fsg'].tolist() == pytest.approx([fsg] * len(frame))  # physical FSG, not the ladder gap

    known = result.loc[['known_zero', 'valid_live', 'valid_snag']]
    assert np.isfinite(known['cfo_prob']).all() and known['fire_type'].isin([1, 2, 3]).all()
    assert result.loc['known_zero', 'crowning_fsg'] == pytest.approx(fsg)
    assert result.loc['known_zero', 'crowning_sfc'] == pytest.approx(result.loc['known_zero', 'sfc'])
    live_gap = ROW['cbh_ovrstry'] - (1.0 + (3.0 - 1.0) / 2)
    assert result.loc['valid_live', 'crowning_fsg'] == pytest.approx(live_gap, abs=0.005)  # ConPyro rounds to 0.01 m
    assert result.loc['valid_snag', 'crowning_fsg'] == pytest.approx(fsg)
    assert result.loc['valid_snag', 'crowning_sfc_raw'] > result.loc['valid_snag', 'sfc']

    unknown = result.loc[['positive_load_blank_geometry', 'unknown_load']]
    assert unknown[CROWNING_DIAGNOSTICS].isna().all(axis=None)
    assert unknown['cfo_prob'].isna().all()


@requires_crowning_api
def test_absent_cohorts_give_the_results_of_a_run_without_ladder_processing(run_conpyro_module, tmp_path):
    """A row with zero live and snag loads, in a batch with ladder neighbours, matches a ladder-off run exactly."""
    frame = _ladder_frame()
    ladder_on = _run(run_conpyro_module, tmp_path / 'on', frame, process_ladder=True)
    ladder_off = _run(run_conpyro_module, tmp_path / 'off', frame, process_ladder=False)
    calculated = [column for column in ladder_on.columns if column not in frame.columns or column == 'fsg']
    pd.testing.assert_series_equal(ladder_on.loc['known_zero', calculated], ladder_off.loc['known_zero', calculated])
    # The neighbours used the ladder: the live sapling lowered the crowning gap only when it was on
    assert ladder_on.loc['valid_live', 'crowning_fsg'] < ladder_off.loc['valid_live', 'crowning_fsg']


@requires_crowning_api
def test_mixed_csv_thresholds_classify_each_scenario_by_its_own_threshold(run_conpyro_module, tmp_path):
    """Rows of one run keep their own threshold; a blank cell uses 0.5."""
    thresholds = [0.0, 1.0, np.nan, 0.5, 0.25]
    frame = pd.DataFrame([dict(ROW, unique_id=f'row{i}', plot_id=f'row{i}', ws=15.0, cf_thresh=value)
                          for i, value in enumerate(thresholds)])
    result = _run(run_conpyro_module, tmp_path, frame, cf_thresh='use_csv')
    probability = result['cfo_prob'].to_numpy()
    assert np.allclose(probability, probability[0])  # identical scenarios apart from the threshold
    effective = np.where(np.isnan(thresholds), 0.5, thresholds)
    expected_surface = probability < effective
    assert expected_surface.any() and not expected_surface.all()
    assert (result['fire_type'].eq(1).to_numpy() == expected_surface).all()
