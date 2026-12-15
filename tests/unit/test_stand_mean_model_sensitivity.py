"""The standard (per-stem) and BA-weighted stand means must reach the real vendored ConPyro through the model inputs.

Each test runs fuel_analyst() on the same Survey123 data with ConPyro stand-attribute entries that differ only in
their metric ('mean', 'mean_bawtd', or 'mean_blend', the FSG default; the CBH entries default to 'mean'), checks
that the conpyro_df.csv exports differ only in the targeted column, refreshes the same weather scenarios from each export, and
runs run_conpyro() on each. The vendored ConPyro revision,
the crown spread model (1), the crown fire initiation model (5), and smooth_ros are the same for both runs of a pair.

Expected stand values are derived here from the tree-level output (3_Trees/tree_plot_2.csv: each tree's value,
density, and basal area per hectare) with plain weighted sums, not from the stand-summary code under test. ConPyro
responses are checked by direction and by the identities that tie them to their inputs (the criterion for active
crowning is the active crown rate of spread times CBD over the critical mass flow rate 3; the ladder fuel strata gap is
the overstory CBH minus the midpoint of the sapling crowns, at least 0.5 m).

The pipeline runs share one woody debris result per input dataset: that form does not depend on the stand summaries,
and caching it keeps this module fast. run_conpyro is imported lazily (see real_conpyro_fixtures.py).
"""
import copy
import hashlib
import inspect
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from fuel_analyst import pipeline
from fuel_analyst._vendor.conpyro import conpyro as vendored_conpyro
from fuel_analyst.components import woody_debris
from real_conpyro_fixtures import ROW, make_params, run_conpyro_module  # noqa: F401  (the fixture is used by name)

# ConPyro releases that accept cf_thresh keep the returned fsg physical and return the ladder gap as crowning_fsg
_HAS_CROWNING_API = 'cf_thresh' in inspect.signature(vendored_conpyro.ConPyro.initialize).parameters

_EXAMPLES = Path(__file__).resolve().parents[2] / 'examples' / 'data' / 'Survey123_Data'
# Weather of one real scenario (plot P15, 2024-06-09) applied to every plot, at four wind speeds (km/h)
_WEATHER_FIELDS = ['wx_date', 'season', 'temp', 'pcp', 'rh', 'ws', 'wd', 'ffmc', 'dmc', 'dc', 'bui', 'isi', 'fwi',
                   'fwi_prcnt']
_WINDS = [5.0, 15.0, 25.0, 40.0]
# Held fixed for every run, so a pair differs only in its stand mean
_SMOOTH_ROS = False
_CROS_MODEL = 1
_CFO_MODEL = 5
# Fire behaviour outputs requested in addition to the default ones
_EXTRA_OUTPUTS = ['cros_a', 'fsg_live_ladder', 'fsg_dead_ladder', 'crowning_fsg']
# Exported canopy fields that model routing sets to zero for treeless, forest-floor, and nonfuel plots
_CANOPY_COLUMNS = ['canopy_cover', 'cfl_ovrstry', 'cbd_ovrstry', 'cfl_midstry', 'cbd_midstry', 'ht_ovrstry_live',
                   'cbh_ovrstry', 'fsg']
_ROUTED_SURFACES = ['grass_herbs', 'shrubs', 'forest_floor', 'nonfuel', 'nonfuel_error']
_MEAN_ENTRIES = ['conpyro_ht_ovrstry_live', 'conpyro_ht_midstry_live', 'conpyro_ht_midstry_dead',
                 'conpyro_cbh_ovrstry', 'conpyro_cbh_midstry', 'conpyro_fsg', 'conpyro_cbd_ovrstry',
                 'conpyro_cbd_midstry']
# Example data: midstory entries populated with the live conifers below 12.5 cm DBH (empty by default)
_MIDSTORY_DBH = [0, 12.5]
_MIDSTORY = {'classes': {'dbh': _MIDSTORY_DBH}}
_BASE = {name: dict(_MIDSTORY) for name in ('conpyro_cfl_midstry', 'conpyro_cbd_midstry',
                                            'conpyro_cbh_midstry', 'conpyro_ht_midstry_live')}
