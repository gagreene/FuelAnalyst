import logging
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from fuel_analyst.components.trees import (
    _calc_plot_multipliers,
    _calc_sapling_dbh,
    _calc_sapling_density,
    _calc_sapling_tree_type,
    _calc_tree_basal_area,
    _calc_tree_biomass,
    _calc_tree_cbh,
    _calc_tree_crown_depth,
    _calc_tree_crown_fuels,
    _calc_tree_dbh_classes,
    _calc_tree_decay_classes,
    _calc_tree_density,
    _calc_tree_fire_attributes,
    _calc_tree_fsg,
    _calc_tree_missing_heights,
    _calc_tree_type,
    _exclude_unlisted_species,
    _gen_master_tree_df,
    _get_temesgen_tree_height,
    _log_decayed_tree_height_issues,
    _log_tree_density_issues,
    _merge_saplings_to_trees,
    _normalize_sapling_inputs,
    _normalize_tree_inputs,
    _print_tree_density_summary,
    _round_plot_data,
    _round_tree_data,
)
from fuel_analyst.fuel_analyst import fuel_analyst


def test_calc_plot_multipliers_classifies_invalid_source_values():
    df = pd.DataFrame({
        'lgtree_plot_radius': [None, 'not measured', np.inf, 0],
        'smtree_plot_radius': [5.64] * 4,
        'sapling_plot_radius': [5.64] * 4,
    })

    result = _calc_plot_multipliers(df)

    assert result['_plot_lgtree_radius_issue'].tolist() == [
        'missing_plot_radius', 'non_numeric_plot_radius',
        'non_finite_plot_radius', 'non_positive_plot_radius',
    ]
    assert result['plot_lgtree_mult'].isna().all()


def test_calc_plot_multipliers_uses_rounded_circular_plot_areas():
    df = pd.DataFrame({
        'lgtree_plot_radius': [11.28, 7.98, 20.0, np.nan, 0.0, -1.0],
        'smtree_plot_radius': [5.64, 3.99, 10.0, np.nan, 0.0, -1.0],
        'sapling_plot_radius': [5.64, 3.99, 10.0, np.nan, 0.0, -1.0],
    })

    result = _calc_plot_multipliers(df)

    assert result['plot_lgtree_mult'].iloc[:2].tolist() == [25.0, 50.0]
    assert result['plot_smtree_mult'].iloc[:2].tolist() == [100.0, 200.0]
    assert result.loc[2, 'plot_lgtree_mult'] == pytest.approx(10000 / 1257)
    assert result.loc[2, 'plot_smtree_mult'] == pytest.approx(10000 / 314)
    assert result.loc[2, 'plot_sapling_mult'] == pytest.approx(10000 / 314)
    assert result.loc[3:, ['plot_lgtree_mult', 'plot_smtree_mult', 'plot_sapling_mult']].isna().all().all()


def test_calc_sapling_dbh_defaults_present_missing_values_and_clears_absent_values():
    df = pd.DataFrame({
        'sapling_live_count': [1, 0], 'sapling_live_dbh': [np.nan, 3.0],
        'sapling_dead_count': [1, 0], 'sapling_dead_dbh': [np.nan, 4.0],
    })
    result = _calc_sapling_dbh(df)
    assert result.loc[0, 'sapling_live_dbh'] == 2.5
    assert result.loc[0, 'sapling_dead_dbh'] == 2.5
    assert 'Live sapling DBH' in result.loc[0, 'sapling_dbh_comment']
    assert 'Dead sapling DBH' in result.loc[0, 'sapling_dbh_comment']
    assert np.isnan(result.loc[1, 'sapling_live_dbh'])


def test_calc_sapling_density_zeroes_no_saplings_rows():
    df = pd.DataFrame({
        'sapling_species': ['NO_SAPLINGS', 'FDI'],
        'sapling_live_count': [3, 2], 'sapling_dead_count': [4, 1],
    })
    result = _calc_sapling_density(df)
    assert result.loc[0, ['sapling_live_count', 'sapling_dead_count']].tolist() == [0, 0]
    assert result.loc[1, ['sapling_live_count', 'sapling_dead_count']].tolist() == [2, 1]


def test_calc_tree_basal_area_uses_density_weighting():
    result = _calc_tree_basal_area(pd.DataFrame({'tree_dbh': [20.0], 'tree_dens_ha': [100.0]}))
    expected = np.pi * 0.1 ** 2
    assert result.loc[0, 'tree_ba'] == pytest.approx(expected)
    assert result.loc[0, 'tree_ba_ha'] == pytest.approx(100 * expected)


def test_gen_master_tree_df_retains_dead_trees_with_status():
    df = pd.DataFrame({'GlobalID': ['g1'], 'unique_id': ['p1']})
    tree_df = pd.DataFrame({
        'ParentGlobalID': ['g1', 'g1'],
        'tree_ht_class': [1, 1],
        'tree_status': ['L', 'D'],
        'tree_dens_ha': [100.0, 50.0],
        'tree_ba_ha': [2.0, 1.0],
        'tree_species': ['FDI', 'FDI'],
        'tree_species_fofem': ['DF', 'DF'],
        'tree_dcy_class_cnfr': [np.nan, 3],
        'tree_dcy_class_brdlf': [np.nan, np.nan],
        'tree_dbh': [20.0, 15.0],
        'tree_ht': [15.0, 12.0],
        'tree_crwn_dpth': [5.0, np.nan],
        'tree_bark_thick': [1.0, 0.8],
    })
    result = _gen_master_tree_df(df, tree_df)

    assert result['status'].tolist() == ['L', 'D']
    assert result['dens_ha'].tolist() == [100.0, 50.0]
    assert result['ba_ha'].tolist() == [2.0, 1.0]
    assert result.loc[result['status'] == 'D', 'dens_live_ha'].tolist() == [0.0]
    assert result.loc[result['status'] == 'D', 'ba_live_ha'].tolist() == [0.0]
    assert result.loc[result['status'] == 'L', 'dens_live_ha'].tolist() == [100.0]


