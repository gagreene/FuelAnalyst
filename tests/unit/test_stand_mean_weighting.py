"""Standard (density-weighted) and BA-weighted stand means, CBD weighting, and their metric rules.

Every expected value below is derived by hand from the fixture, not copied from the implementation.
Two trees used throughout have equal basal area per hectare:

- tree A: DBH 10 cm, 100 stems/ha -> BA/ha = 100 * pi * (10 / 200)^2 = 0.25 pi m2/ha
- tree B: DBH 20 cm,  25 stems/ha -> BA/ha =  25 * pi * (20 / 200)^2 = 0.25 pi m2/ha

so for values a (tree A) and b (tree B), the standard mean is (100 a + 25 b) / 125 = 0.8 a + 0.2 b,
the BA-weighted mean is (a + b) / 2, and their blend (mean + mean_bawtd) / 2 is 0.65 a + 0.35 b.
"""

from copy import deepcopy
import hashlib
import logging
from pathlib import Path
import shutil

import numpy as np
import pandas as pd
import pytest

from fuel_analyst.components import stand_summary_metrics, trees
from fuel_analyst.components.trees import (
    _calc_stand_attributes,
    _calc_tree_fire_attributes,
    _calc_tree_weighted_attributes,
)
from fuel_analyst.pipeline import (
    _enforce_fixed_stand_summary_metrics,
    default_conpyro_dict,
    default_fofem_consume_dict,
    default_stand_summary_dict,
    default_tree_sampling_dict,
    default_woody_debris_dict,
    fuel_analyst,
)


_EXAMPLE_DATA = Path(__file__).resolve().parents[2] / 'examples/data/Survey123_Data'
_WEIGHTED = ('ht', 'cbh', 'dcbh', 'fsg', 'crwn_dpth', 'flame_length', 'fire_intensity')
_SIX_CONPYRO_ENTRIES = (
    'conpyro_ht_ovrstry_live', 'conpyro_ht_midstry_live', 'conpyro_ht_midstry_dead',
    'conpyro_cbh_ovrstry', 'conpyro_cbh_midstry', 'conpyro_fsg',
)
_CONPYRO_CBD_ENTRIES = ('conpyro_cbd_ovrstry', 'conpyro_cbd_midstry')
_MIDSTORY_ENTRIES = (
    'conpyro_ht_midstry_live', 'conpyro_ht_midstry_dead', 'conpyro_cbh_midstry', 'conpyro_cbd_midstry',
)

# Hand-derived results of the _conpyro_trees() fixture (see that helper) for each metric
_CONPYRO_EXPECTED = {
    # live conifers: heights 10 (A) and 20 (B)
    'conpyro_ht_ovrstry_live': {'min': 10.0, 'max': 20.0, 'mean': 12.0, 'mean_bawtd': 15.0, 'mean_blend': 13.5},
    'conpyro_ht_midstry_live': {'min': 10.0, 'max': 20.0, 'mean': 12.0, 'mean_bawtd': 15.0, 'mean_blend': 13.5},
    # dead conifers: heights 6 (A-sized) and 12 (B-sized)
    'conpyro_ht_midstry_dead': {'min': 6.0, 'max': 12.0, 'mean': 7.2, 'mean_bawtd': 9.0, 'mean_blend': 8.1},
    # live conifers: CBH 4 (A) and 8 (B)
    'conpyro_cbh_ovrstry': {'min': 4.0, 'max': 8.0, 'mean': 4.8, 'mean_bawtd': 6.0, 'mean_blend': 5.4},
    'conpyro_cbh_midstry': {'min': 4.0, 'max': 8.0, 'mean': 4.8, 'mean_bawtd': 6.0, 'mean_blend': 5.4},
    # default conpyro_fsg uses the CBH of live conifers
    'conpyro_fsg': {'min': 4.0, 'max': 8.0, 'mean': 4.8, 'mean_bawtd': 6.0, 'mean_blend': 5.4},
}


def _cbd_trees(parent: str = 'p') -> list:
    """
    Build the CBD population fixture for one plot.

    Crown depths 4 and 8 m at 100 and 25 stems/ha (equal BA), CFL 0.1 and 0.2 kg/m2, and a third live
    conifer with no crown depth carrying 0.3 kg/m2. Summed CFL 0.6; standard mean depth
    (400 + 200) / 125 = 4.8 m -> CBD 0.125 kg/m3; BA-weighted mean depth (4 + 8) / 2 = 6 m -> CBD 0.100.

    :param parent: ParentGlobalID of the trees.
    :return: Tree records for _tree_df().
    """
    return [
        {'ParentGlobalID': parent, 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_crwn_dpth': 4.0,
         'tree_cfl_cnbe_ha': 0.1, 'tree_ht': 10.0, 'tree_cbh': 6.0},
        {'ParentGlobalID': parent, 'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_crwn_dpth': 8.0,
         'tree_cfl_cnbe_ha': 0.2, 'tree_ht': 20.0, 'tree_cbh': 12.0},
        {'ParentGlobalID': parent, 'tree_dbh': 10.0, 'tree_dens_ha': 50.0, 'tree_crwn_dpth': np.nan,
         'tree_cfl_cnbe_ha': 0.3, 'tree_ht': 9.0, 'tree_cbh': np.nan},
    ]


def _conpyro_trees() -> pd.DataFrame:
    """
    Build a plot of live and dead conifers that populates every ConPyro stand entry.

    Live: A (DBH 10, 100/ha, ht 10, CBH 4) and B (DBH 20, 25/ha, ht 20, CBH 8). Dead: the same sizes with
    heights 6 and 12 and no CBH. A live broadleaf (ht 30, CBH 25) is outside every live-conifer entry.

    :return: Tree records with BA per hectare.
    """
    return _tree_df([
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_ht': 10.0, 'tree_cbh': 4.0,
         'tree_crwn_dpth': 6.0, 'tree_cfl_cnbe_ha': 0.6},
        {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_ht': 20.0, 'tree_cbh': 8.0,
         'tree_crwn_dpth': 12.0, 'tree_cfl_cnbe_ha': 0.6},
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_ht': 6.0, 'tree_status': 'D'},
        {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_ht': 12.0, 'tree_status': 'D'},
        {'ParentGlobalID': 'p', 'tree_dbh': 15.0, 'tree_dens_ha': 100.0, 'tree_ht': 30.0, 'tree_cbh': 25.0,
         'tree_type': 'broadleaf'},
    ])


def _entry(att_source: str, metrics, summary=('total',), permutation: str = 'exact', units: str = 'm',
           classes: dict | None = None, override: bool = False) -> dict:
    """
    Build one stand-summary entry.

    :param att_source: Resolved attribute source.
    :param metrics: Requested metrics (any form the entry accepts).
    :param summary: Summary list.
    :param permutation: Summary permutation mode.
    :param units: Units label used in column names.
    :param classes: Optional size classes.
    :param override: Whether the entry writes a fixed-name column.
    :return: Stand-summary entry.
    """
    entry = {
        'att_source': att_source, 'override_field_name': override, 'summary': list(summary),
        'summary_permutation': permutation, 'metrics': metrics, 'units': units,
    }
    if classes is not None:
        entry['classes'] = classes
    return entry


def _issues(caplog, code: str) -> list:
    """
    Return the captured log records carrying one issue code.

    :param caplog: pytest log capture fixture.
    :param code: Issue code to select.
    :return: Matching log records.
    """
    return [record for record in caplog.records if getattr(record, 'issue_code', None) == code]


def _populated(name: str, metric: str) -> dict:
    """
    Return a default ConPyro entry with one metric and a size class that holds every tree.

    :param name: ConPyro stand attribute name.
    :param metric: The one requested metric.
    :return: Copied entry.
    """
    entry = deepcopy(default_conpyro_dict['stand_attributes'][name])
    entry['metrics'] = [metric]
    entry['classes'] = {'dbh': [0, float('inf')]}
    return entry


def _stand(tree_df: pd.DataFrame, params: dict, plot_ids=('p',)) -> tuple[pd.DataFrame, list]:
    """
    Aggregate tree records to stands as the Trees component does.

    :param tree_df: Tree records with values, density, and BA per hectare.
    :param params: Stand-summary entries.
    :param plot_ids: Parent GlobalIDs of the plot table.
    :return: Stand results indexed by GlobalID, and the generated column names.
    """
    tree_df = _calc_tree_weighted_attributes(tree_df.copy())
    plot_df = pd.DataFrame({'GlobalID': list(plot_ids)})
    result, columns = _calc_stand_attributes(plot_df, tree_df, params)
    return result.set_index('GlobalID'), columns