# Tree FSG dataset: every tree record gets this fuel bed height (m), so live trees have a tree FSG
_FUEL_BED_HT = 0.4
# Ladder dataset: one plot gains live conifer saplings (records below 7.5 cm DBH are the midstory)
_LADDER_PARENT = 'Demo_P09_treated_20210531'
_LADDER_PLOT = 'P09'
# 25 saplings give a midstory load inside ConPyro's live sapling domain (0.1 to 2 kg/m2)
_SAPLING = {'species': 'FDI', 'count': 25, 'dbh': 3.0, 'ht': 3.0, 'cbh': 1.0}
_SAPLING_DBH_LIMIT = 7.5
_LADDER = {
    # The input FSG is pinned to the BA-weighted CBH of all live conifers (saplings included), which stays above the
    # sapling ladder gap; the default FSG blend gives the 25 saplings enough weight to put it below that gap
    'conpyro_fsg': {'metrics': ['mean_bawtd']},
    'conpyro_cbh_ovrstry': {'classes': {'dbh': [_SAPLING_DBH_LIMIT, float('inf')]}},
    'conpyro_cbh_midstry': {'classes': {'dbh': [0, _SAPLING_DBH_LIMIT]}},
    'conpyro_ht_midstry_live': {'classes': {'dbh': [0, _SAPLING_DBH_LIMIT]}},
    'conpyro_cfl_midstry': {'classes': {'dbh': [0, _SAPLING_DBH_LIMIT]}},
}


def _metric(entry_changes: dict, name: str, metric: str) -> dict:
    """
    Return a copy of entry changes with one entry's metric set.

    :param entry_changes: Changes to default ConPyro stand-attribute entries, keyed by entry name.
    :param name: Entry whose metric is set.
    :param metric: 'mean', 'mean_bawtd', or 'mean_blend'.
    :return: New dictionary of entry changes; the input is not modified.
    """
    changes = copy.deepcopy(entry_changes)
    changes.setdefault(name, {})['metrics'] = [metric]
    return changes


_CONFIGS = {
    # Default metrics: the FSG entry blends the two means, the CBH entries take the standard mean, and the height
    # and CBD entries are BA-weighted
    'base': ('example', _BASE),
    'fsg_bawtd': ('example', _metric(_BASE, 'conpyro_fsg', 'mean_bawtd')),
    'fsg_mean': ('example', _metric(_BASE, 'conpyro_fsg', 'mean')),
    'cbd_ovrstry_mean': ('example', _metric(_BASE, 'conpyro_cbd_ovrstry', 'mean')),
    'cbd_midstry_mean': ('example', _metric(_BASE, 'conpyro_cbd_midstry', 'mean')),
    'all_mean': ('example', {name: {**_BASE.get(name, {}), 'metrics': ['mean']} for name in _MEAN_ENTRIES}),
    'tree_fsg_bawtd': ('tree_fsg', {'conpyro_fsg': {'att_source': 'fsg', 'metrics': ['mean_bawtd']}}),
    'tree_fsg_mean': ('tree_fsg', {'conpyro_fsg': {'att_source': 'fsg', 'metrics': ['mean']}}),
    'ladder_bawtd': ('ladder', _metric(_LADDER, 'conpyro_cbh_ovrstry', 'mean_bawtd')),
    # Default overstory CBH metric (the standard mean)
    'ladder_mean': ('ladder', _LADDER),
    'ladder_blend': ('ladder', _metric(_LADDER, 'conpyro_cbh_ovrstry', 'mean_blend')),
}


def _build_ladder_dataset(target: Path) -> Path:
    """
    Copy the example data and add live conifer saplings to one plot.

    :param target: Folder to create.
    :return: The target folder, holding the five Survey123 form folders; the parent of _LADDER_PARENT records
        saplings as present and sapling_1.csv holds one live sapling record for it.
    """
    shutil.copytree(_EXAMPLES, target)
    parents_path = target / '3_Trees' / 'survey_0.csv'
    parents = pd.read_csv(parents_path)
    assert parents['GlobalID'].eq(_LADDER_PARENT).sum() == 1
    parents.loc[parents['GlobalID'].eq(_LADDER_PARENT), 'sapling_present'] = 'Y'
    parents.to_csv(parents_path, index=False)
    saplings_path = target / '3_Trees' / 'sapling_1.csv'
    record = dict.fromkeys(pd.read_csv(saplings_path).columns, np.nan)
    record.update(
        ObjectID=1, GlobalID='sapling-ladder-fixture', sapling_species_select=_SAPLING['species'],
        sapling_species=_SAPLING['species'], sapling_live_count=_SAPLING['count'], sapling_live_dbh=_SAPLING['dbh'],
        sapling_live_ht=_SAPLING['ht'], sapling_live_cbh=_SAPLING['cbh'], sapling_dead_count=0,
        ParentGlobalID=_LADDER_PARENT, CreationDate='5/31/2021 12:00', Creator='demo_data',
    )
    pd.DataFrame([record]).to_csv(saplings_path, index=False)
    return target