def test_calc_tree_biomass_dead_tree_uses_modeled_height_not_raw():
    # Regression test: mask_dead must gate on tree_ht_modeled, not raw tree_ht, since a
    # dead/decayed tree's biomass is computed from tree_ht_modeled (trees.py's mask_dead
    # branch) - checking raw tree_ht would wrongly zero out a tree with a missing field
    # height but a perfectly valid modeled one.
    tree_df = pd.DataFrame({
        'tree_species': ['FDI'],
        'tree_type': ['conifer'],
        'tree_dcy_class_cnfr': [9],
        'tree_dcy_class_brdlf': [np.nan],
        'tree_dbh': [30.0],
        'tree_ht': [np.nan],
        'tree_ht_modeled': [15.0],
        'tree_dens_ha': [100.0],
    })
    tree_params_df = pd.DataFrame({
        'BIOMASS_CNBE_DBH-HT_Bwood1': [1.0], 'BIOMASS_CNBE_DBH-HT_Bwood2': [1.0], 'BIOMASS_CNBE_DBH-HT_Bwood3': [0.0],
        'BIOMASS_CNBE_DBH-HT_Bbark1': [1.0], 'BIOMASS_CNBE_DBH-HT_Bbark2': [1.0], 'BIOMASS_CNBE_DBH-HT_Bbark3': [0.0],
        'BIOMASS_CNBE_DBH-HT_Bbranches1': [1.0], 'BIOMASS_CNBE_DBH-HT_Bbranches2': [1.0], 'BIOMASS_CNBE_DBH-HT_Bbranches3': [0.0],
        'BIOMASS_CNBE_DBH-HT_Bfoliage1': [1.0], 'BIOMASS_CNBE_DBH-HT_Bfoliage2': [1.0], 'BIOMASS_CNBE_DBH-HT_Bfoliage3': [0.0],
    }, index=['FDI'])

    result = _calc_tree_biomass(tree_df, tree_params_df)

    # Conifer decay class 9 wood retention factor is 0.05; bark/branches/foliage are 0.
    assert result.loc[0, 'tree_wood_cnbe_ha'] == pytest.approx(100 * 0.05 * 30.0 / 10000)
    assert result.loc[0, 'tree_bark_cnbe_ha'] == 0.0


def test_calc_tree_biomass_dead_tree_missing_dbh_gets_zero_biomass():
    tree_df = pd.DataFrame({
        'tree_species': ['FDI'],
        'tree_type': ['conifer'],
        'tree_dcy_class_cnfr': [9],
        'tree_dcy_class_brdlf': [np.nan],
        'tree_dbh': [np.nan],
        'tree_ht': [np.nan],
        'tree_ht_modeled': [0.0],
        'tree_dens_ha': [0.0],
    })
    tree_params_df = pd.DataFrame({
        'BIOMASS_CNBE_DBH-HT_Bwood1': [1.0], 'BIOMASS_CNBE_DBH-HT_Bwood2': [1.0], 'BIOMASS_CNBE_DBH-HT_Bwood3': [0.0],
        'BIOMASS_CNBE_DBH-HT_Bbark1': [1.0], 'BIOMASS_CNBE_DBH-HT_Bbark2': [1.0], 'BIOMASS_CNBE_DBH-HT_Bbark3': [0.0],
        'BIOMASS_CNBE_DBH-HT_Bbranches1': [1.0], 'BIOMASS_CNBE_DBH-HT_Bbranches2': [1.0], 'BIOMASS_CNBE_DBH-HT_Bbranches3': [0.0],
        'BIOMASS_CNBE_DBH-HT_Bfoliage1': [1.0], 'BIOMASS_CNBE_DBH-HT_Bfoliage2': [1.0], 'BIOMASS_CNBE_DBH-HT_Bfoliage3': [0.0],
    }, index=['FDI'])

    result = _calc_tree_biomass(tree_df, tree_params_df)

    assert result.loc[0, 'tree_wood_cnbe_ha'] == 0.0


def _biomass_case(species, tree_type, cnfr=np.nan, brdlf=np.nan):
    """One dead tree (30 cm DBH, 100 stems/ha, modeled height 15 m) and a parameter table with unit coefficients."""
    tree_df = pd.DataFrame({
        'tree_species': species,
        'tree_type': tree_type,
        'tree_dcy_class_cnfr': cnfr,
        'tree_dcy_class_brdlf': brdlf,
        'tree_dbh': 30.0,
        'tree_ht': np.nan,
        'tree_ht_modeled': 15.0,
        'tree_dens_ha': 100.0,
    }, index=[0])
    params = pd.DataFrame({
        f'BIOMASS_CNBE_DBH-HT_B{component}{number}': [1.0 if number < 3 else 0.0]
        for component in ('wood', 'bark', 'branches', 'foliage') for number in (1, 2, 3)
    }, index=[species])
    return tree_df, params


def test_calc_tree_biomass_takes_the_conifer_decay_table_from_the_species_tree_type():
    # PE (eastern white pine) is a conifer in tree_parameters.csv; at decay class 9 only the conifer table has an entry
    # (wood retention 0.05). It used to be missing from a hard-coded conifer list and then failed on the broadleaf table.
    tree_df, params = _biomass_case('PE', 'conifer', cnfr=9)
    result = _calc_tree_biomass(tree_df, params)
    assert result.loc[0, 'tree_wood_cnbe_ha'] == pytest.approx(100 * 0.05 * 30.0 / 10000)


def test_calc_tree_biomass_takes_the_broadleaf_decay_table_from_the_species_tree_type():
    # F is ash (a broadleaf) in tree_parameters.csv. At decay class 5 the broadleaf wood retention is 0.66 and the
    # conifer one is 0.80. F used to be in a hard-coded conifer list and got the conifer value.
    tree_df, params = _biomass_case('F', 'broadleaf', brdlf=5)
    result = _calc_tree_biomass(tree_df, params)
    assert result.loc[0, 'tree_wood_cnbe_ha'] == pytest.approx(100 * 0.66 * 30.0 / 10000)


def test_calc_tree_biomass_selects_the_decay_table_for_each_species_separately():
    first, params_first = _biomass_case('FDI', 'conifer', cnfr=7)
    second, params_second = _biomass_case('AT', 'broadleaf', brdlf=5)
    tree_df = pd.concat([first, second], ignore_index=True)
    params = pd.concat([params_first, params_second])
    result = _calc_tree_biomass(tree_df, params)
    assert result['tree_wood_cnbe_ha'].tolist() == pytest.approx([100 * 0.50 * 30.0 / 10000, 100 * 0.66 * 30.0 / 10000])


