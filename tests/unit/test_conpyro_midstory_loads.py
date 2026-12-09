"""Midstory loads exported to conpyro_df.csv: unknown stays missing for enabled size classes, zero when disabled."""
import copy

import numpy as np
import pandas as pd
import pytest

from fuel_analyst.components import conpyro_attributes as ca
from fuel_analyst.components import tree_sampling, trees
from fuel_analyst.components._default_configs import default_conpyro_dict

_SOURCES = ['conpyro_cfl_midstry', 'conpyro_cbd_midstry', 'conpyro_dead_branch_fl_midstry']


def _frame() -> pd.DataFrame:
    """
    Build four plots: a measured load, an unknown load, confirmed absence, and no live trees.

    :return: Plot rows with the three midstory stand attributes and the presence markers.
    """
    return pd.DataFrame({
        'conpyro_cfl_midstry': [0.3, np.nan, np.nan, np.nan],
        'conpyro_cbd_midstry': [0.05, np.nan, np.nan, np.nan],
        'conpyro_dead_branch_fl_midstry': [0.2, np.nan, np.nan, np.nan],
        '_trees_confirmed_absent': [False, False, True, False],
        'conpyro_live_trees_present': [True, True, pd.NA, False],
    })


def _params(enabled: bool) -> dict:
    """
    Return ConPyro parameters with the midstory size classes enabled or left at the disabled default.

    :param enabled: Whether the three midstory entries select DBH 0 to 7.5 cm.
    :return: Deep copy of default_conpyro_dict.
    """
    params = copy.deepcopy(default_conpyro_dict)
    if enabled:
        for source in _SOURCES:
            params['stand_attributes'][source]['classes'] = {'dbh': [0, 7.5]}
    return params


def test_default_disabled_classes_export_zero():
    """The default DBH [0, 0] classes select no trees, so a missing value is a deliberate zero."""
    loads = ca._get_midstory_loads(_frame(), _params(enabled=False))
    assert loads['cfl_midstry'].tolist() == [0.3, 0.0, 0.0, 0.0]
    assert loads['dead_branch_fl_midstry'].tolist() == [0.2, 0.0, 0.0, 0.0]


def test_enabled_classes_keep_unknown_loads_missing():
    """Zero only where absence is confirmed; no live trees confirms only the live loads."""
    loads = ca._get_midstory_loads(_frame(), _params(enabled=True))
    for column in ('cfl_midstry', 'cbd_midstry'):
        values = loads[column]
        assert values.iloc[0] > 0 and np.isnan(values.iloc[1])
        assert values.iloc[2:].tolist() == [0.0, 0.0]
    dead = loads['dead_branch_fl_midstry']
    assert dead.iloc[0] == 0.2 and np.isnan(dead.iloc[1]) and dead.iloc[2] == 0.0 and np.isnan(dead.iloc[3])


def test_sampled_trees_with_an_empty_size_class_export_a_confirmed_zero():
    """A plot whose sampled trees put no stem in the enabled class has an absent cohort, not an unknown one."""
    frame = _frame()
    frame['_conpyro_cfl_midstry_class_empty'] = [False, True, False, False]
    frame['_conpyro_dead_branch_fl_midstry_class_empty'] = [False, False, False, pd.NA]
    loads = ca._get_midstory_loads(frame, _params(enabled=True))
    assert loads['cfl_midstry'].tolist() == [0.3, 0.0, 0.0, 0.0]
    assert np.isnan(loads['cbd_midstry'].iloc[1])  # its own marker is absent, so the value stays unknown
    assert np.isnan(loads['dead_branch_fl_midstry'].iloc[1]) and np.isnan(loads['dead_branch_fl_midstry'].iloc[3])


def test_entries_missing_from_custom_parameters_use_the_defaults():
    """A parameter dictionary without stand_attributes falls back to the disabled default classes."""
    loads = ca._get_midstory_loads(_frame(), {})
    assert loads['cfl_midstry'].tolist() == [0.3, 0.0, 0.0, 0.0]


def test_trees_marker_needs_no_stems_and_every_overlapping_sampling_class_covered():
    """DBH 0 to 7.5 cm overlaps saplings (below 5 cm) and small trees (5 to 12.5 cm), not large trees."""
    parents = pd.DataFrame({
        'GlobalID': ['A', 'B', 'C', 'D'],
        'tree_large_present': ['', '', '', ''],
        'tree_small_present': ['N', 'N', 'N', ''],
        'sapling_present': ['', '', '', 'N'],
        '_conpyro_cfl_midstry_records': [0, 0, 2, 0],
    })
    tree_df = pd.DataFrame({'ParentGlobalID': ['C', 'D'], 'tree_density_radius_class': ['sapling', 'smtree']})
    sapling_df = pd.DataFrame({'ParentGlobalID': ['A', 'C']})
    params = {'conpyro_cfl_midstry': {'classes': {'dbh': [0, 7.5]}}}
    markers = trees._calc_midstory_class_empty(
        parents, tree_df, sapling_df, params, tree_sampling.normalize_tree_sampling_params(None))
    # A: sapling records and small trees absent; B: sapling presence unknown; C: stems in the class; D: covered
    assert markers['_conpyro_cfl_midstry_class_empty'].tolist() == [True, False, False, True]
    assert list(markers) == ['_conpyro_cfl_midstry_class_empty']


@pytest.mark.parametrize('classes, disabled', [
    ({'dbh': [0, 0]}, True),
    ({'dbh': [5, 2]}, True),
    ({'dbh': [0, 7.5]}, False),
    ({'dbh': [0, 7.5, 7.5]}, True),
    ({'dbh': [0, float('inf')]}, False),
    ({}, False),
])
def test_disabled_size_class_is_the_last_written_range(classes, disabled):
    """With override_field_name the last class range gives the column; an empty last range selects no trees."""
    assert ca._is_disabled_size_class({'classes': classes}) is disabled