def _build_tree_fsg_dataset(target: Path) -> Path:
    """
    Copy the example data and give every tree record a fuel bed height.

    :param target: Folder to create.
    :return: The target folder, holding the five Survey123 form folders with tree_fuel_bed_ht set to _FUEL_BED_HT.
    """
    shutil.copytree(_EXAMPLES, target)
    trees_path = target / '3_Trees' / 'tree_plot_2.csv'
    trees = pd.read_csv(trees_path)
    trees['tree_fuel_bed_ht'] = _FUEL_BED_HT
    trees.to_csv(trees_path, index=False)
    return target


def _by_plot(df: pd.DataFrame) -> pd.DataFrame:
    """
    Index a ConPyro export by plot.

    :param df: conpyro_df.csv contents.
    :return: The export indexed by plot_id.
    """
    return df.set_index('plot_id').sort_index()


def _calculated_columns(result: pd.DataFrame, export: pd.DataFrame) -> list:
    """
    List the result columns that run_conpyro() calculates rather than copies from its input.

    :param result: conpyro_results.csv contents.
    :param export: The conpyro_df.csv export the scenarios were built from.
    :return: Result columns that are neither export nor weather columns.
    """
    return [column for column in result if column not in export and column not in _WEATHER_FIELDS]


def _conpyro_params(entry_changes: dict) -> dict:
    """
    Build ConPyro parameters from the defaults with some stand-attribute entries changed.

    :param entry_changes: Changes to default ConPyro stand-attribute entries, keyed by entry name.
    :return: Deep copy of pipeline.default_conpyro_dict with each named entry updated.
    """
    params = copy.deepcopy(pipeline.default_conpyro_dict)
    for name, changes in entry_changes.items():
        params['stand_attributes'][name].update(copy.deepcopy(changes))
    return params


def _differing_columns(first: pd.DataFrame, second: pd.DataFrame) -> list:
    """
    List the columns whose values differ between two exports of the same plots.

    :param first: One conpyro_df.csv export.
    :param second: The other export.
    :return: Names of columns that are not equal, missing values compared as equal.
    """
    first, second = _by_plot(first), _by_plot(second)
    assert list(first.columns) == list(second.columns)
    assert first.index.equals(second.index)
    return [column for column in first if not first[column].equals(second[column])]


def _expected_cbd(trees: pd.DataFrame, weight: str, lower: float = 0.0, upper: float = np.inf) -> pd.Series:
    """
    Derive the live conifer canopy bulk density of each plot from tree-level output.

    :param trees: Trees output (tree_plot_2.csv) with plot_id attached.
    :param weight: 'tree_dens_ha' (standard mean crown depth) or 'tree_ba_ha' (BA-weighted mean crown depth).
    :param lower: Lowest DBH included (cm).
    :param upper: DBH limit, excluded (cm).
    :return: Summed canopy fuel load over the mean crown depth of the trees with a crown depth, by plot_id.
    """
    subset = _live_conifers(trees, lower, upper)
    load = subset.groupby('plot_id')['tree_cfl_cnbe_ha'].sum()
    depth = _weighted_mean(subset, 'tree_crwn_dpth', weight)
    return load / depth


def _expected_mean(trees: pd.DataFrame, value: str, weight: str, lower: float = 0.0,
                   upper: float = np.inf) -> pd.Series:
    """
    Derive a live conifer stand mean of each plot from tree-level output.

    :param trees: Trees output (tree_plot_2.csv) with plot_id attached.
    :param value: Tree column to average.
    :param weight: 'tree_dens_ha' (standard mean) or 'tree_ba_ha' (BA-weighted mean).
    :param lower: Lowest DBH included (cm).
    :param upper: DBH limit, excluded (cm).
    :return: Weighted mean of the trees that have a value, by plot_id.
    """
    return _weighted_mean(_live_conifers(trees, lower, upper), value, weight)