def test_calc_tree_fire_attributes_uses_crown_sentinel_and_surface_model():
    df = pd.DataFrame({
        'tree_bark_char_high': [444.0, 2.0],
        'tree_ht': [10.0, 10.0],
    })
    result = _calc_tree_fire_attributes(df, 'Thomas')
    assert result.loc[0, 'tree_bark_char_high'] == 10.0
    # A fully engulfed tree has a flame length of 2.5 times its own height (Thomas on the full flame length)
    assert result.loc[0, 'tree_flame_length'] == pytest.approx(25.0)
    assert result.loc[0, 'tree_fire_intensity'] == pytest.approx((25.0 / 0.0267) ** 1.5)
    assert result.loc[1, 'tree_flame_length'] == pytest.approx(3.6)
    assert result.loc[1, 'tree_fire_intensity'] == pytest.approx((3.6 / 0.0267) ** 1.5)


def test_calc_tree_fire_attributes_defaults_to_thomas_for_surface_and_crown_fires():
    df = pd.DataFrame({
        'tree_bark_char_high': [444.0, 2.0],
        'tree_ht': [10.0, 10.0],
    })
    result = _calc_tree_fire_attributes(df)
    assert result.loc[0, 'tree_fire_intensity'] == pytest.approx((25.0 / 0.0267) ** 1.5)
    assert result.loc[1, 'tree_fire_intensity'] == pytest.approx((3.6 / 0.0267) ** 1.5)


def test_calc_tree_fire_attributes_byram_surface_option():
    df = pd.DataFrame({'tree_bark_char_high': [444.0, 2.0], 'tree_ht': [10.0, 10.0]})
    result = _calc_tree_fire_attributes(df, 'Byram')
    assert result.loc[1, 'tree_fire_intensity'] == pytest.approx((3.6 / 0.0775) ** (1 / 0.46))
    # The crown model is independent of the surface model
    assert result.loc[0, 'tree_fire_intensity'] == pytest.approx((25.0 / 0.0267) ** 1.5)


def test_calc_tree_fire_attributes_butler_crown_option_uses_flame_above_the_canopy():
    df = pd.DataFrame({'tree_bark_char_high': [444.0, 2.0], 'tree_ht': [10.0, 10.0]})
    result = _calc_tree_fire_attributes(df, crown_fire_intensity_model='Butler')
    # The reported flame length stays the full 2.5 x height; Butler is evaluated on the 1.5 x height above the canopy
    assert result.loc[0, 'tree_flame_length'] == pytest.approx(25.0)
    assert result.loc[0, 'tree_fire_intensity'] == pytest.approx((15.0 / 0.0175) ** 1.5)
    assert result.loc[1, 'tree_fire_intensity'] == pytest.approx((3.6 / 0.0267) ** 1.5)


def test_calc_tree_fire_attributes_crown_height_ratio_uses_each_trees_own_height():
    df = pd.DataFrame({'tree_bark_char_high': [444.0, 20.0], 'tree_ht': [8.0, 20.0]})
    result = _calc_tree_fire_attributes(df)
    # Char equal to the tree's own height is also a fully engulfed tree
    assert result['tree_flame_length'].tolist() == pytest.approx([20.0, 50.0])


def test_calc_tree_fire_attributes_thomas_keeps_crown_intensity_above_surface_intensity():
    heights = np.array([2.0, 5.0, 10.0, 15.0, 25.0])
    surface = pd.DataFrame({'tree_bark_char_high': heights * 0.999, 'tree_ht': heights})
    crown = pd.DataFrame({'tree_bark_char_high': heights, 'tree_ht': heights})
    surface_result = _calc_tree_fire_attributes(surface, 'Thomas')['tree_fire_intensity']
    crown_result = _calc_tree_fire_attributes(crown, 'Thomas')['tree_fire_intensity']
    assert (crown_result.to_numpy() > surface_result.to_numpy()).all()
    # (2.5 / 1.8) ** 1.5 is the smallest crown to surface ratio, reached when char just falls short of the top
    assert (crown_result.to_numpy() / surface_result.to_numpy()).min() == pytest.approx((2.5 / 1.8) ** 1.5, rel=0.01)


def test_calc_tree_fsg_handles_live_dead_and_overlapping_fuel_beds():
    df = pd.DataFrame({
        'tree_status': ['L', 'L', 'L', 'D'],
        'tree_cbh': [5.0, 8.0, 1.0, 5.0],
        'tree_dcbh': [8.0, 4.0, 3.0, 8.0],
        'tree_fuel_bed_ht': [2.0, 1.0, 2.0, 1.0],
    })
    result = _calc_tree_fsg(df)
    assert result['tree_fsg'].iloc[:3].tolist() == [3.0, 3.0, 0.0]
    assert np.isnan(result.loc[3, 'tree_fsg'])


def test_merge_saplings_to_trees_creates_live_and_dead_rows():
    trees = pd.DataFrame({'tree_species': ['FDI']})
    saplings = pd.DataFrame({
        'sapling_species': ['ACT'], 'tree_type': ['broadleaf'],
        'sapling_live_count': [2], 'sapling_live_dbh': [0.0], 'sapling_live_ht': [1.5],
        'sapling_live_cbh': [0.5], 'sapling_dead_count': [1], 'sapling_dead_dbh': [2.0],
        'sapling_dead_ht': [1.0], 'ParentGlobalID': ['p1'],
    })
    result, normalized = _merge_saplings_to_trees(trees, saplings)
    assert len(result) == 3
    assert result.iloc[1:]['tree_status'].tolist() == ['L', 'D']
    assert normalized.loc[0, 'sapling_live_dbh'] == 0.1


