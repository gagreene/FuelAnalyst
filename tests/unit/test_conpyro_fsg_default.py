"""The default conpyro_fsg entry summarizes live conifers, as the canopy base height entries do."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from fuel_analyst.components.trees import _calc_stand_attributes
from fuel_analyst.pipeline import default_conpyro_dict, fuel_analyst


_EXAMPLES = Path(__file__).resolve().parents[2] / 'examples' / 'data' / 'Survey123_Data'


def _default_entry(name: str) -> dict:
    return default_conpyro_dict['stand_attributes'][name]


def _live_conifer_mean(trees: pd.DataFrame, value: str, weight: str) -> pd.Series:
    """
    Average a tree value over the live conifers of each plot, weighting each tree that has a value.

    :param trees: Trees output (tree_plot_2.csv) with plot_id attached.
    :param value: Tree column to average.
    :param weight: 'tree_dens_ha' (standard mean) or 'tree_ba_ha' (BA-weighted mean).
    :return: Sum of value times weight over the sum of weight, by plot_id; plots whose weights sum to 0 are left out.
    """
    valued = trees.loc[trees['tree_status'].eq('L') & trees['tree_type'].eq('conifer')
                       & trees[value].notna() & trees[weight].notna()]
    weights = valued.groupby('plot_id')[weight].sum()
    products = (valued[value] * valued[weight]).groupby(valued['plot_id']).sum()
    return (products / weights.where(weights > 0)).dropna()


def test_default_conpyro_fsg_uses_crown_base_height_of_live_conifers() -> None:
    entry = _default_entry('conpyro_fsg')

    assert entry['att_source'] == 'cbh'
    assert entry['summary'] == ['live', 'conifer']
    assert entry['summary'] == _default_entry('conpyro_cbh_ovrstry')['summary']


def test_default_conpyro_fsg_ignores_dead_conifers_without_crown_base_height() -> None:
    """Dead conifers have no crown base height, and their weights must not dilute the live conifer means."""
    plot_df = pd.DataFrame({'GlobalID': ['plot-1']})
    tree_df = pd.DataFrame({
        'ParentGlobalID': ['plot-1'] * 3,
        'tree_status': ['L', 'D', 'L'],
        'tree_type': ['conifer', 'conifer', 'broadleaf'],
        'tree_dbh': [20.0, 20.0, 20.0],
        'tree_dens_ha': [50.0, 50.0, 25.0],
        'tree_ba_ha': [10.0, 10.0, 5.0],
        'tree_cbh': [4.0, np.nan, 2.0],
        'tree_cbh_wtd': [40.0, np.nan, 10.0],
    })
    params = {name: _default_entry(name) for name in ('conpyro_cbh_ovrstry', 'conpyro_fsg')}

    result, _ = _calc_stand_attributes(plot_df, tree_df, params)

    # The only live conifer with a CBH sets both means (4 m), so the CBH standard mean and the FSG blend are 4 m;
    # diluted by the dead conifer's weight, the standard mean would be 200 / 100 = 2 m and the BA-weighted mean
    # 40 / 20 = 2 m
    assert result.loc[0, 'conpyro_cbh_ovrstry'] == pytest.approx(4.0)
    assert result.loc[0, 'conpyro_fsg'] == pytest.approx(4.0)


@pytest.mark.integration
def test_default_conpyro_fsg_blends_and_cbh_takes_the_standard_live_conifer_mean(tmp_path) -> None:
    """The exported fsg is (mean + mean_bawtd) / 2 and cbh_ovrstry the standard mean of live conifer CBH."""
    out_dir = tmp_path / 'out'
    fuel_analyst(str(_EXAMPLES), str(out_dir), 'Byram', gen_conpyro_df=True)
    export = pd.read_csv(out_dir / 'conpyro_df.csv', low_memory=False)
    trees = pd.read_csv(out_dir / '3_Trees' / 'tree_plot_2.csv', low_memory=False)
    trees['plot_id'] = trees['unique_id'].map(export.set_index('unique_id')['plot_id'])

    standard = _live_conifer_mean(trees, 'tree_cbh', 'tree_dens_ha')
    bawtd = _live_conifer_mean(trees, 'tree_cbh', 'tree_ba_ha')
    expected = (standard + bawtd) / 2
    # Treeless, forest-floor, and nonfuel routing exports zero canopy fields, so only forest plots carry the means
    forest = export.loc[export['surface_fuel_type'].eq('forest'), 'plot_id']
    compared = expected.loc[expected.index.isin(forest)]
    assert len(compared) >= 15
    by_plot = export.set_index('plot_id')
    assert by_plot.loc[compared.index, 'fsg'].tolist() == pytest.approx(compared.tolist(), rel=1e-9)
    assert by_plot.loc[compared.index, 'cbh_ovrstry'].tolist() == pytest.approx(
        standard.loc[compared.index].tolist(), rel=1e-9)
    # The two weightings differ on most plots, so the blend is neither of them
    assert (standard.loc[compared.index] - bawtd.loc[compared.index]).abs().gt(1e-6).sum() >= 10
    # The overstory height entry keeps the BA-weighted mean
    height = _live_conifer_mean(trees, 'tree_ht', 'tree_ba_ha').loc[compared.index]
    assert by_plot.loc[compared.index, 'ht_ovrstry_live'].tolist() == pytest.approx(height.tolist(), rel=1e-9)