def _fire(module, out_dir: Path, export: pd.DataFrame, process_ladder: bool = False) -> pd.DataFrame:
    """
    Refresh the weather scenarios from one export and run the real ConPyro on them.

    :param module: fuel_analyst.fire_models with the real flame_components.
    :param out_dir: Folder for the scenario input and the run_conpyro() outputs.
    :param export: conpyro_df.csv contents.
    :param process_ladder: Whether ConPyro processes ladder fuels.
    :return: conpyro_results.csv contents, indexed by plot_id and wind speed. Writes the input CSV and the
        run_conpyro() outputs under out_dir.
    """
    weather = {field: ROW[field] for field in _WEATHER_FIELDS}
    scenarios = pd.concat(
        [export.assign(**dict(weather, ws=wind, wx_date=ROW['wx_date'] + i)) for i, wind in enumerate(_WINDS)],
        ignore_index=True,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    source = out_dir / 'conpyro_input.csv'
    scenarios.to_csv(source, index=False)
    params = make_params(module, cfo_model=_CFO_MODEL, sros_model='use_csv')
    params['conpyro']['input_params'].update(
        cros_model=_CROS_MODEL, smooth_ros=_SMOOTH_ROS, process_ladder=process_ladder,
    )
    params['conpyro']['output_params']['out_request'] = (
        params['conpyro']['output_params']['out_request'] + _EXTRA_OUTPUTS
    )
    module.run_conpyro(out_dir=str(out_dir / 'out'), in_conpyro_csv_path=str(source), fire_modelling_params=params)
    result = pd.read_csv(out_dir / 'out' / 'fire_behavior' / 'conpyro_results.csv')
    assert len(result) == len(scenarios)
    return result.set_index(['plot_id', 'ws']).sort_index()


def _forest_plots(export: pd.DataFrame) -> pd.Index:
    """
    List the plots that ConPyro models as forest.

    :param export: conpyro_df.csv contents.
    :return: plot_id of every row whose surface_fuel_type is 'forest'.
    """
    return pd.Index(export.loc[export['surface_fuel_type'].eq('forest'), 'plot_id'])


def _live_conifers(trees: pd.DataFrame, lower: float, upper: float) -> pd.DataFrame:
    """
    Select the live conifer records in a DBH range.

    :param trees: Trees output (tree_plot_2.csv) with plot_id attached.
    :param lower: Lowest DBH included (cm).
    :param upper: DBH limit, excluded (cm).
    :return: The selected records.
    """
    selected = (trees['tree_status'].eq('L') & trees['tree_type'].eq('conifer')
                & trees['tree_dbh'].ge(lower) & trees['tree_dbh'].lt(upper))
    return trees.loc[selected]


def _weighted_mean(trees: pd.DataFrame, value: str, weight: str) -> pd.Series:
    """
    Average a tree value per plot, weighting each tree that has a value.

    :param trees: Tree records with plot_id attached.
    :param value: Tree column to average.
    :param weight: Per-hectare weight column.
    :return: Sum of value times weight over the sum of weight, by plot_id; missing where the weights sum to 0.
    """
    valued = trees.loc[trees[value].notna() & trees[weight].notna()]
    weights = valued.groupby('plot_id')[weight].sum()
    products = (valued[value] * valued[weight]).groupby(valued['plot_id']).sum()
    return (products / weights.where(weights > 0)).dropna()


def _assert_export_matches(export: pd.DataFrame, column: str, expected: pd.Series, minimum: int) -> None:
    """
    Check an exported stand value against an independently derived one.

    :param export: conpyro_df.csv contents.
    :param column: Exported column.
    :param expected: Derived values by plot_id.
    :param minimum: Fewest forest plots that must be compared.
    :return: None. Fails when a forest plot's exported value differs from its derived value.
    """
    forest = _forest_plots(export)
    compared = expected.loc[expected.index.isin(forest)]
    assert len(compared) >= minimum
    actual = _by_plot(export).loc[compared.index, column]
    assert actual.tolist() == pytest.approx(compared.tolist(), rel=1e-9, abs=1e-12)


@pytest.fixture(scope='module')
def exports(tmp_path_factory):
    """
    Run fuel_analyst() once per configuration in _CONFIGS, on first request, and keep the outputs.

    :param tmp_path_factory: pytest factory for the module's temporary folders.
    :return: Function that takes a configuration name and returns its conpyro_df.csv contents and its Trees output
        (tree_plot_2.csv) with plot_id attached. The woody debris form is processed once per dataset and reused.
    """
    root = tmp_path_factory.mktemp('stand_mean_sensitivity')
    builders = {'example': lambda target: _EXAMPLES, 'tree_fsg': _build_tree_fsg_dataset,
                'ladder': _build_ladder_dataset}
    datasets, results, woody_results = {}, {}, {}
    process_woody_debris = woody_debris.process_woody_debris

    def cached_woody_debris(form_source, out_path, plot_df, params):
        """
        Process the woody debris form once per identical input and return copies of the result.

        :param form_source: Resolved Woody Debris form source.
        :param out_path: Output folder of the form.
        :param plot_df: Plot rows that selected the form.
        :param params: Woody debris parameters.
        :return: Copies of process_woody_debris()'s plot table and column list. The first call for an input writes
            the form outputs to out_path; later calls write nothing.
        """
        digest = hashlib.sha256()
        for path in sorted(Path(form_source.path).iterdir()):
            digest.update(path.name.encode() + path.read_bytes())
        key = (digest.hexdigest(), tuple(plot_df['unique_id']), repr(params))
        if key not in woody_results:
            woody_results[key] = process_woody_debris(form_source, out_path, plot_df, params)
        form_df, add_columns = woody_results[key]
        return form_df.copy(), list(add_columns)

    def get(name: str) -> tuple:
        """
        Return the outputs of one configuration, running fuel_analyst() on first request.

        :param name: Key of _CONFIGS.
        :return: Tuple of the conpyro_df.csv contents and the Trees output with plot_id attached.
        """
        if name not in results:
            dataset, entry_changes = _CONFIGS[name]
            if dataset not in datasets:
                datasets[dataset] = builders[dataset](root / f'data_{dataset}')
            out_dir = root / name
            pipeline.fuel_analyst(
                in_dir=str(datasets[dataset]), out_dir=str(out_dir), stand_summary_params={},
                conpyro_params=_conpyro_params(entry_changes), gen_conpyro_df=True,
            )
            export = pd.read_csv(out_dir / 'conpyro_df.csv')
            trees = pd.read_csv(out_dir / '3_Trees' / 'tree_plot_2.csv', low_memory=False)
            trees['plot_id'] = trees['unique_id'].map(export.set_index('unique_id')['plot_id'])
            results[name] = (export, trees)
        return results[name]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(woody_debris, 'process_woody_debris', cached_woody_debris)
        yield get


@pytest.mark.slow
def test_cbh_mean_moves_the_sapling_ladder_gap_only_with_ladder_processing(exports, run_conpyro_module, tmp_path):
    """The overstory CBH weighting sets the limiting sapling ladder gap; the input FSG is the same for all runs."""
    # ladder_mean leaves the overstory CBH at its default metric, the standard mean
    assert pipeline.default_conpyro_dict['stand_attributes']['conpyro_cbh_ovrstry']['metrics'] == ['mean']
    (bawtd, trees), (mean, _), (blend, _) = exports('ladder_bawtd'), exports('ladder_mean'), exports('ladder_blend')
    assert _differing_columns(bawtd, mean) == ['cbh_ovrstry']
    assert _differing_columns(bawtd, blend) == ['cbh_ovrstry']
    saplings = trees.loc[trees['tree_density_source_table'].eq('sapling_1.csv')]
    assert saplings['plot_id'].tolist() == [_LADDER_PLOT]

    # Exported ladder inputs: the sapling crown, a positive midstory load, no dead midstory, and the fixed input FSG
    ladder_row = _by_plot(bawtd).loc[_LADDER_PLOT]
    assert ladder_row['cbh_midstry'] == pytest.approx(_SAPLING['cbh'])
    assert ladder_row['ht_midstry_live'] == pytest.approx(_SAPLING['ht'])
    assert ladder_row['cfl_midstry'] > 0
    assert np.isnan(ladder_row['ht_midstry_dead'])
    input_fsg = ladder_row['fsg']
    assert _by_plot(mean).loc[_LADDER_PLOT, 'fsg'] == input_fsg
    assert _by_plot(blend).loc[_LADDER_PLOT, 'fsg'] == input_fsg

    crown_midpoint = _SAPLING['cbh'] + (_SAPLING['ht'] - _SAPLING['cbh']) / 2
    overstory_cbh = {label: _expected_mean(trees, 'tree_cbh', weight, lower=_SAPLING_DBH_LIMIT)[_LADDER_PLOT]
                     for label, weight in (('bawtd', 'tree_ba_ha'), ('mean', 'tree_dens_ha'))}
    # The blend is the average of the two overstory CBH means
    overstory_cbh['blend'] = (overstory_cbh['bawtd'] + overstory_cbh['mean']) / 2
    expected_fsg = {}
    for label, export in (('bawtd', bawtd), ('mean', mean), ('blend', blend)):
        cbh = overstory_cbh[label]
        assert _by_plot(export).loc[_LADDER_PLOT, 'cbh_ovrstry'] == pytest.approx(cbh, rel=1e-9)
        gap = cbh - crown_midpoint
        assert 0.5 < gap < input_fsg  # the sapling gap is the limiting gap and above ConPyro's 0.5 m floor
        expected_fsg[label] = gap
    assert expected_fsg['mean'] < expected_fsg['bawtd'] - 1.0
    assert expected_fsg['mean'] < expected_fsg['blend'] < expected_fsg['bawtd']

    for process_ladder in (False, True):
        if process_ladder and not _HAS_CROWNING_API:
            pytest.skip('the vendored ConPyro predates crowning_fsg; the ladder checks run once it is vendored again')
        returned = {
            label: _fire(run_conpyro_module, tmp_path / f'{label}_{process_ladder}', export, process_ladder)
            for label, export in (('bawtd', bawtd), ('mean', mean), ('blend', blend))
        }
        for label, result in returned.items():
            plot = result.loc[_LADDER_PLOT]
            # The returned fsg is the physical input FSG with or without ladder fuels (it also feeds in-stand wind)
            assert plot['fsg'].tolist() == pytest.approx([input_fsg] * len(_WINDS))
            if process_ladder:
                # ConPyro rounds the ladder gaps to 0.01 m
                gaps = [expected_fsg[label]] * len(_WINDS)
                assert plot['crowning_fsg'].tolist() == pytest.approx(gaps, abs=0.005)
                assert plot['fsg_live_ladder'].tolist() == pytest.approx(gaps, abs=0.005)
                assert plot['fsg_dead_ladder'].isna().all()
        if not process_ladder:
            # Without ladder fuels ConPyro does not read the overstory CBH: every calculated metric agrees
            calculated = _calculated_columns(returned['bawtd'], bawtd)
            for label in ('mean', 'blend'):
                pd.testing.assert_frame_equal(returned['bawtd'][calculated], returned[label][calculated])


@pytest.mark.slow
def test_midstory_cbd_mean_changes_the_export_but_not_the_fire_metrics(exports, run_conpyro_module, tmp_path):
    """ConPyro does not read the midstory CBD, so with ladder fuels processed every calculated metric agrees."""
    (bawtd, trees), (mean, _) = exports('base'), exports('cbd_midstry_mean')
    assert _differing_columns(bawtd, mean) == ['cbd_midstry']
    lower, upper = _MIDSTORY_DBH
    for export, weight in ((bawtd, 'tree_ba_ha'), (mean, 'tree_dens_ha')):
        _assert_export_matches(export, 'cbd_midstry', _expected_cbd(trees, weight, lower, upper), minimum=5)
    changed = _by_plot(bawtd)['cbd_midstry'].sub(_by_plot(mean)['cbd_midstry']).abs().gt(1e-6)
    assert changed.sum() >= 3

    first = _fire(run_conpyro_module, tmp_path / 'bawtd', bawtd, process_ladder=True)
    second = _fire(run_conpyro_module, tmp_path / 'mean', mean, process_ladder=True)
    calculated = _calculated_columns(first, bawtd)
    assert {'cfo_prob', 'cros', 'cac', 'hros', 'hfi', 'fire_type', 'fsg_live_ladder'} <= set(calculated)
    pd.testing.assert_frame_equal(first[calculated], second[calculated])
    exported_fsg = _by_plot(bawtd)['fsg'].reindex(first.index.get_level_values('plot_id')).to_numpy()
    if _HAS_CROWNING_API:
        # Ladder fuels were processed: a populated live midstory either lowers the crowning FSG or, outside ConPyro's
        # sapling domain (saplings taller than 10 m or loads below 0.1 kg/m2 here), leaves it unknown; fsg stays
        # the physical input
        loaded = _by_plot(bawtd)['cfl_midstry'].gt(0).reindex(first.index.get_level_values('plot_id')).to_numpy()
        gap = first['crowning_fsg'].to_numpy()
        assert loaded.any()
        assert (np.isnan(gap[loaded]) | (gap[loaded] < exported_fsg[loaded] - 1e-6)).all()
        assert first['fsg'].to_numpy() == pytest.approx(exported_fsg)
        # Forest plots whose sampled trees put no stem in the class export a zero load (an absent cohort), so they
        # keep their crown fire predictions: the crowning gap is the input FSG
        export = _by_plot(bawtd)
        empty = export['surface_fuel_type'].eq('forest') & export['cfl_midstry'].eq(0)
        rows = first.index.get_level_values('plot_id').isin(export.index[empty])
        assert empty.sum() >= 5
        assert np.isfinite(first.loc[rows, 'cfo_prob']).all()
        assert first.loc[rows, 'crowning_fsg'].to_numpy() == pytest.approx(exported_fsg[rows])
    else:
        # Older ConPyro releases returned the ladder gap as fsg: populated midstory crowns lowered it for some plots
        assert (first['fsg'].to_numpy() < exported_fsg - 1e-6).any()
    assert _by_plot(bawtd).loc[changed[changed].index, 'cfl_midstry'].gt(0).all()


@pytest.mark.slow
def test_overstory_cbd_mean_changes_crown_rate_of_spread_and_active_crowning(exports, run_conpyro_module, tmp_path):
    """Only the overstory CBD feeds ConPyro's CBD; crown ROS and the criterion for active crowning follow it."""
    (bawtd, trees), (mean, _) = exports('base'), exports('cbd_ovrstry_mean')
    assert _differing_columns(bawtd, mean) == ['cbd_ovrstry']
    for export, weight in ((bawtd, 'tree_ba_ha'), (mean, 'tree_dens_ha')):
        _assert_export_matches(export, 'cbd_ovrstry', _expected_cbd(trees, weight), minimum=15)

    first = _fire(run_conpyro_module, tmp_path / 'bawtd', bawtd)
    second = _fire(run_conpyro_module, tmp_path / 'mean', mean)
    for result, export in ((first, bawtd), (second, mean)):
        # CAC = active crown ROS / (3 / CBD): ConPyro used the exported overstory CBD, not the midstory CBD
        cbd = _by_plot(export)['cbd_ovrstry'].reindex(result.index.get_level_values('plot_id')).to_numpy()
        assert result['cac'].to_numpy() == pytest.approx(result['cros_a'].to_numpy() * cbd / 3, rel=1e-6, abs=1e-12)

    plots = _forest_plots(bawtd)
    delta_cbd = (_by_plot(mean)['cbd_ovrstry'] - _by_plot(bawtd)['cbd_ovrstry']).loc[plots]
    changed = delta_cbd[delta_cbd.abs() > 1e-6]
    assert (changed > 0).sum() >= 5 and (changed < 0).sum() >= 1  # both directions occur in the example data
    rows = first.index.get_level_values('plot_id').isin(changed.index)
    direction = np.sign(changed.reindex(first.index.get_level_values('plot_id')[rows]).to_numpy())
    assert (np.sign((second['cros_a'] - first['cros_a'])[rows].to_numpy()) == direction).all()
    assert (np.sign((second['cac'] - first['cac'])[rows].to_numpy()) == direction).all()
    assert not np.allclose(first.loc[rows, 'cros'], second.loc[rows, 'cros'])
    unchanged = first.index.get_level_values('plot_id').isin(plots.difference(changed.index))
    calculated = _calculated_columns(first, bawtd)
    pd.testing.assert_frame_equal(first.loc[unchanged, calculated], second.loc[unchanged, calculated])


@pytest.mark.slow
@pytest.mark.parametrize('pair, source, minimum', [
    # BA-weighted, standard, and the default blend of the CBH-proxy FSG
    (('fsg_bawtd', 'fsg_mean', 'base'), 'tree_cbh', 15),
    (('tree_fsg_bawtd', 'tree_fsg_mean'), 'tree_fsg', 15),
])
def test_fsg_mean_changes_crown_fire_initiation(exports, run_conpyro_module, tmp_path, pair, source, minimum):
    """Both the CBH-proxy FSG and a tree FSG entry move cfo_prob with the weighting; the blend lies between."""
    (bawtd, trees), (mean, _) = exports(pair[0]), exports(pair[1])
    assert _differing_columns(bawtd, mean) == ['fsg']
    for export, weight in ((bawtd, 'tree_ba_ha'), (mean, 'tree_dens_ha')):
        _assert_export_matches(export, 'fsg', _expected_mean(trees, source, weight), minimum)

    first = _fire(run_conpyro_module, tmp_path / 'bawtd', bawtd)
    second = _fire(run_conpyro_module, tmp_path / 'mean', mean)
    plots = _forest_plots(bawtd)
    delta_fsg = (_by_plot(mean)['fsg'] - _by_plot(bawtd)['fsg']).loc[plots]
    changed = delta_fsg[delta_fsg.abs() > 1e-6]
    assert len(changed) >= 10
    rows = first.index.get_level_values('plot_id').isin(changed.index)
    assert first.loc[rows, 'fsg'].tolist() == pytest.approx(
        _by_plot(bawtd)['fsg'].reindex(first.index.get_level_values('plot_id')[rows]).tolist())
    assert second.loc[rows, 'fsg'].tolist() == pytest.approx(
        _by_plot(mean)['fsg'].reindex(second.index.get_level_values('plot_id')[rows]).tolist())
    delta_prob = (second['cfo_prob'] - first['cfo_prob'])[rows]
    assert delta_prob.abs().max() > 0.05
    # A lower fuel strata gap never lowers the crown fire initiation probability
    direction = changed.reindex(first.index.get_level_values('plot_id')[rows]).to_numpy()
    assert (delta_prob.to_numpy() * direction <= 1e-12).all()

    if len(pair) == 3:
        # The default blend: the average of the two derived means, with cfo_prob between those of the two weightings
        blend, _ = exports(pair[2])
        assert _differing_columns(bawtd, blend) == ['fsg']
        expected = (_expected_mean(trees, source, 'tree_ba_ha') + _expected_mean(trees, source, 'tree_dens_ha')) / 2
        _assert_export_matches(blend, 'fsg', expected, minimum)
        third = _fire(run_conpyro_module, tmp_path / 'blend', blend)
        low = np.minimum(first['cfo_prob'], second['cfo_prob'])
        high = np.maximum(first['cfo_prob'], second['cfo_prob'])
        assert ((third['cfo_prob'] >= low - 1e-12) & (third['cfo_prob'] <= high + 1e-12)).all()
        assert (third.loc[rows, 'cfo_prob'] - first.loc[rows, 'cfo_prob']).abs().max() > 0


@pytest.mark.slow
def test_routed_canopy_zeros_stay_zero_under_either_weighting(exports, run_conpyro_module, tmp_path):
    """Treeless surface routing exports zero canopy fields and zero crown fire whatever the stand means."""
    (bawtd, _), (mean, _) = exports('base'), exports('all_mean')
    routed = sorted(bawtd.loc[bawtd['surface_fuel_type'].isin(_ROUTED_SURFACES), 'plot_id'])
    assert len(routed) >= 3
    assert sorted(mean.loc[mean['surface_fuel_type'].isin(_ROUTED_SURFACES), 'plot_id']) == routed
    forest = _forest_plots(bawtd)
    # The 'mean' configuration took effect on the forest plots
    assert not _by_plot(bawtd).loc[forest, 'fsg'].equals(_by_plot(mean).loc[forest, 'fsg'])
    assert not _by_plot(bawtd).loc[forest, 'cbd_ovrstry'].equals(_by_plot(mean).loc[forest, 'cbd_ovrstry'])
    for export in (bawtd, mean):
        assert _by_plot(export).loc[routed, _CANOPY_COLUMNS].eq(0).all(axis=None)
    pd.testing.assert_frame_equal(_by_plot(bawtd).loc[routed], _by_plot(mean).loc[routed])

    first = _fire(run_conpyro_module, tmp_path / 'bawtd', bawtd)
    second = _fire(run_conpyro_module, tmp_path / 'mean', mean)
    calculated = _calculated_columns(first, bawtd)
    for result in (first, second):
        assert result.loc[routed, ['cfo_prob', 'cros', 'cac', 'cfb', 'cfc', 'cfi']].eq(0).all(axis=None)
        assert result.loc[routed, 'fire_type'].eq(1).all()
    pd.testing.assert_frame_equal(first.loc[routed, calculated], second.loc[routed, calculated])