def test_normalize_sapling_inputs_validates_counts_before_dbh_helpers():
    saplings = pd.DataFrame({
        'sapling_species': ['FDI', 'FDI', 'NO_SAPLINGS'],
        'sapling_live_count': ['bad', 2, 'bad'],
        'sapling_dead_count': [0, 0, 'bad'],
        'sapling_live_dbh': [3, 0, 'bad'],
        'sapling_dead_dbh': [None, None, 'bad'],
    })

    result = _normalize_sapling_inputs(saplings)

    assert result.loc[0, '_sapling_live_count_issue'] == 'non_numeric_sapling_count'
    assert np.isnan(result.loc[0, 'sapling_live_count'])
    assert result.loc[1, 'sapling_live_dbh'] == 0.1
    assert result.loc[1, '_sapling_live_dbh_warning'] == 'sapling_dbh_zero_normalized'
    assert result.loc[2, ['sapling_live_count', 'sapling_dead_count']].tolist() == [0, 0]
    assert result.loc[2, '_sapling_live_count_issue'] == ''


def test_print_tree_density_summary_labels_unresolved_ids_without_counting_them_as_plots(capsys):
    _print_tree_density_summary([
        ('plot-1', 'missing plot radius; affected density assigned zero'),
        (pd.NA, 'orphan tree record; affected density assigned zero'),
    ])

    output = capsys.readouterr().out
    assert 'partial for 1 plot(s)' in output
    assert 'records with unresolved plot IDs' in output
    assert 'General Error: orphan tree record' in output
    assert '<NA>' not in output


def test_rounding_helpers_apply_documented_precision():
    plots = pd.DataFrame({'lgtree_plot_radius': [1.234], 'smtree_plot_radius': [2.345], 'sapling_plot_radius': [3.456]})
    assert _round_plot_data(plots).iloc[0].tolist() == [1.23, 2.35, 3.46]
    trees = pd.DataFrame({
        'tree_dbh': [1.25], 'tree_ht': [2.25], 'tree_cbh': [3.25], 'tree_dcbh': [4.25],
        'tree_bark_char_high': [1.234], 'tree_bark_char_low': [2.345], 'tree_bark_char_azim': [3.456],
    })
    result = _round_tree_data(trees)
    assert result.loc[0, 'tree_dbh'] == 1.2
    assert result.loc[0, 'tree_bark_char_high'] == 1.23


def test_temesgen_height_models_and_invalid_model():
    params = pd.DataFrame({
        'Temesgen_M2a': [20.0], 'Temesgen_M2b': [0.1], 'Temesgen_M2c': [1.0],
        'Temesgen_M7a1': [20.0], 'Temesgen_M7a2': [0.0], 'Temesgen_M7a3': [0.0],
        'Temesgen_M7a4': [0.0], 'Temesgen_M7a5': [1.0], 'Temesgen_M7a6': [0.0],
        'Temesgen_M7b': [0.1],
    }, index=['FDI'])
    expected = 1.3 + 20 * (1 - np.exp(-1))
    assert _get_temesgen_tree_height(2, params, 'FDI', 10) == pytest.approx(expected)
    assert _get_temesgen_tree_height(7, params, 'FDI', 10, 0, 0, 0) == pytest.approx(expected)
    assert np.isnan(_get_temesgen_tree_height(99, params, 'FDI', 10))


def test_tree_and_sapling_type_mapping():
    params = pd.DataFrame({'TreeType': ['conifer', 'broadleaf']}, index=['FDI', 'ACT'])
    trees = _calc_tree_type(pd.DataFrame({'tree_species': ['FDI', 'ACT', 'UNK']}), params)
    saplings = _calc_sapling_tree_type(pd.DataFrame({'sapling_species': ['ACT']}), params)
    assert trees['tree_type'].iloc[:2].tolist() == ['conifer', 'broadleaf']
    assert pd.isna(trees.loc[2, 'tree_type'])
    assert saplings.loc[0, 'tree_type'] == 'broadleaf'


def test_tree_cbh_cleanup_crown_depth_and_crown_fuels():
    trees = pd.DataFrame({
        'tree_status': ['L', 'D'], 'tree_cbh': [99.0, 99.0], 'tree_ht': [10.0, 10.0],
        'tree_species': ['FDI', 'FDI'], 'tree_dbh': [20.0, 20.0],
        'tree_foliage_cnbe_ha': [4.0, 4.0],
    })
    cleaned = _calc_tree_cbh(trees)
    assert np.isnan(cleaned.loc[0, 'tree_cbh'])
    assert cleaned.loc[1, 'tree_cbh'] == 99
    cleaned.loc[0, 'tree_cbh'] = 6
    result = _calc_tree_crown_fuels(_calc_tree_crown_depth(cleaned), pd.DataFrame())
    assert result.loc[0, 'tree_crwn_dpth'] == 4
    assert result.loc[0, 'tree_cfl_cnbe_ha'] == 4
    assert result.loc[0, 'tree_cbd_cnbe_ha'] == 1
    assert result.loc[1, 'tree_cfl_cnbe_ha'] == 0


def test_calc_tree_fire_attributes_does_not_warn_for_valid_byram_model(caplog):
    tree_df = pd.DataFrame({
        'tree_bark_char_high': [10.0], 'tree_bark_char_low': [0.0],
        'tree_ht': [15.0],
    })
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.components.trees'):
        _calc_tree_fire_attributes(tree_df, surface_fire_intensity_model='Byram')
    assert caplog.records == []


def test_calc_tree_fire_attributes_warns_for_truly_invalid_model(caplog):
    tree_df = pd.DataFrame({
        'tree_bark_char_high': [10.0], 'tree_bark_char_low': [0.0],
        'tree_ht': [15.0],
    })
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.components.trees'):
        _calc_tree_fire_attributes(tree_df, surface_fire_intensity_model='not_a_model')
    assert len(caplog.records) == 1
    assert 'Invalid surface fireline intensity model' in caplog.records[0].message


def test_calc_tree_fire_attributes_warns_for_invalid_crown_model(caplog):
    tree_df = pd.DataFrame({
        'tree_bark_char_high': [10.0], 'tree_bark_char_low': [0.0],
        'tree_ht': [10.0],
    })
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.components.trees'):
        result = _calc_tree_fire_attributes(tree_df, crown_fire_intensity_model='not_a_model')
    assert len(caplog.records) == 1
    assert 'Invalid crown fireline intensity model' in caplog.records[0].message
    assert result.loc[0, 'tree_fire_intensity'] == pytest.approx((25.0 / 0.0267) ** 1.5)