def _tree_df(rows: list) -> pd.DataFrame:
    """
    Build tree records with defaults: live conifer, no weighted values, no canopy fuel or branch load.

    BA per hectare is density x pi x (DBH / 200)^2, as in the pipeline.

    :param rows: Dictionaries of tree columns overriding the defaults.
    :return: Tree records.
    """
    defaults = {'tree_status': 'L', 'tree_type': 'conifer', 'tree_cfl_cnbe_ha': 0.0, 'tree_branches_cnbe_ha': 0.0,
                **{f'tree_{att}': np.nan for att in _WEIGHTED}}
    df = pd.DataFrame([{**defaults, **row} for row in rows])
    df['tree_ba_ha'] = df['tree_dens_ha'] * np.pi * (df['tree_dbh'] / 200) ** 2
    return df


def _worked_plots() -> dict:
    """
    Return the plan's worked fixture: one large tree, one small tree, and one 3-stem sapling record.

    :return: Plot specification for _write_trees_form().
    """
    return {'worked': {
        'trees': [(20.0, 20.0, 10.0, 'FDI'), (10.0, 10.0, 5.0, 'FDI')],
        'saplings': [(3, 2.0, 2.0, 1.0)],
    }}


def _write_trees_form(tmp_path: Path, plots: dict) -> Path:
    """
    Write a Trees form folder with given plots, based on the example form.

    Radii 11.28, 5.64 and 3.99 m: rounded areas 400, 100 and 50 m2, i.e. 25, 100 and 200 stems/ha per
    record. Every plot is untreated, uses the CWC protocol, and marks all classes present.

    :param tmp_path: Folder in which to create the form.
    :param plots: GlobalID -> {'trees': [(DBH, height, CBH, species)], 'saplings': [(count, DBH, height, CBH)]}.
    :return: Path of the written Trees form folder.
    """
    target = tmp_path / '3_Trees'
    shutil.copytree(_EXAMPLE_DATA / '3_Trees', target)
    parent_template = pd.read_csv(target / 'survey_0.csv').iloc[0]
    tree_source = pd.read_csv(target / 'tree_plot_2.csv')
    tree_template = tree_source.loc[tree_source.tree_status.eq('L') & tree_source.tree_dbh.notna()].iloc[0]
    sapling_template = pd.read_csv(target / 'sapling_1.csv').iloc[0]
    parents, tree_rows, sapling_rows = [], [], []
    for number, (global_id, spec) in enumerate(plots.items()):
        parent = parent_template.copy()
        parent[['ObjectID', 'GlobalID', 'plot_id', 'treatment_type', 'sampling_protocol']] = [
            number + 1, global_id, f'W{number}', 'untreated', 'CWC']
        parent[['tree_large_present', 'tree_small_present', 'sapling_present']] = 'Y'
        parent[['lgtree_plot_radius', 'smtree_plot_radius', 'sapling_plot_radius']] = [11.28, 5.64, 3.99]
        parents.append(parent)
        for dbh, ht, cbh, species in spec.get('trees', []):
            row = tree_template.copy()
            row['ObjectID'] = len(tree_rows) + 1
            row['GlobalID'] = f'{global_id}-tree-{len(tree_rows)}'
            row['ParentGlobalID'] = global_id
            row['tree_id'] = len(tree_rows) + 1
            row['tree_species'] = species
            row['tree_status'] = 'L'
            row[['tree_dbh', 'tree_ht', 'tree_cbh', 'tree_dcbh']] = [dbh, ht, cbh, np.nan]
            row[['tree_dcy_class_cnfr', 'tree_dcy_class_brdlf']] = [1, np.nan]
            row['tree_crwn_broken_top'] = 'N'
            row[['tree_bark_char_high', 'tree_bark_char_low', 'tree_bark_char_azim']] = np.nan
            tree_rows.append(row)
        for count, dbh, ht, cbh in spec.get('saplings', []):
            row = sapling_template.copy()
            row['ObjectID'] = len(sapling_rows) + 1
            row['GlobalID'] = f'{global_id}-sapling-{len(sapling_rows)}'
            row['ParentGlobalID'] = global_id
            row['sapling_species'] = 'FDI'
            row[['sapling_live_count', 'sapling_live_dbh', 'sapling_live_ht', 'sapling_live_cbh']] = [
                count, dbh, ht, cbh]
            row[['sapling_dead_count', 'sapling_dead_dbh', 'sapling_dead_ht']] = [0, np.nan, np.nan]
            sapling_rows.append(row)
    pd.DataFrame(parents).to_csv(target / 'survey_0.csv', index=False)
    pd.DataFrame(tree_rows, columns=tree_source.columns).to_csv(target / 'tree_plot_2.csv', index=False)
    sapling_columns = pd.read_csv(_EXAMPLE_DATA / '3_Trees/sapling_1.csv', nrows=0).columns
    pd.DataFrame(sapling_rows, columns=sapling_columns).to_csv(target / 'sapling_1.csv', index=False)
    return target