def test_tree_classification_boundaries_and_decay_combination():
    df = pd.DataFrame({
        'tree_dbh': [30.0, 12.5, 7.5, 7.49],
        'tree_dcy_class_cnfr': [1, np.nan, 0, np.nan],
        'tree_dcy_class_brdlf': [np.nan, 2, 0, np.nan],
    })
    result = _calc_tree_decay_classes(_calc_tree_dbh_classes(df))
    assert result['tree_dbh_class_bc'].tolist() == ['1D', '1M', '2', '3']
    assert result['tree_dcy_class'].iloc[:2].tolist() == [1.0, 2.0]
    assert result['tree_dcy_class'].iloc[2:].isna().all()


def test_tree_density_logs_each_root_cause_at_correct_severity(caplog):
    plots = pd.DataFrame({
        'GlobalID': ['p1'], 'unique_id': ['Unit_Plot_1_2025'],
        'lgtree_plot_radius': [None], 'smtree_plot_radius': [5.64],
        'sapling_plot_radius': [5.64],
    })
    plots = _calc_plot_multipliers(plots)
    trees = _normalize_tree_inputs(pd.DataFrame({
        'GlobalID': ['t1', 't2'], 'ParentGlobalID': ['p1', 'p1'],
        'tree_dbh': [20, 'not measured'],
    }))

    density = _calc_tree_density(plots, trees)
    with caplog.at_level(logging.INFO, logger='fuel_analyst.components.trees'):
        _log_tree_density_issues(plots, pd.DataFrame(), density)

    assert density['tree_dens_ha'].tolist() == [0.0, 0.0]
    codes = {r.issue_code for r in caplog.records}
    assert codes == {'missing_plot_radius', 'non_numeric_tree_dbh'}
    assert all(r.levelname == 'ERROR' for r in caplog.records)
    assert all(r.unique_id == 'Unit_Plot_1_2025' for r in caplog.records)


def test_tree_density_issue_message_names_the_tree_id(caplog):
    plots = pd.DataFrame({
        'GlobalID': ['p1'], 'unique_id': ['Unit_Plot_1_2025'],
        'lgtree_plot_radius': [11.28], 'smtree_plot_radius': [5.64],
        'sapling_plot_radius': [5.64],
    })
    plots = _calc_plot_multipliers(plots)
    trees = _normalize_tree_inputs(pd.DataFrame({
        'GlobalID': ['t1', 't2'], 'ParentGlobalID': ['p1', 'p1'],
        'tree_id': [5, 12], 'tree_dbh': [20, 'not measured'],
    }))
    density = _calc_tree_density(plots, trees)

    with caplog.at_level(logging.INFO, logger='fuel_analyst.components.trees'):
        _log_tree_density_issues(plots, pd.DataFrame(), density)

    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 1
    assert 'tree_id 12' in messages[0]


def test_tree_density_issue_message_falls_back_without_tree_id(caplog):
    # Sapling-merged rows have no tree_id (saplings are tallied by species, not
    # individually tagged) - the message should still identify the source record.
    plots = pd.DataFrame({
        'GlobalID': ['p1'], 'unique_id': ['Unit_Plot_1_2025'],
        'lgtree_plot_radius': [11.28], 'smtree_plot_radius': [5.64],
        'sapling_plot_radius': [5.64],
    })
    plots = _calc_plot_multipliers(plots)
    trees = pd.DataFrame({
        'GlobalID': ['s1'], 'ParentGlobalID': ['p1'], 'tree_dbh': ['not measured'],
        'tree_density_source_table': ['sapling_1.csv'], 'tree_density_source_record_id': ['s1'],
        'tree_density_required': [True], 'tree_count': [1.0],
        '_tree_dbh_raw': ['not measured'], '_tree_dbh_issue': [''], '_tree_dbh_warning': [''],
    })
    density = _calc_tree_density(plots, trees)

    with caplog.at_level(logging.INFO, logger='fuel_analyst.components.trees'):
        _log_tree_density_issues(plots, pd.DataFrame(), density)

    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 1
    assert 'sapling_1.csv record s1' in messages[0]


def test_tree_density_radius_issues_name_the_failing_radius_class(caplog):
    """Two radius classes failing with the same issue_code must not produce two
    byte-identical report lines - each message names which radius field to fix."""
    plots = pd.DataFrame({
        'GlobalID': ['p1'], 'unique_id': ['Unit_Plot_1_2025'],
        'lgtree_plot_radius': [None], 'smtree_plot_radius': [None],
        'sapling_plot_radius': [5.64],
    })
    plots = _calc_plot_multipliers(plots)
    trees = _normalize_tree_inputs(pd.DataFrame({
        'GlobalID': ['t1'], 'ParentGlobalID': ['p1'], 'tree_dbh': [8],
    }))
    density = _calc_tree_density(plots, trees)

    with caplog.at_level(logging.INFO, logger='fuel_analyst.components.trees'):
        _log_tree_density_issues(plots, pd.DataFrame(), density)

    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 2
    assert len(set(messages)) == 2
    assert any('lgtree' in m and 'smtree' not in m for m in messages)
    assert any('smtree' in m and 'lgtree' not in m for m in messages)
    assert {r.issue_code for r in caplog.records} == {'missing_plot_radius'}


def test_tree_density_retains_simultaneous_row_failures():
    plots = _calc_plot_multipliers(pd.DataFrame({
        'GlobalID': ['p1'],
        'lgtree_plot_radius': [11.28], 'smtree_plot_radius': [5.64],
        'sapling_plot_radius': [5.64],
    }))
    trees = _normalize_tree_inputs(pd.DataFrame({
        'GlobalID': ['t1'], 'ParentGlobalID': [None],
        'tree_dbh': ['not measured'],
    }))

    result = _calc_tree_density(plots, trees)

    assert result.loc[0, 'tree_density_issue_codes'] == (
        'missing_parent_id|non_numeric_tree_dbh'
    )
    assert result.loc[0, 'tree_dens_ha'] == 0


def test_tree_density_selects_plot_multiplier_by_dbh_and_tree_count():
    plots = pd.DataFrame({
        'GlobalID': ['p1'], 'plot_lgtree_mult': [25],
        'plot_smtree_mult': [100], 'plot_sapling_mult': [200],
    })
    trees = pd.DataFrame({'ParentGlobalID': ['p1'] * 3, 'tree_dbh': [12.5, 5.0, 4.9], 'tree_count': [2, 2, 2]})
    assert _calc_tree_density(plots, trees)['tree_dens_ha'].tolist() == [50, 200, 400]


def test_unused_invalid_radius_is_logged_as_warning_not_error(caplog):
    plots = pd.DataFrame({
        'GlobalID': ['p1'], 'unique_id': ['Unit_Plot_1_2025'],
        'lgtree_plot_radius': [None], 'smtree_plot_radius': [5.64],
        'sapling_plot_radius': [5.64],
    })
    plots = _calc_plot_multipliers(plots)
    trees = _normalize_tree_inputs(pd.DataFrame({
        'GlobalID': ['t1'], 'ParentGlobalID': ['p1'], 'tree_dbh': [8],
    }))
    density = _calc_tree_density(plots, trees)

    with caplog.at_level(logging.INFO, logger='fuel_analyst.components.trees'):
        _log_tree_density_issues(plots, pd.DataFrame(), density)

    assert density.loc[0, 'tree_dens_ha'] == 100
    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == 'WARNING'
    assert caplog.records[0].issue_code == 'missing_plot_radius'


# ── Species that are not in tree_parameters.csv ──────────────────────────────────────────────────────────────────────

def _species_tables(tree_species, sapling_species=None, live=None, dead=None, tree_parents=None, sapling_parents=None):
    """Build a plot table (two plots, P1 and P2), raw tree and sapling tables, and a parameter table of FDI and PLI."""
    sapling_species = sapling_species if sapling_species is not None else []
    plot_df = pd.DataFrame({'GlobalID': ['g1', 'g2'], 'unique_id': ['P1', 'P2']})
    tree_df = pd.DataFrame({
        'ParentGlobalID': tree_parents if tree_parents is not None else ['g1'] * len(tree_species),
        'tree_species': tree_species,
    })
    sapling_df = pd.DataFrame({
        'ParentGlobalID': sapling_parents if sapling_parents is not None else ['g2'] * len(sapling_species),
        'sapling_species': sapling_species,
        'sapling_live_count': live if live is not None else [1] * len(sapling_species),
        'sapling_dead_count': dead if dead is not None else [0] * len(sapling_species),
    })
    return plot_df, tree_df, sapling_df, pd.DataFrame(index=['FDI', 'PLI'])


def test_exclude_unlisted_species_keeps_everything_when_all_species_are_listed(caplog):
    plot_df, tree_df, sapling_df, params = _species_tables(['FDI', 'PLI', 'FDI'], ['PLI'])
    with caplog.at_level(logging.ERROR, logger='fuel_analyst.components.trees'):
        trees, saplings, excluded = _exclude_unlisted_species(plot_df, tree_df, sapling_df, params)
    assert excluded == []
    assert len(trees) == 3 and len(saplings) == 1
    assert not caplog.records


def test_exclude_unlisted_species_logs_each_plot_and_continues(caplog):
    tables = _species_tables(['ZZ', 'ZZ', 'FDI'], ['QQ'], tree_parents=['g1', 'g2', 'g2'])
    with caplog.at_level(logging.ERROR, logger='fuel_analyst.components.trees'):
        trees, saplings, excluded = _exclude_unlisted_species(*tables)
    assert excluded == ['P1', 'P2']
    logged = {r.unique_id: r.getMessage() for r in caplog.records if 'tree table' in r.getMessage()}
    assert set(logged) == {'P1', 'P2'}
    assert "Species 'ZZ' (1 record in the tree table) is not in tree_parameters.csv" in logged['P1']
    assert all(r.issue_code == 'tree_species_not_in_table' for r in caplog.records)
    assert any("'QQ'" in r.getMessage() and 'sapling table' in r.getMessage() for r in caplog.records)
    assert trees.empty and saplings.empty


def test_exclude_unlisted_species_removes_every_record_of_an_affected_plot_only():
    tables = _species_tables(['FDI', 'ZZ', 'PLI'], ['PLI', 'FDI'], tree_parents=['g1', 'g1', 'g2'],
                             sapling_parents=['g1', 'g2'])
    trees, saplings, excluded = _exclude_unlisted_species(*tables)
    assert excluded == ['P1']
    assert trees['tree_species'].tolist() == ['PLI']
    assert saplings['sapling_species'].tolist() == ['FDI']
    assert trees.index.tolist() == [0] and saplings.index.tolist() == [0]


def test_exclude_unlisted_species_sends_an_unresolved_parent_to_the_general_error_row(caplog):
    tables = _species_tables(['ZZ', 'FDI'], tree_parents=['missing-parent', 'g1'])
    with caplog.at_level(logging.ERROR, logger='fuel_analyst.components.trees'):
        trees, _, excluded = _exclude_unlisted_species(*tables)
    assert excluded == []
    assert len(caplog.records) == 1 and pd.isna(caplog.records[0].unique_id)
    assert 'left out of the tree calculations' in caplog.records[0].getMessage()
    assert trees['tree_species'].tolist() == ['FDI']


def test_exclude_unlisted_species_ignores_empty_entries_and_the_no_sapling_value():
    tables = _species_tables(['FDI', None, np.nan], ['NO_SAPLINGS', None], live=[1, 1])
    _, _, excluded = _exclude_unlisted_species(*tables)
    assert excluded == []


def test_exclude_unlisted_species_reports_no_regen_with_a_count_as_an_unlisted_species(caplog):
    # Only NO_SAPLINGS is a form value for no saplings. A NO_REGEN row with a count would reach the species lookup
    # downstream, so it is reported like any other unlisted code (and ignored when it has no count).
    tables = _species_tables(['FDI'], ['NO_REGEN', 'NO_REGEN'], live=[3, 0])
    with caplog.at_level(logging.ERROR, logger='fuel_analyst.components.trees'):
        _, saplings, excluded = _exclude_unlisted_species(*tables)
    assert excluded == ['P2']
    assert "'NO_REGEN' (1 record in the sapling table)" in caplog.records[0].getMessage()
    assert saplings.empty