def test_all_seven_weighted_sources_accept_every_mean_metric_in_one_entry() -> None:
    # Values 4 (tree A) and 8 (tree B): standard 0.8 * 4 + 0.2 * 8 = 4.8, BA-weighted 6, blend (4.8 + 6) / 2 = 5.4
    rows = [{'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0},
            {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': 25.0}]
    for row, value in zip(rows, (4.0, 8.0)):
        row.update({f'tree_{att}': value for att in _WEIGHTED})
    params = {('crown_depth' if att == 'crwn_dpth' else att):
              _entry(att, ['min', 'max', 'mean', 'mean_bawtd', 'mean_blend']) for att in _WEIGHTED}

    result, columns = _stand(_tree_df(rows), params)

    for name in params:
        assert result.loc['p', f'stand_{name}_m_min'] == pytest.approx(4.0)
        assert result.loc['p', f'stand_{name}_m_max'] == pytest.approx(8.0)
        assert result.loc['p', f'stand_{name}_m_mean'] == pytest.approx(4.8)
        assert result.loc['p', f'stand_{name}_m_mean_bawtd'] == pytest.approx(6.0)
        assert result.loc['p', f'stand_{name}_m_mean_blend'] == pytest.approx(5.4)
    assert len(columns) == 5 * len(_WEIGHTED)


def test_cbd_all_invalid_request_through_direct_process_trees_warns_once(tmp_path, caplog) -> None:
    form = _write_trees_form(tmp_path, _worked_plots())
    params = {'cbd': _entry('cbd', ['sum'], units='kgpm3')}
    snapshot = deepcopy(params)
    caplog.set_level(logging.WARNING)

    result, _, _ = trees.process_trees(str(form), str(tmp_path / 'out'), 'Byram', params, False)

    assert params == snapshot
    stand_columns = [column for column in result if column.startswith('stand_cbd')]
    assert stand_columns == ['stand_cbd_kgpm3_mean_bawtd']
    # Summed tree canopy fuel load over the BA-weighted mean of the live crown depths 10, 5 and 1 m
    # (BA/ha 0.25 pi, 0.25 pi and 0.06 pi): (2.5 + 1.25 + 0.06) / 0.56 = 381/56 m
    load = pd.read_csv(tmp_path / 'out/tree_plot_2.csv')['tree_cfl_cnbe_ha'].sum()
    assert load > 0
    assert result['stand_cbd_kgpm3_mean_bawtd'].iloc[0] == pytest.approx(load / (381 / 56))
    assert len(_issues(caplog, 'fixed_metrics_overridden')) == 1


def test_cbd_is_not_masked_by_a_retained_dead_stem_unlike_ordinary_means() -> None:
    rows = _cbd_trees() + [
        # Retained dead stem whose expansion failed: no density, no crown depth, no load
        {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': np.nan, 'tree_ht': 15.0,
         'tree_status': 'D', 'tree_cfl_cnbe_ha': np.nan, '_retained_dead_tree': True},
    ]
    tree_df = _tree_df(rows)
    tree_df['_retained_dead_tree'] = tree_df['_retained_dead_tree'].fillna(False).astype(bool)
    params = {
        'cbd': _entry('cbd', ['mean', 'mean_bawtd'], units='kgpm3'),
        'ht': _entry('ht', ['mean', 'mean_bawtd'], summary=('total', 'live'), permutation='exact'),
    }

    result, _ = _stand(tree_df, params)

    assert result.loc['p', 'stand_cbd_kgpm3_mean'] == pytest.approx(0.125)
    assert result.loc['p', 'stand_cbd_kgpm3_mean_bawtd'] == pytest.approx(0.100)
    # The retained stem's unknown height product masks the ordinary means of its subsets only
    assert result.loc['p', ['stand_ht_m_mean', 'stand_ht_m_mean_bawtd']].isna().all()
    # Live heights 10, 20, 9 at 100, 25, 50 stems/ha: (1000 + 500 + 450) / 175 = 78/7
    assert result.loc['p', 'stand_ht_m_live_mean'] == pytest.approx(78 / 7)
    # BA/ha 0.25 pi, 0.25 pi, 0.125 pi: (2.5 + 5 + 1.125) / 0.625 = 13.8
    assert result.loc['p', 'stand_ht_m_live_mean_bawtd'] == pytest.approx(13.8)


@pytest.mark.parametrize('metrics', ['omit', None, []])
def test_cbd_legacy_empty_forms_give_the_ba_weighted_value_silently(caplog, metrics) -> None:
    entry = _entry('cbd', metrics, units='kgpm3')
    if metrics == 'omit':
        del entry['metrics']
    params = {'cbd': entry}
    snapshot = deepcopy(params)
    caplog.set_level(logging.WARNING)

    assert _enforce_fixed_stand_summary_metrics(params)['cbd']['metrics'] == ['mean_bawtd']
    result, columns = _stand(_tree_df(_cbd_trees()), params)

    assert columns == ['stand_cbd_kgpm3_mean_bawtd']
    assert result.loc['p', 'stand_cbd_kgpm3_mean_bawtd'] == pytest.approx(0.100)
    assert params == snapshot
    assert not caplog.records


def test_cbd_mixed_request_keeps_valid_metrics_and_warns_once(caplog) -> None:
    params = {'cbd': _entry('cbd', ['mean', 'sum', 'max'], units='kgpm3')}
    caplog.set_level(logging.WARNING)

    assert _enforce_fixed_stand_summary_metrics(params)['cbd']['metrics'] == ['mean']
    assert len(_issues(caplog, 'fixed_metrics_overridden')) == 1
    caplog.clear()
    result, columns = _stand(_tree_df(_cbd_trees()), params)

    assert columns == ['stand_cbd_kgpm3_mean']
    assert result.loc['p', 'stand_cbd_kgpm3_mean'] == pytest.approx(0.125)
    assert len(_issues(caplog, 'fixed_metrics_overridden')) == 1


def test_cbd_population_sums_all_load_but_averages_only_known_depths() -> None:
    params = {'cbd': _entry('cbd', ['mean', 'mean_bawtd'], units='kgpm3')}

    result, columns = _stand(_tree_df(_cbd_trees()), params)

    assert columns == ['stand_cbd_kgpm3_mean', 'stand_cbd_kgpm3_mean_bawtd']
    assert result.loc['p', 'stand_cbd_kgpm3_mean'] == pytest.approx(0.6 / 4.8)  # 0.125 kg/m3
    assert result.loc['p', 'stand_cbd_kgpm3_mean_bawtd'] == pytest.approx(0.6 / 6.0)  # 0.100 kg/m3


@pytest.mark.parametrize(('requested', 'kept'), [
    (['mean_blend'], ['mean_bawtd']),
    (['mean', 'mean_blend'], ['mean']),
    (['mean_blend', 'mean_bawtd', 'mean'], ['mean_bawtd', 'mean']),
])
def test_cbd_rejects_mean_blend_with_one_warning(caplog, requested, kept) -> None:
    params = {'cbd': _entry('cbd', requested, units='kgpm3')}
    snapshot = deepcopy(params)
    caplog.set_level(logging.WARNING)

    assert _enforce_fixed_stand_summary_metrics(params)['cbd']['metrics'] == kept
    assert len(_issues(caplog, 'fixed_metrics_overridden')) == 1
    caplog.clear()
    result, columns = _stand(_tree_df(_cbd_trees()), params)

    assert columns == [f'stand_cbd_kgpm3_{metric}' for metric in kept]
    expected = {'mean': 0.125, 'mean_bawtd': 0.100}
    for metric in kept:
        assert result.loc['p', f'stand_cbd_kgpm3_{metric}'] == pytest.approx(expected[metric])
    assert len(_issues(caplog, 'fixed_metrics_overridden')) == 1
    assert params == snapshot


def test_cbd_renamed_entry_with_an_invalid_request_keeps_the_ba_weighted_value(caplog) -> None:
    params = {'canopy_density': _entry('cbd', ['sum'], units='kgpm3')}
    caplog.set_level(logging.WARNING)

    result, columns = _stand(_tree_df(_cbd_trees()), params)

    assert columns == ['stand_canopy_density_kgpm3_mean_bawtd']
    assert result.loc['p', 'stand_canopy_density_kgpm3_mean_bawtd'] == pytest.approx(0.100)
    issues = _issues(caplog, 'fixed_metrics_overridden')
    assert len(issues) == 1 and 'canopy_density' in issues[0].getMessage()
    assert params['canopy_density']['metrics'] == ['sum']


@pytest.mark.integration
def test_cbd_sum_request_through_fuel_analyst_warns_once(tmp_path, caplog) -> None:
    source = tmp_path / 'inputs'
    shutil.copytree(_EXAMPLE_DATA, source)
    plot_path = source / '1_Plot_Attributes/survey_0.csv'
    plots = pd.read_csv(plot_path)
    plots['form_select'] = 'trees'
    plots.to_csv(plot_path, index=False)
    summary = deepcopy(default_stand_summary_dict)
    summary['cbd']['metrics'] = ['sum']
    snapshot = deepcopy(summary)
    caplog.set_level(logging.WARNING)

    fuel_analyst(str(source), str(tmp_path / 'out'), 'Byram', stand_summary_params=summary)

    assert summary == snapshot
    master = pd.read_csv(tmp_path / 'out/master_fuel_df.csv', low_memory=False)
    cbd_columns = [column for column in master if column.startswith('stand_cbd_')]
    # live, conifer and live_conifer, each whole and in the two DBH classes, BA-weighted only
    assert len(cbd_columns) == 9
    assert all(column.endswith('_mean_bawtd') for column in cbd_columns)
    assert len(_issues(caplog, 'fixed_metrics_overridden')) == 1


def test_cbd_zero_load_missing_depth_and_zero_denominator_are_independent() -> None:
    rows = [
        # Zero load with valid depths: CBD is 0 for both weightings
        {'ParentGlobalID': 'zero_load', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_crwn_dpth': 4.0},
        {'ParentGlobalID': 'zero_load', 'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_crwn_dpth': 8.0},
        # Load but no tree with a crown depth: missing
        {'ParentGlobalID': 'no_depth', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_cfl_cnbe_ha': 0.3},
        # Load, and a crown depth only on a zero-weight tree: zero denominator, missing
        {'ParentGlobalID': 'zero_weight', 'tree_dbh': 10.0, 'tree_dens_ha': 0.0, 'tree_crwn_dpth': 8.0},
        {'ParentGlobalID': 'zero_weight', 'tree_dbh': 10.0, 'tree_dens_ha': 50.0, 'tree_cfl_cnbe_ha': 0.3},
    ]
    params = {'cbd': _entry('cbd', ['mean', 'mean_bawtd'], units='kgpm3')}

    result, _ = _stand(_tree_df(rows), params, ('zero_load', 'no_depth', 'zero_weight', 'no_trees'))

    for metric in ('mean', 'mean_bawtd'):
        column = f'stand_cbd_kgpm3_{metric}'
        assert result.loc['zero_load', column] == 0.0
        assert result.loc[['no_depth', 'zero_weight', 'no_trees'], column].isna().all()


def test_combined_live_conifer_subset_excludes_broadleaf_and_dead_trees() -> None:
    tree_df = _tree_df([
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_cbh': 4.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_cbh': 8.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_cbh': 50.0, 'tree_type': 'broadleaf'},
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_cbh': 50.0, 'tree_status': 'D'},
    ])
    params = {'cbh': _entry('cbh', ['mean', 'mean_bawtd'], summary=('live', 'conifer'), permutation='combined')}

    result, columns = _stand(tree_df, params)

    assert columns == ['stand_cbh_m_live_conifer_mean', 'stand_cbh_m_live_conifer_mean_bawtd']
    assert result.loc['p', 'stand_cbh_m_live_conifer_mean'] == pytest.approx(4.8)
    assert result.loc['p', 'stand_cbh_m_live_conifer_mean_bawtd'] == pytest.approx(6.0)


@pytest.mark.parametrize('name', _CONPYRO_CBD_ENTRIES)
@pytest.mark.parametrize(('metric', 'expected'), [('mean', 0.125), ('mean_bawtd', 0.100)])
def test_conpyro_cbd_entries_accept_each_mean(caplog, name, metric, expected) -> None:
    params = {name: _populated(name, metric)}
    caplog.set_level(logging.WARNING)

    assert _enforce_fixed_stand_summary_metrics(params)[name]['metrics'] == [metric]
    result, columns = _stand(_tree_df(_cbd_trees()), params)

    assert columns == [name]
    assert result.loc['p', name] == pytest.approx(expected)
    assert not caplog.records


@pytest.mark.parametrize('name', _CONPYRO_CBD_ENTRIES)
@pytest.mark.parametrize(('requested', 'warned'), [
    (['mean', 'mean_bawtd'], True), (['sum'], True), (['max'], True), (['mean_blend'], True), ([], False),
    (None, False),
])
def test_conpyro_cbd_entries_fall_back_to_ba_weighted(caplog, name, requested, warned) -> None:
    params = {name: {**_populated(name, 'mean'), 'metrics': requested}}
    caplog.set_level(logging.WARNING)

    result = _enforce_fixed_stand_summary_metrics(params)

    assert result[name]['metrics'] == ['mean_bawtd']
    assert len(_issues(caplog, 'single_metric_overridden')) == int(warned)
    assert not _issues(caplog, 'fixed_metrics_overridden')


def test_conpyro_default_midstory_bins_stay_empty() -> None:
    params = deepcopy(default_conpyro_dict['stand_attributes'])
    snapshot = deepcopy(params)

    for metric in ('mean', 'mean_bawtd', 'mean_blend'):
        for name in _MIDSTORY_ENTRIES:
            # The CBD entry accepts only the two means
            params[name]['metrics'] = ['mean_bawtd' if metric == 'mean_blend' and 'cbd' in name else metric]
        result, _ = _stand(_conpyro_trees(), params)
        assert result.loc['p', list(_MIDSTORY_ENTRIES)].isna().all()
        # The default overstory entries hold every live conifer: the height BA-weighted, (10 + 20) / 2 = 15 m, the
        # CBH the standard mean, 0.8 * 4 + 0.2 * 8 = 4.8 m, and the CBH-proxy FSG blended, (4.8 + 6) / 2 = 5.4 m
        assert result.loc['p', 'conpyro_ht_ovrstry_live'] == pytest.approx(15.0)
        assert result.loc['p', 'conpyro_cbh_ovrstry'] == pytest.approx(4.8)
        assert result.loc['p', 'conpyro_fsg'] == pytest.approx(5.4)
    for metric in ('min', 'max'):
        for name in _MIDSTORY_ENTRIES[:3]:
            params[name]['metrics'] = [metric]
        result, _ = _stand(_conpyro_trees(), params)
        assert result.loc['p', list(_MIDSTORY_ENTRIES[:3])].isna().all()
    assert deepcopy(default_conpyro_dict['stand_attributes']) == snapshot


def test_conpyro_fixed_name_entry_keeps_the_last_class_value() -> None:
    entry = _populated('conpyro_ht_ovrstry_live', 'mean')
    entry['classes'] = {'dbh': [0, 15, float('inf')]}
    params = {'conpyro_ht_ovrstry_live': entry}

    result, columns = _stand(_conpyro_trees(), params)

    # Written for the whole subset, then DBH 0-15 (tree A), then DBH 15+ (tree B, 20 m) last
    assert columns == ['conpyro_ht_ovrstry_live']
    assert result.loc['p', 'conpyro_ht_ovrstry_live'] == pytest.approx(20.0)
    assert not any(column.startswith('stand_') for column in result.columns)


@pytest.mark.parametrize('name', _SIX_CONPYRO_ENTRIES)
@pytest.mark.parametrize('metric', ['min', 'max', 'mean', 'mean_bawtd', 'mean_blend'])
def test_conpyro_six_entries_accept_each_metric(caplog, name, metric) -> None:
    params = {name: _populated(name, metric)}
    caplog.set_level(logging.WARNING)

    assert _enforce_fixed_stand_summary_metrics(params)[name]['metrics'] == [metric]
    result, columns = _stand(_conpyro_trees(), params)

    assert columns == [name]
    assert result.loc['p', name] == pytest.approx(_CONPYRO_EXPECTED[name][metric])
    assert not caplog.records


@pytest.mark.integration
def test_custom_fixed_name_source_without_means_is_rejected_before_processing_with_a_report(tmp_path,
                                                                                            caplog) -> None:
    summary = deepcopy(default_stand_summary_dict)
    summary['model_dbh'] = _entry('dbh', ['mean'], units='cm', override=True)
    snapshot = deepcopy(summary)
    out_dir = tmp_path / 'out'
    caplog.set_level(logging.WARNING)

    # The shared rules reject the entry on their own, so the pipeline pre-check catches it
    with pytest.raises(stand_summary_metrics.StandSummaryMetricError):
        _enforce_fixed_stand_summary_metrics({'model_dbh': summary['model_dbh']})
    caplog.clear()

    with pytest.raises(stand_summary_metrics.StandSummaryMetricError):
        fuel_analyst(str(_EXAMPLE_DATA), str(out_dir), 'Byram', stand_summary_params=summary)

    issues = _issues(caplog, 'model_field_metric_unsupported')
    assert len(issues) == 1 and issues[0].levelno == logging.ERROR
    errors = pd.read_csv(out_dir / 'fuelanalyst_errors.csv', low_memory=False)
    text = ' '.join(errors['Trees'].astype(str))
    assert "[ERROR] Stand attribute 'model_dbh' (att_source 'dbh')" in text
    # Rejected before any processing: no output tables were written
    assert not (out_dir / 'master_fuel_df.csv').exists()
    assert summary == snapshot


@pytest.mark.parametrize('metric', ['mean', 'mean_bawtd', 'mean_blend'])
def test_custom_fixed_name_source_without_means_raises(caplog, metric) -> None:
    params = {'model_dbh': _entry('dbh', [metric], units='cm', override=True)}
    caplog.set_level(logging.WARNING)

    with pytest.raises(stand_summary_metrics.StandSummaryMetricError):
        _stand(_conpyro_trees(), params)

    assert len(_issues(caplog, 'model_field_metric_unsupported')) == 1


@pytest.mark.parametrize('metric', ['mean', 'mean_bawtd', 'mean_blend'])
def test_custom_source_mean_is_skipped_with_one_diagnostic_beside_a_supported_alias(caplog, metric) -> None:
    params = {
        'dbh_stats': _entry('dbh', ['max', metric], summary=('total', 'live', 'conifer'), permutation='all',
                            units='cm'),
        'height_alias': _entry('ht', ['max', metric]),
    }
    snapshot = deepcopy(params)
    caplog.set_level(logging.WARNING)

    result, columns = _stand(_conpyro_trees(), params)

    dbh_columns = [column for column in columns if column.startswith('stand_dbh_stats')]
    assert dbh_columns and all(column.endswith('_max') for column in dbh_columns)
    assert result.loc['p', 'stand_dbh_stats_cm_max'] == pytest.approx(20.0)
    # All five trees: heights 10, 20, 6, 12, 30 at 100, 25, 100, 25, 100 stems/ha; BA/ha 0.25, 0.25, 0.25,
    # 0.25 and 0.5625 pi
    means = {'mean': (1000 + 500 + 600 + 300 + 3000) / 350,
             'mean_bawtd': (0.25 * (10 + 20 + 6 + 12) + 0.5625 * 30) / 1.5625}
    means['mean_blend'] = (means['mean'] + means['mean_bawtd']) / 2
    expected = means[metric]
    assert result.loc['p', 'stand_height_alias_m_max'] == pytest.approx(30.0)
    assert result.loc['p', f'stand_height_alias_m_{metric}'] == pytest.approx(expected)
    issues = _issues(caplog, 'unsupported_stand_metric')
    assert len(issues) == 1 and 'dbh_stats' in issues[0].getMessage()
    assert params == snapshot


def test_default_dictionaries_keep_their_stand_headers_and_request_mean_blend_only_in_conpyro_fsg() -> None:
    params = {**deepcopy(default_stand_summary_dict), **deepcopy(default_conpyro_dict['stand_attributes'])}
    # Only the ConPyro FSG entry defaults to the blend; the two ConPyro CBH entries default to the standard mean,
    # and the stand summary requests no blend
    blended = [name for name, entry in params.items()
               if 'mean_blend' in stand_summary_metrics.normalize_metrics(entry.get('metrics'))]
    assert blended == ['conpyro_fsg']
    for name in ('conpyro_cbh_ovrstry', 'conpyro_cbh_midstry'):
        assert stand_summary_metrics.normalize_metrics(params[name]['metrics']) == ['mean']
    tree_df = _conpyro_trees()
    for column in ('foliage', 'wood', 'bark'):
        tree_df[f'tree_{column}_cnbe_ha'] = 0.0
    tree_df[['tree_foliage_fofem', 'tree_branches_fofem']] = 0.0

    _, columns = _stand(tree_df, params)

    # Recorded from the defaults at 65fd882, before mean_blend existed: 534 headers in this order. The blended
    # ConPyro entries write fixed-name columns that do not carry their metric, so the headers are unchanged
    assert not any(column.endswith('_mean_blend') for column in columns)
    assert len(columns) == 534
    assert hashlib.sha256('\n'.join(columns).encode()).hexdigest() == (
        'a303afbb2a07b614b18b92cc9f4a045c27e766293d6efe3636ffc5c3728bbb27')


def test_dbh_classes_split_at_lower_inclusive_boundaries_and_skip_trees_outside_the_bin() -> None:
    # BA/ha: DBH 5 at 400/ha, DBH 10 at 100/ha and DBH 20 at 25/ha are 0.25 pi; DBH 15 at 100/ha is 0.5625 pi
    tree_df = _tree_df([
        {'ParentGlobalID': 'p', 'tree_dbh': 5.0, 'tree_dens_ha': 400.0, 'tree_ht': 4.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_ht': 10.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 15.0, 'tree_dens_ha': 100.0, 'tree_ht': 14.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_ht': 20.0},
    ])
    params = {
        'ht': _entry('ht', ['mean', 'mean_bawtd'], classes={'dbh': [0, 10, 20, float('inf')]}),
        'ht_window': _entry('ht', ['mean', 'mean_bawtd'], classes={'dbh': [8, 12]}),
    }

    result, _ = _stand(tree_df, params)
    row = result.loc['p']

    # Whole stand: (1600 + 1000 + 1400 + 500) / 625 and (1 + 2.5 + 7.875 + 5) / 1.3125
    assert row['stand_ht_m_mean'] == pytest.approx(7.2)
    assert row['stand_ht_m_mean_bawtd'] == pytest.approx(262 / 21)
    assert row['stand_ht_m_dbh0-10_mean'] == pytest.approx(4.0)
    assert row['stand_ht_m_dbh0-10_mean_bawtd'] == pytest.approx(4.0)
    # DBH 10 (on the boundary) and 15: (1000 + 1400) / 200 and (2.5 + 7.875) / 0.8125
    assert row['stand_ht_m_dbh10-20_mean'] == pytest.approx(12.0)
    assert row['stand_ht_m_dbh10-20_mean_bawtd'] == pytest.approx(166 / 13)
    assert row['stand_ht_m_dbh20plus_mean'] == pytest.approx(20.0)
    assert row['stand_ht_m_dbh20plus_mean_bawtd'] == pytest.approx(20.0)
    # Only the DBH 10 tree is inside 8-12 cm
    assert row['stand_ht_window_m_dbh8-12_mean'] == pytest.approx(10.0)
    assert row['stand_ht_window_m_dbh8-12_mean_bawtd'] == pytest.approx(10.0)


def test_duplicate_tree_index_labels_give_the_same_stand_values() -> None:
    # Two plots built separately and concatenated without ignore_index, as a direct caller might
    first = _tree_df(_cbd_trees('p') + [
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_ht': 6.0, 'tree_status': 'D'}])
    second = _tree_df(_cbd_trees('q'))
    params = {
        'ht': _entry('ht', ['min', 'max', 'mean', 'mean_bawtd'], summary=('live', 'dead'), permutation='all'),
        'cbd': _entry('cbd', ['mean', 'mean_bawtd'], units='kgpm3'),
        'cfl': _entry('cfl', ['sum'], units='kgpm2'),
    }
    unique = _calc_tree_weighted_attributes(pd.concat([first, second], ignore_index=True))
    duplicated = unique.set_axis(list(range(len(first))) + list(range(len(second))))
    for frame in (unique, duplicated):
        # A retained dead stem makes the retained-stem mask take part in the sums
        frame['_retained_dead_tree'] = frame['tree_status'].eq('D')
    plot_df = pd.DataFrame({'GlobalID': ['p', 'q']})
    assert not duplicated.index.is_unique

    expected, expected_columns = _calc_stand_attributes(plot_df.copy(), unique, params)
    result, columns = _calc_stand_attributes(plot_df.copy(), duplicated, params)

    assert columns == expected_columns
    pd.testing.assert_frame_equal(result, expected)
    # Hand check: standard mean of the live heights 10, 20, 9 at 100, 25, 50 stems/ha
    assert result.set_index('GlobalID').loc['q', 'stand_ht_m_live_mean'] == pytest.approx(1950 / 175)


def test_empty_classes_zero_only_groups_and_all_missing_values_are_missing() -> None:
    tree_df = _tree_df([
        # Valid trees only above 5 cm, so the 0-5 cm class is empty
        {'ParentGlobalID': 'valid', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_ht': 10.0},
        # Every tree carries zero weight
        {'ParentGlobalID': 'zero', 'tree_dbh': 10.0, 'tree_dens_ha': 0.0, 'tree_ht': 10.0},
        {'ParentGlobalID': 'zero', 'tree_dbh': 20.0, 'tree_dens_ha': 0.0, 'tree_ht': 20.0},
        # No tree has a value
        {'ParentGlobalID': 'unvalued', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0},
        # Sampling-invalid parent: per-area weights masked as missing
        {'ParentGlobalID': 'sampling', 'tree_dbh': 10.0, 'tree_dens_ha': np.nan, 'tree_ht': 10.0},
    ])
    params = {'ht': _entry('ht', ['mean', 'mean_bawtd'], classes={'dbh': [0, 5, float('inf')]})}

    result, _ = _stand(tree_df, params, ('valid', 'zero', 'unvalued', 'sampling', 'no_trees'))

    for metric in ('mean', 'mean_bawtd'):
        assert result.loc['valid', f'stand_ht_m_{metric}'] == pytest.approx(10.0)
        assert np.isnan(result.loc['valid', f'stand_ht_m_dbh0-5_{metric}'])
        for plot in ('zero', 'unvalued', 'sampling', 'no_trees'):
            assert np.isnan(result.loc[plot, f'stand_ht_m_{metric}'])
            assert np.isnan(result.loc[plot, f'stand_ht_m_dbh5plus_{metric}'])


def test_enforcement_aliases_duplicates_conflicts_and_warning_counts(caplog) -> None:
    params = {
        'my_cbd': _entry('cbd', ['mean', 'mean', 'mean_bawtd', 'mean_bawtd'], units='kgpm3'),
        'my_cfl': _entry('cfl', ['mean'], units='kgpm2'),
        'height_alias': _entry('ht', ['mean_bawtd', 'mean']),
        'conpyro_fsg': {**_populated('conpyro_fsg', 'mean'), 'metrics': ['mean', 'mean']},
        'conpyro_cbh_ovrstry': {**_populated('conpyro_cbh_ovrstry', 'mean'), 'metrics': ['mean', 'mean_bawtd']},
        # An additive source substituted into a CBD entry keeps its sum-only rule
        'conpyro_cbd_ovrstry': {**_populated('conpyro_cbd_ovrstry', 'mean'), 'att_source': 'cfl'},
        'conpyro_cbd_midstry': {**_populated('conpyro_cbd_midstry', 'mean'), 'metrics': 'mean'},
    }
    snapshot = deepcopy(params)
    caplog.set_level(logging.WARNING)

    result = _enforce_fixed_stand_summary_metrics(params)

    assert {name: entry['metrics'] for name, entry in result.items()} == {
        'my_cbd': ['mean', 'mean_bawtd'],
        'my_cfl': ['sum'],
        'height_alias': ['mean_bawtd', 'mean'],
        'conpyro_fsg': ['mean'],
        'conpyro_cbh_ovrstry': ['mean_bawtd'],
        'conpyro_cbd_ovrstry': ['sum'],
        'conpyro_cbd_midstry': ['mean'],
    }
    assert result['height_alias'] is params['height_alias']
    fixed = _issues(caplog, 'fixed_metrics_overridden')
    single = _issues(caplog, 'single_metric_overridden')
    assert sorted(record.getMessage().split("'")[1] for record in fixed) == ['conpyro_cbd_ovrstry', 'my_cfl']
    assert [record.getMessage().split("'")[1] for record in single] == ['conpyro_cbh_ovrstry']
    assert all(record.levelno == logging.WARNING for record in fixed + single)
    assert params == snapshot

    # Rechecking the normalized dictionary in the Trees component is silent
    caplog.clear()
    _stand(_conpyro_trees(), result)
    assert not _issues(caplog, 'fixed_metrics_overridden') and not _issues(caplog, 'single_metric_overridden')

    # A direct call normalizes the same way and reports each override once
    caplog.clear()
    _stand(_conpyro_trees(), params)
    assert len(_issues(caplog, 'fixed_metrics_overridden')) == 2
    assert len(_issues(caplog, 'single_metric_overridden')) == 1
    assert params == snapshot


def test_enforcement_keeps_an_extreme_from_a_custom_model_source(caplog) -> None:
    params = {'conpyro_fsg': {**_populated('conpyro_fsg', 'max'), 'att_source': 'dbh'}}
    caplog.set_level(logging.WARNING)

    assert _enforce_fixed_stand_summary_metrics(params)['conpyro_fsg']['metrics'] == ['max']
    result, _ = _stand(_conpyro_trees(), params)

    # Largest live conifer DBH
    assert result.loc['p', 'conpyro_fsg'] == pytest.approx(20.0)
    assert not caplog.records


@pytest.mark.parametrize(('name', 'requested'), [
    ('conpyro_fsg', ['mean_bawtd']), ('conpyro_fsg', ['mean']), ('conpyro_fsg', ['mean_blend']),
    ('conpyro_cbd_ovrstry', ['mean_bawtd']), ('conpyro_cbd_ovrstry', ['mean_blend']),
])
def test_enforcement_rejects_a_model_entry_whose_source_cannot_supply_a_mean(caplog, name, requested) -> None:
    params = {name: {**_populated(name, 'mean'), 'att_source': 'dbh', 'metrics': requested}}
    caplog.set_level(logging.WARNING)

    with pytest.raises(stand_summary_metrics.StandSummaryMetricError):
        _enforce_fixed_stand_summary_metrics(params)

    assert len(_issues(caplog, 'model_field_metric_unsupported')) == 1


def test_excluded_plot_and_invalid_dbh_records_through_process_trees(tmp_path) -> None:
    plots = {
        **_worked_plots(),
        # A species missing from tree_parameters.csv leaves the plot out of the tree calculations
        'excluded': {'trees': [(20.0, 20.0, 10.0, 'FDI'), (10.0, 10.0, 5.0, 'UNLISTED_TEST_SPECIES')]},
        # Zero and missing DBH records beside a valid large tree
        'invalid_dbh': {'trees': [(20.0, 20.0, 10.0, 'FDI'), (0.0, 30.0, 10.0, 'FDI'), (np.nan, 40.0, 10.0, 'FDI')]},
    }
    form = _write_trees_form(tmp_path, plots)
    params = {'ht': _entry('ht', ['mean', 'mean_bawtd', 'mean_blend'])}

    result, _, master = trees.process_trees(str(form), str(tmp_path / 'out'), 'Byram', params, False)
    result = result.set_index('GlobalID')

    assert result.loc['worked', 'stand_ht_m_mean'] == pytest.approx(108 / 29)
    assert result.loc['worked', 'stand_ht_m_mean_bawtd'] == pytest.approx(381 / 28)
    assert result.loc['worked', 'stand_ht_m_mean_blend'] == pytest.approx((108 / 29 + 381 / 28) / 2)
    assert result.loc['excluded', ['stand_ht_m_mean', 'stand_ht_m_mean_bawtd', 'stand_ht_m_mean_blend']].isna().all()
    # The invalid records keep zero density after validation and add no weight to either mean
    invalid_id = result.loc['invalid_dbh', 'unique_id']
    invalid_trees = master.loc[master['unique_id'].eq(invalid_id)].sort_values('ht')
    assert invalid_trees['ht'].tolist() == [20.0, 30.0, 40.0]
    assert invalid_trees['dens_ha'].tolist() == [25.0, 0.0, 0.0]
    assert result.loc['invalid_dbh', 'stand_ht_m_mean'] == pytest.approx(20.0)
    assert result.loc['invalid_dbh', 'stand_ht_m_mean_bawtd'] == pytest.approx(20.0)
    assert result.loc['invalid_dbh', 'stand_ht_m_mean_blend'] == pytest.approx(20.0)


@pytest.mark.parametrize(('burned_plot_ids', 'flame', 'intensity_share'), [
    # Burned plot: the charred tree A (1.8 m flames) and the uncharred tree B (0) are both trees of the stand
    ({'burned'}, {'mean': 0.8 * 1.8, 'mean_bawtd': 0.9}, {'mean': 0.8, 'mean_bawtd': 0.5}),
    # Legacy path without a treatment column: tree B stays missing, so only tree A carries weight
    (None, {'mean': 1.8, 'mean_bawtd': 1.8}, {'mean': 1.0, 'mean_bawtd': 1.0}),
])
def test_fire_attribute_means_follow_burned_plot_rules(burned_plot_ids, flame, intensity_share) -> None:
    tree_df = _tree_df([
        {'ParentGlobalID': plot, 'tree_dbh': dbh, 'tree_dens_ha': dens, 'tree_ht': 10.0, 'tree_bark_char_high': char}
        for plot in ('burned', 'unburned') for dbh, dens, char in ((10.0, 100.0, 1.0), (20.0, 25.0, np.nan))
    ])
    tree_df = _calc_tree_fire_attributes(tree_df, 'Byram', burned_plot_ids)
    params = {att: _entry(att, ['mean', 'mean_bawtd', 'mean_blend'], units=units)
              for att, units in (('flame_length', 'm'), ('fire_intensity', 'kWpm'))}
    # The blend averages the two means
    flame = {**flame, 'mean_blend': (flame['mean'] + flame['mean_bawtd']) / 2}
    intensity_share = {**intensity_share,
                       'mean_blend': (intensity_share['mean'] + intensity_share['mean_bawtd']) / 2}

    result, _ = _stand(tree_df, params, ('burned', 'unburned'))

    # Byram (1959): I = (L / 0.0775)^(1 / 0.46) for tree A's 1.8 m flame length
    intensity_a = (1.8 / 0.0775) ** (1 / 0.46)
    for metric in ('mean', 'mean_bawtd', 'mean_blend'):
        assert result.loc['burned', f'stand_flame_length_m_{metric}'] == pytest.approx(flame[metric])
        assert result.loc['burned', f'stand_fire_intensity_kWpm_{metric}'] == pytest.approx(
            intensity_share[metric] * intensity_a)
        unburned = result.loc['unburned', [f'stand_flame_length_m_{metric}', f'stand_fire_intensity_kWpm_{metric}']]
        if burned_plot_ids is None:
            assert unburned.tolist() == pytest.approx([1.8, intensity_a])
        else:
            assert unburned.isna().all()


@pytest.mark.integration
def test_mean_blend_is_missing_when_either_mean_is_missing() -> None:
    rows = [
        # Both means 4.8 and 6: blend 5.4
        {'ParentGlobalID': 'both', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_ht': 4.0},
        {'ParentGlobalID': 'both', 'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_ht': 8.0},
        # No DBH, so no BA: the standard mean is 4 but the BA-weighted mean is missing
        {'ParentGlobalID': 'no_ba', 'tree_dbh': np.nan, 'tree_dens_ha': 100.0, 'tree_ht': 4.0},
        # Density missing but BA set: the BA-weighted mean is 8 but the standard mean is missing
        {'ParentGlobalID': 'no_dens', 'tree_dbh': 20.0, 'tree_dens_ha': np.nan, 'tree_ht': 8.0},
        # No tree has a value: both means missing
        {'ParentGlobalID': 'unvalued', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0},
    ]
    tree_df = _tree_df(rows)
    tree_df.loc[tree_df['ParentGlobalID'].eq('no_dens'), 'tree_ba_ha'] = 0.25 * np.pi
    params = {'ht': _entry('ht', ['mean', 'mean_bawtd', 'mean_blend'])}

    result, columns = _stand(tree_df, params, ('both', 'no_ba', 'no_dens', 'unvalued', 'no_trees'))

    assert columns == ['stand_ht_m_mean', 'stand_ht_m_mean_bawtd', 'stand_ht_m_mean_blend']
    assert result.loc['both', 'stand_ht_m_mean_blend'] == pytest.approx(5.4)
    assert result.loc['no_ba', 'stand_ht_m_mean'] == pytest.approx(4.0)
    assert np.isnan(result.loc['no_ba', 'stand_ht_m_mean_bawtd'])
    assert result.loc['no_dens', 'stand_ht_m_mean_bawtd'] == pytest.approx(8.0)
    assert np.isnan(result.loc['no_dens', 'stand_ht_m_mean'])
    for plot in ('no_ba', 'no_dens', 'unvalued', 'no_trees'):
        assert np.isnan(result.loc[plot, 'stand_ht_m_mean_blend'])


def test_mean_blend_follows_the_retained_dead_stem_mask_and_leaves_configs_unchanged(caplog) -> None:
    live = [
        {'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_ht': 10.0},
        {'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_ht': 20.0},
    ]
    rows = [{'ParentGlobalID': 'p', **tree} for tree in live]
    # Retained dead stem whose expansion failed: its unknown product masks the subsets that hold it
    rows.append({'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': np.nan, 'tree_ht': 15.0,
                 'tree_status': 'D', '_retained_dead_tree': True})
    tree_df = _tree_df(rows)
    tree_df['_retained_dead_tree'] = tree_df['_retained_dead_tree'].fillna(False).astype(bool)
    params = {
        'ht': _entry('ht', ['max', 'mean_blend'], summary=('total', 'live', 'dead')),
        'conpyro_ht_ovrstry_live': _populated('conpyro_ht_ovrstry_live', 'mean_blend'),
    }
    snapshot = deepcopy(params)
    module_defaults = (default_stand_summary_dict, default_conpyro_dict)
    module_snapshot = deepcopy(module_defaults)
    caplog.set_level(logging.WARNING)

    assert _enforce_fixed_stand_summary_metrics(params) == params
    result, columns = _stand(tree_df, params)

    assert columns == ['stand_ht_m_max', 'stand_ht_m_mean_blend', 'stand_ht_m_live_max',
                       'stand_ht_m_live_mean_blend', 'stand_ht_m_dead_max', 'stand_ht_m_dead_mean_blend',
                       'conpyro_ht_ovrstry_live']
    assert result.loc['p', ['stand_ht_m_mean_blend', 'stand_ht_m_dead_mean_blend']].isna().all()
    # Live: standard (1000 + 500) / 125 = 12, BA-weighted (10 + 20) / 2 = 15
    assert result.loc['p', 'stand_ht_m_live_mean_blend'] == pytest.approx(13.5)
    assert result.loc['p', 'conpyro_ht_ovrstry_live'] == pytest.approx(13.5)
    assert not caplog.records
    assert params == snapshot
    assert deepcopy(module_defaults) == module_snapshot


def test_opt_in_run_then_default_run_leave_configs_and_defaults_unchanged(tmp_path, caplog) -> None:
    source = tmp_path / 'inputs'
    shutil.copytree(_EXAMPLE_DATA, source)
    module_defaults = (default_stand_summary_dict, default_conpyro_dict, default_fofem_consume_dict,
                       default_woody_debris_dict, default_tree_sampling_dict)
    module_snapshot = deepcopy(module_defaults)
    summary = deepcopy(default_stand_summary_dict)
    summary['cbd']['metrics'] = ['mean', 'sum']
    conpyro = deepcopy(default_conpyro_dict)
    conpyro['stand_attributes']['conpyro_cbd_ovrstry']['metrics'] = ['mean']
    conpyro['stand_attributes']['conpyro_fsg']['metrics'] = ['mean']
    caller_snapshot = deepcopy((summary, conpyro))
    caplog.set_level(logging.WARNING)

    fuel_analyst(str(source), str(tmp_path / 'opt_in'), 'Byram', stand_summary_params=summary,
                 conpyro_params=conpyro, gen_conpyro_df=True)
    opt_in_warnings = len(_issues(caplog, 'fixed_metrics_overridden'))
    caplog.clear()
    fuel_analyst(str(source), str(tmp_path / 'default'), 'Byram', gen_conpyro_df=True)

    assert (summary, conpyro) == caller_snapshot
    assert deepcopy(module_defaults) == module_snapshot
    assert opt_in_warnings == 1
    assert not _issues(caplog, 'fixed_metrics_overridden')
    opt_in = pd.read_csv(tmp_path / 'opt_in/master_fuel_df.csv', low_memory=False)
    default = pd.read_csv(tmp_path / 'default/master_fuel_df.csv', low_memory=False)
    assert not any(column.startswith('stand_cbd_') and column.endswith('_bawtd') for column in opt_in)
    # The fixed-name ConPyro inputs equal the ordinary stand summaries of the same trees and weighting
    for frame, suffix in ((opt_in, 'mean'), (default, 'mean_bawtd')):
        pd.testing.assert_series_equal(frame['conpyro_cbd_ovrstry'], frame[f'stand_cbd_kgpm3_live_conifer_{suffix}'],
                                       check_names=False)
    pd.testing.assert_series_equal(opt_in['conpyro_fsg'], opt_in['stand_cbh_m_live_conifer_mean'], check_names=False)
    # The default FSG is the blend, the average of the two live conifer CBH means; the default overstory CBH is
    # the standard mean
    blend = (default['stand_cbh_m_live_conifer_mean'] + default['stand_cbh_m_live_conifer_mean_bawtd']) / 2
    pd.testing.assert_series_equal(default['conpyro_fsg'], blend, check_names=False)
    pd.testing.assert_series_equal(default['conpyro_cbh_ovrstry'], default['stand_cbh_m_live_conifer_mean'],
                                   check_names=False)
    assert not opt_in['conpyro_cbd_ovrstry'].equals(default['conpyro_cbd_ovrstry'])
    assert not opt_in['conpyro_fsg'].equals(default['conpyro_fsg'])


def test_retained_dead_stem_with_unknown_product_masks_its_parent_and_subsets() -> None:
    live = [
        {'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_ht': 10.0},
        {'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_ht': 20.0},
    ]
    retained = {'tree_dbh': 20.0, 'tree_status': 'D', '_retained_dead_tree': True}
    rows = []
    for plot, dead in (
            ('unexpanded', {'tree_dens_ha': np.nan, 'tree_ht': 15.0}),
            ('no_height', {'tree_dens_ha': 25.0, 'tree_ht': np.nan}),
            ('known', {'tree_dens_ha': 25.0, 'tree_ht': 15.0}),
    ):
        rows += [{'ParentGlobalID': plot, **tree} for tree in live]
        rows.append({'ParentGlobalID': plot, **retained, **dead})
    tree_df = _tree_df(rows)
    tree_df['_retained_dead_tree'] = tree_df['_retained_dead_tree'].fillna(False).astype(bool)
    params = {'ht': _entry('ht', ['mean', 'mean_bawtd'], summary=('total', 'live', 'dead'))}

    result, _ = _stand(tree_df, params, ('unexpanded', 'no_height', 'known'))

    for plot in ('unexpanded', 'no_height'):
        for metric in ('mean', 'mean_bawtd'):
            assert np.isnan(result.loc[plot, f'stand_ht_m_{metric}'])
            assert np.isnan(result.loc[plot, f'stand_ht_m_dead_{metric}'])
        assert result.loc[plot, 'stand_ht_m_live_mean'] == pytest.approx(12.0)
        assert result.loc[plot, 'stand_ht_m_live_mean_bawtd'] == pytest.approx(15.0)
    # Known retained stem (25/ha, BA 0.25 pi): (1000 + 500 + 375) / 150 and (10 + 20 + 15) / 3
    assert result.loc['known', 'stand_ht_m_mean'] == pytest.approx(12.5)
    assert result.loc['known', 'stand_ht_m_mean_bawtd'] == pytest.approx(15.0)
    assert result.loc['known', 'stand_ht_m_dead_mean'] == pytest.approx(15.0)


def test_worked_fixture_through_merge_and_expansion(tmp_path) -> None:
    form = _write_trees_form(tmp_path, _worked_plots())
    params = {
        'dens': _entry('dens', ['sum'], units='tpha'),
        'ht': _entry('ht', ['min', 'max', 'mean', 'mean_bawtd', 'mean_blend']),
        'crown_depth': _entry('crwn_dpth', ['mean', 'mean_bawtd', 'mean_blend']),
    }

    result, _, master = trees.process_trees(str(form), str(tmp_path / 'out'), 'Byram', params, False)
    row = result.iloc[0]

    # Rounded areas 400, 100 and 50 m2 give 25, 100 and 3 x 200 = 600 stems/ha
    assert sorted(master['dens_ha'].tolist()) == [25.0, 100.0, 600.0]
    assert row['stand_dens_tpha_sum'] == pytest.approx(725.0)
    # Standard: (25 * 20 + 100 * 10 + 600 * 2) / 725 = 2700 / 725 = 108/29 m (a record mean would be 32/3)
    assert row['stand_ht_m_mean'] == pytest.approx(108 / 29)
    # BA/ha 0.25 pi, 0.25 pi and 600 * pi * 0.0001 = 0.06 pi: (5 + 2.5 + 0.12) / 0.56 = 381/28 m
    assert row['stand_ht_m_mean_bawtd'] == pytest.approx(381 / 28)
    # Blend: (108/29 + 381/28) / 2 = (3024 + 11049) / 812 / 2 = 14073/1624 m
    assert row['stand_ht_m_mean_blend'] == pytest.approx(14073 / 1624)
    assert row['stand_ht_m_min'] == pytest.approx(2.0)
    assert row['stand_ht_m_max'] == pytest.approx(20.0)
    # Crown depths 10, 5 and 1 m: (250 + 500 + 600) / 725 = 54/29 and (2.5 + 1.25 + 0.06) / 0.56 = 381/56
    assert row['stand_crown_depth_m_mean'] == pytest.approx(54 / 29)
    assert row['stand_crown_depth_m_mean_bawtd'] == pytest.approx(381 / 56)
    assert row['stand_crown_depth_m_mean_blend'] == pytest.approx((54 / 29 + 381 / 56) / 2)


def test_worked_fixture_tree_exports_do_not_depend_on_the_mean_weighting(tmp_path) -> None:
    form = _write_trees_form(tmp_path, _worked_plots())
    exports = {}
    for metric in ('mean', 'mean_bawtd'):
        out = tmp_path / metric
        params = {att: _entry(att, [metric]) for att in ('ht', 'cbh', 'dcbh', 'fsg')}
        params['cbd'] = _entry('cbd', [metric], units='kgpm3')
        _, _, master = trees.process_trees(str(form), str(out), 'Byram', params, False)
        exports[metric] = (pd.read_csv(out / 'tree_plot_2.csv'), master)

    for position in range(2):
        pd.testing.assert_frame_equal(exports['mean'][position], exports['mean_bawtd'][position])
    tree_columns = exports['mean'][0].columns
    assert sorted(column for column in tree_columns if column.endswith('_wtd')) == sorted(
        f'tree_{att}_wtd' for att in _WEIGHTED)


def test_zero_weight_records_beside_valid_peers_add_nothing() -> None:
    tree_df = _tree_df([
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_cbh': 4.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': 25.0, 'tree_cbh': 8.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 30.0, 'tree_dens_ha': 0.0, 'tree_cbh': 50.0},
    ])
    params = {'cbh': _entry('cbh', ['mean', 'mean_bawtd'])}

    result, _ = _stand(tree_df, params)

    assert result.loc['p', 'stand_cbh_m_mean'] == pytest.approx(4.8)
    assert result.loc['p', 'stand_cbh_m_mean_bawtd'] == pytest.approx(6.0)


def test_min_and_max_leave_out_records_with_a_stem_count_of_zero() -> None:
    tree_df = _tree_df([
        {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': 100.0, 'tree_count': 1, 'tree_ht': 20.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 50.0, 'tree_count': 1, 'tree_ht': 8.0},
        # No stems (count 0): its recorded height must not set the extremes
        {'ParentGlobalID': 'p', 'tree_dbh': 15.0, 'tree_dens_ha': 0.0, 'tree_count': 0, 'tree_ht': 40.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 15.0, 'tree_dens_ha': 0.0, 'tree_count': 0, 'tree_ht': 1.0},
    ])
    params = {'ht': _entry('ht', ['min', 'max', 'mean', 'mean_bawtd'])}

    result, _ = _stand(tree_df, params)

    assert result.loc['p', 'stand_ht_m_min'] == pytest.approx(8.0)
    assert result.loc['p', 'stand_ht_m_max'] == pytest.approx(20.0)
    # Hand check: per-stem mean (100 x 20 + 50 x 8) / 150 = 16
    assert result.loc['p', 'stand_ht_m_mean'] == pytest.approx(16.0)


def test_min_and_max_keep_a_measured_tree_whose_density_failed() -> None:
    tree_df = _tree_df([
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 100.0, 'tree_count': 1, 'tree_ht': 10.0},
        # Valid DBH and count but no usable plot radius: density 0, still a measured 30 m tree
        {'ParentGlobalID': 'p', 'tree_dbh': 40.0, 'tree_dens_ha': 0.0, 'tree_count': 1, 'tree_ht': 30.0},
    ])
    params = {'ht': _entry('ht', ['min', 'max', 'mean', 'mean_bawtd'])}

    result, _ = _stand(tree_df, params)

    assert result.loc['p', 'stand_ht_m_max'] == pytest.approx(30.0)
    assert result.loc['p', 'stand_ht_m_min'] == pytest.approx(10.0)
    # The failed record carries no weight in either mean
    assert result.loc['p', 'stand_ht_m_mean'] == pytest.approx(10.0)
    assert result.loc['p', 'stand_ht_m_mean_bawtd'] == pytest.approx(10.0)


def test_a_trailing_none_dbh_cutoff_ends_the_classes() -> None:
    tree_df = _tree_df([
        {'ParentGlobalID': 'p', 'tree_dbh': 3.0, 'tree_dens_ha': 100.0, 'tree_count': 1, 'tree_ht': 4.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 12.0, 'tree_dens_ha': 50.0, 'tree_count': 1, 'tree_ht': 12.0},
    ])
    params = {'ht': _entry('ht', ['max'], classes={'dbh': [0, 5, None]})}

    result, columns = _stand(tree_df, params)

    assert columns == ['stand_ht_m_max', 'stand_ht_m_dbh0-5_max']
    assert result.loc['p', 'stand_ht_m_max'] == pytest.approx(12.0)
    assert result.loc['p', 'stand_ht_m_dbh0-5_max'] == pytest.approx(4.0)


def test_a_one_shot_metrics_iterator_still_produces_its_columns() -> None:
    tree_df = _tree_df([
        {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': 100.0, 'tree_count': 1, 'tree_ht': 20.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 50.0, 'tree_count': 1, 'tree_ht': 8.0},
    ])
    params = {'ht': _entry('ht', iter(['max', 'mean']))}

    result, columns = _stand(tree_df, params)

    assert columns == ['stand_ht_m_max', 'stand_ht_m_mean']
    assert result.loc['p', 'stand_ht_m_mean'] == pytest.approx(16.0)


class _StreamMetrics:
    """Iterable whose iter() returns one shared iterator, with no __next__ of its own."""

    def __init__(self, items: list) -> None:
        """
        Wrap the items in a single underlying iterator.

        :param items: Metric names.
        :return: None.
        """
        self._it = iter(items)

    def __iter__(self):
        """
        Return the shared underlying iterator.

        :return: The iterator.
        """
        return self._it


def test_a_stream_backed_metrics_iterable_still_produces_its_columns() -> None:
    tree_df = _tree_df([
        {'ParentGlobalID': 'p', 'tree_dbh': 20.0, 'tree_dens_ha': 100.0, 'tree_count': 1, 'tree_ht': 20.0},
        {'ParentGlobalID': 'p', 'tree_dbh': 10.0, 'tree_dens_ha': 50.0, 'tree_count': 1, 'tree_ht': 8.0},
    ])
    params = {'ht': _entry('ht', _StreamMetrics(['max', 'mean']))}

    result, columns = _stand(tree_df, params)

    assert columns == ['stand_ht_m_max', 'stand_ht_m_mean']
    assert result.loc['p', 'stand_ht_m_mean'] == pytest.approx(16.0)