def test_exclude_unlisted_species_ignores_unlisted_sapling_rows_without_a_count():
    # A zero or missing count never reaches the height or biomass calculations, so it never stopped a run.
    tables = _species_tables(['FDI'], ['ZZ', 'QQ'], live=[0, np.nan], dead=[0, np.nan])
    _, _, excluded = _exclude_unlisted_species(*tables)
    assert excluded == []


def test_exclude_unlisted_species_counts_a_dead_only_sapling_and_text_counts():
    _, _, excluded = _exclude_unlisted_species(*_species_tables([], ['ZZ'], live=[0], dead=['2']))
    assert excluded == ['P2']


def test_fuel_analyst_continues_and_reports_a_plot_with_an_unlisted_tree_species(tmp_path):
    source = Path(__file__).resolve().parents[2] / 'examples' / 'data' / 'Survey123_Data'
    in_dir = tmp_path / 'Survey123_Data'
    shutil.copytree(source, in_dir)
    trees = pd.read_csv(in_dir / '3_Trees' / 'tree_plot_2.csv')
    parent = trees['ParentGlobalID'].iloc[0]
    trees.loc[trees['ParentGlobalID'] == parent, 'tree_species'] = 'ZZ'
    trees.to_csv(in_dir / '3_Trees' / 'tree_plot_2.csv', index=False)
    out_dir = tmp_path / 'out'

    fuel_analyst(in_dir=str(in_dir), out_dir=str(out_dir), surface_fire_intensity_model='Byram')

    master = pd.read_csv(out_dir / 'master_fuel_df.csv', low_memory=False)
    errors = pd.read_csv(out_dir / 'fuelanalyst_errors.csv', low_memory=False)
    affected = errors.loc[errors['Trees'].astype(str).str.contains("Species 'ZZ'"), 'unique_id']
    assert len(affected) == 1 and len(master) == 20
    stand_columns = [c for c in master.columns if c.startswith('stand_') and 'duff' not in c and 'litter' not in c]
    in_master = master['unique_id'].eq(affected.iloc[0])
    assert master.loc[in_master, stand_columns].isna().all(axis=None)
    # Plain inventory exports keep their schema and the other plots' stand summaries.
    assert not {'conpyro_live_trees_present', 'conpyro_live_tree_density'} & set(master.columns)
    assert master.loc[~in_master, stand_columns].notna().any(axis=None)


def test_exclude_unlisted_species_does_not_attribute_a_parentless_record_to_a_plot_without_a_global_id(caplog):
    # A null parent must not resolve to a plot whose own GlobalID is also null (pandas maps null keys to each other).
    plot_df, tree_df, sapling_df, params = _species_tables(['ZZ', 'FDI'], tree_parents=[np.nan, 'g1'])
    plot_df.loc[1, 'GlobalID'] = np.nan
    with caplog.at_level(logging.ERROR, logger='fuel_analyst.components.trees'):
        trees, _, excluded = _exclude_unlisted_species(plot_df, tree_df, sapling_df, params)
    assert excluded == []
    assert len(caplog.records) == 1 and pd.isna(caplog.records[0].unique_id)
    assert trees['tree_species'].tolist() == ['FDI']


def test_fuel_analyst_completes_when_every_plot_has_an_unlisted_species(tmp_path):
    # Every tree and sapling record is removed, which leaves empty tables for the tree calculations.
    source = Path(__file__).resolve().parents[2] / 'examples' / 'data' / 'Survey123_Data'
    in_dir = tmp_path / 'Survey123_Data'
    shutil.copytree(source, in_dir)
    tree_path = in_dir / '3_Trees' / 'tree_plot_2.csv'
    trees = pd.read_csv(tree_path)
    trees['tree_species'] = trees['tree_species'].where(trees['tree_species'].isna(), 'ZZ')
    trees.to_csv(tree_path, index=False)
    sapling_path = in_dir / '3_Trees' / 'sapling_1.csv'
    saplings = pd.read_csv(sapling_path)
    keep = saplings['sapling_species'].isna() | saplings['sapling_species'].eq('NO_SAPLINGS')
    saplings['sapling_species'] = saplings['sapling_species'].where(keep, 'ZZ')
    saplings.to_csv(sapling_path, index=False)
    out_dir = tmp_path / 'out'

    fuel_analyst(in_dir=str(in_dir), out_dir=str(out_dir), surface_fire_intensity_model='Byram')

    master = pd.read_csv(out_dir / 'master_fuel_df.csv', low_memory=False)
    errors = pd.read_csv(out_dir / 'fuelanalyst_errors.csv', low_memory=False)
    stand_columns = [c for c in master.columns if c.startswith('stand_') and 'duff' not in c and 'litter' not in c]
    assert len(master) == 20
    assert master[stand_columns].isna().all(axis=None)
    assert errors['Trees'].astype(str).str.contains("Species 'ZZ'").sum() == 20


def test_plot_with_an_unlisted_tree_species_is_left_out_of_the_model_inputs(tmp_path):
    # The plot keeps valid plot-level species and canopy cover, so without the exclusion marker its missing canopy fuels
    # would be written as 0 and ConPyro would model it with fuels that were never calculated.
    source = Path(__file__).resolve().parents[2] / 'examples' / 'data' / 'Survey123_Data'
    in_dir = tmp_path / 'Survey123_Data'
    shutil.copytree(source, in_dir)
    tree_path = in_dir / '3_Trees' / 'tree_plot_2.csv'
    trees = pd.read_csv(tree_path)
    plot_ids = pd.read_csv(in_dir / '3_Trees' / 'survey_0.csv')[['GlobalID']]
    parent = trees['ParentGlobalID'].iloc[0]
    trees.loc[trees['ParentGlobalID'] == parent, 'tree_species'] = 'ZZ'
    trees.to_csv(tree_path, index=False)
    out_dir = tmp_path / 'out'

    fuel_analyst(in_dir=str(in_dir), out_dir=str(out_dir), surface_fire_intensity_model='Byram',
                 gen_conpyro_df=True, gen_fofem_consume_df=True)

    errors = pd.read_csv(out_dir / 'fuelanalyst_errors.csv', low_memory=False)
    excluded = errors.loc[errors['Trees'].astype(str).str.contains("Species 'ZZ'"), 'unique_id'].iloc[0]
    conpyro = pd.read_csv(out_dir / 'conpyro_df.csv', low_memory=False).set_index('unique_id')
    assert excluded not in conpyro.index
    others = conpyro
    assert others['stand_density'].notna().sum() > 0 and others['stand_type'].notna().sum() > 0
    assert '_trees_excluded' not in conpyro.columns
    master = pd.read_csv(out_dir / 'master_fuel_df.csv', low_memory=False)
    assert '_trees_excluded' not in master.columns and len(master) == len(plot_ids)
    consume = pd.read_csv(out_dir / 'fofem_consume_si_df.csv', low_memory=False)
    expected = master['conpyro_live_trees_present'].notna().sum()
    assert len(consume) == expected


# ── Highly decayed trees with no measured height ─────────────────────────────────────────────────────────────────────

def _decayed_trees(rows):
    """Plot table, tree table, and the real species table for (plot, tree_id, species, decay class, dbh, height, density) rows."""
    params = pd.read_csv(
        Path(__file__).resolve().parents[2] / 'src' / 'fuel_analyst' / 'supporting_data' / 'tree_parameters.csv'
    ).set_index('Species')
    df = pd.DataFrame({'GlobalID': ['g1', 'g2'], 'unique_id': ['P1', 'P2']})
    tree_df = pd.DataFrame(rows, columns=['ParentGlobalID', 'tree_id', 'tree_species', 'tree_dcy_class_cnfr',
                                          'tree_dcy_class_brdlf', 'tree_dbh', 'tree_ht', 'tree_dens_ha'])
    return df, tree_df, params


def test_a_highly_decayed_tree_without_a_height_is_modelled_from_its_dbh_and_reported(caplog):
    df, tree_df, params = _decayed_trees([['g1', 7, 'FDI', 7, np.nan, 25.0, np.nan, 50.0]])
    tree_df = _calc_tree_missing_heights(tree_df, params)
    assert tree_df.loc[0, 'tree_ht_modeled'] > 0
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.components.trees'):
        _log_decayed_tree_height_issues(df, tree_df)
    [record] = caplog.records
    assert record.levelno == logging.WARNING
    assert (record.unique_id, record.issue_code) == ('P1', 'decayed_tree_height_modeled')
    assert 'tree_id 7' in record.getMessage() and 'modelled from the DBH' in record.getMessage()


def test_a_highly_decayed_tree_with_neither_dbh_nor_height_is_reported_as_not_modellable(caplog):
    df, tree_df, params = _decayed_trees([['g1', 4, 'FDI', 9, np.nan, np.nan, np.nan, 50.0]])
    tree_df = _calc_tree_missing_heights(tree_df, params)
    assert not tree_df.loc[0, 'tree_ht_modeled'] > 0
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.components.trees'):
        _log_decayed_tree_height_issues(df, tree_df)
    [record] = caplog.records
    assert record.levelno == logging.ERROR
    assert (record.unique_id, record.issue_code) == ('P1', 'decayed_tree_not_modellable')
    assert 'tree_id 4' in record.getMessage() and 'no biomass is calculated' in record.getMessage()


def test_a_highly_decayed_tree_with_a_height_but_no_dbh_is_reported_as_an_error(caplog):
    df, tree_df, params = _decayed_trees([['g1', 6, 'FDI', 8, np.nan, np.nan, 14.0, 50.0]])
    tree_df = _calc_tree_missing_heights(tree_df, params)
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.components.trees'):
        _log_decayed_tree_height_issues(df, tree_df)
    [record] = caplog.records
    assert record.levelno == logging.ERROR
    assert (record.unique_id, record.issue_code) == ('P1', 'decayed_tree_dbh_missing')
    assert 'tree_id 6' in record.getMessage() and 'no DBH, so no biomass is calculated' in record.getMessage()


def test_the_decayed_tree_report_names_every_tree_of_a_plot_once_per_issue(caplog):
    df, tree_df, params = _decayed_trees([
        ['g1', 1, 'FDI', 7, np.nan, 25.0, np.nan, 50.0],
        ['g1', 2, 'AT', np.nan, 5, 20.0, np.nan, 50.0],
        ['g1', 3, 'FDI', 8, np.nan, np.nan, np.nan, 50.0],
        ['g2', 5, 'FDI', 7, np.nan, 25.0, np.nan, 50.0],
    ])
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.components.trees'):
        _log_decayed_tree_height_issues(df, _calc_tree_missing_heights(tree_df, params))
    messages = {(r.unique_id, r.issue_code): r.getMessage() for r in caplog.records}
    assert set(messages) == {('P1', 'decayed_tree_height_modeled'), ('P1', 'decayed_tree_not_modellable'),
                             ('P2', 'decayed_tree_height_modeled')}
    assert messages[('P1', 'decayed_tree_height_modeled')].startswith('2 highly decayed trees have')
    assert 'tree_id 1, 2' in messages[('P1', 'decayed_tree_height_modeled')]
    assert messages[('P2', 'decayed_tree_height_modeled')].startswith('1 highly decayed tree has')


def test_the_decayed_tree_report_skips_trees_that_are_not_highly_decayed_or_have_no_density(caplog):
    df, tree_df, params = _decayed_trees([
        ['g1', 1, 'FDI', 2, np.nan, 25.0, np.nan, 50.0],     # live tree: its height is not modelled here
        ['g1', 2, 'FDI', 7, np.nan, 25.0, 18.0, 50.0],       # highly decayed with a measured height
        ['g1', 3, 'FDI', 7, np.nan, np.nan, np.nan, 0.0],    # highly decayed but no density
        ['g1', 4, 'AT', np.nan, 4, np.nan, np.nan, 50.0],    # broadleaf below the decayed threshold (5)
    ])
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.components.trees'):
        _log_decayed_tree_height_issues(df, _calc_tree_missing_heights(tree_df, params))
    assert not caplog.records


def test_the_decayed_tree_report_puts_an_unresolvable_plot_in_the_general_row(caplog):
    df, tree_df, params = _decayed_trees([['unknown', 1, 'FDI', 7, np.nan, 25.0, np.nan, 50.0]])
    with caplog.at_level(logging.WARNING, logger='fuel_analyst.components.trees'):
        _log_decayed_tree_height_issues(df, _calc_tree_missing_heights(tree_df, params))
    [record] = caplog.records
    assert pd.isna(record.unique_id)
