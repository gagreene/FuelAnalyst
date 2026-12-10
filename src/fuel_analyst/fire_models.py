# -*- coding: utf-8 -*-
"""
Created on Sun Feb 2, 11:15:00 2026

@author: Gregory A. Greene
"""
__author__ = ['Gregory A. Greene']

import inspect
import logging
import math
import numbers
import os
from contextlib import nullcontext
from datetime import date
from numpy import array, asarray, bool_, column_stack, full, isfinite, ma, nan
import pandas as pd
from tempfile import TemporaryDirectory
from typing import Optional

from .components import error_handling
from .components import fofem_units
from .components import fofem_moisture
from .components import helper
from .components import season_calendar

# Re-export the public fire-modelling defaults.
from .components._default_configs import FLAME_COMPONENT_COLUMNS, default_fire_modelling_dict
from ._vendor.conpyro import conpyro
from ._vendor.conpyro.components.surface_fuel_consumption import SFC
import flame_components as fc
import tqdm
import concurrent.futures

logger = logging.getLogger(__name__)
try:
    from tqdm.contrib.concurrent import process_map
    _TQDM_PROCESS_MAP_AVAILABLE = True
except ImportError:
    _TQDM_PROCESS_MAP_AVAILABLE = False

# Matches pyfofem's Burnup _FIRE_BOUNDS['ti'] (surface fire residence time,
# seconds) -- pyfofem-fire-effects, src/pyfofem/components/burnup.py. Below
# the min, Burnup hard-fails (BurnupError 11) and silently skips the
# consumption/emissions merge; above the max, Burnup already clips
# internally. Re-verify these against pyfofem if it's updated.
_FOFEM_MIN_FLAME_RES_TIME_S = 10.0
_FOFEM_MAX_FLAME_RES_TIME_S = 200.0


def _calc_by_surface_consumption(subset_df: pd.DataFrame):
    """
    Calculate duff/litter/woody consumption for the treeless BY surface domain.

    :param subset_df: BY plot/weather rows with measured surface loads and weather.
    :return: Masked consumption array in kg/m2 from the existing ConPyro SFC
        component, including its input limits and consumption bounds.
    """
    fields = ['duff_fuel_load', 'litter_fuel_load', 'woody_fuel_load', 'bui']
    values = subset_df[fields].apply(pd.to_numeric, errors='coerce')
    values = values.where(isfinite(values))
    consumption = SFC()
    consumption.initialize_sfc(
        fuel_type=None,
        ffmc=subset_df['ffmc'].to_numpy(dtype=float),
        bui=values['bui'].to_numpy(dtype=float),
        ffl=values[['duff_fuel_load', 'litter_fuel_load']].sum(axis=1, min_count=2).to_numpy(dtype=float),
        wfl=values['woody_fuel_load'].to_numpy(dtype=float),
        gfl=full(len(subset_df), 0.),
        pct_cnfr=full(len(subset_df), 0.),
    )
    # Adapter for the pinned vendor: run_sfc reads self.cfo_model despite accepting
    # it as an argument. Select a non-CFIS model so BY consumption uses measured
    # surface loads and BUI, not an FBP forest-type surrogate. Real-engine tests
    # cover this contract; recheck it during vendor refreshes.
    consumption.cfo_model = full(len(subset_df), 5)
    consumption.run_sfc(consumption.cfo_model)
    # Some vendor equation branches discard input masks (notably missing BUI).
    # Retain the full consumed-input mask at this adapter boundary.
    return ma.masked_where(values.isna().any(axis=1).to_numpy(), consumption.sfc)


def _calc_instand_ws(df: pd.DataFrame) -> pd.DataFrame:
    """
    Calculate in-stand wind speed.

    :param df: DataFrame with required columns: 'ws', 'canopy_cover', 'ht_ovrstry_live', 'fsg'.
    :return: DataFrame with new in-stand wind speed values.
    """
    # Verify that required columns exist
    required_cols = ['ws', 'canopy_cover', 'ht_ovrstry_live', 'fsg']
    missing_cols = set(required_cols) - set(df.columns)
    if missing_cols:
        raise ValueError(f'Required columns for in-stand wind speed calculation not found in DataFrame: {missing_cols}')

    # Calculate in-stand wind speed
    df['instand_ws_model'] = pd.Series([nan] * len(df), dtype='object')
    df['instand_ws_mps'] = full(len(df), nan)
    # Use Albini and Baughman (1979) model
    valid_mask = df[required_cols].notna().all(axis=1)
    df.loc[valid_mask, 'instand_ws_model'] = 'Albini and Baughman (1979)'
    df.loc[valid_mask, 'instand_ws_mps'] = fc.get_mid_flame_ws(
        wind_speed = df.loc[valid_mask, 'ws'].to_numpy(),
        canopy_cover = df.loc[valid_mask, 'canopy_cover'].to_numpy(),
        canopy_ht = df.loc[valid_mask, 'ht_ovrstry_live'].to_numpy(),
        canopy_baseht = df.loc[valid_mask, 'fsg'].to_numpy(),
        units = 'SI'
    )

    return df


def _calc_flame_length_m(df: pd.DataFrame) -> pd.DataFrame:
    """
    Calculate flame length using FLAME components.

    :param df: DataFrame with required columns.
    :return: Series with flame length values.
    """
    # Verify that required columns exist
    required_cols = ['fire_type', 'hfi', 'ht_ovrstry_live']
    missing_cols = set(required_cols) - set(df.columns)
    if missing_cols:
        raise ValueError(f'Required columns for flame length calculation not found in DataFrame: {missing_cols}')

    # Model flame length
    df['flame_length_model'] = pd.Series([nan] * len(df), dtype='object')
    df['flame_length_m'] = full(len(df), nan)

    # Use Butler_HEAD model for crown fires (add value to stand height)
    crown_fire = (df['fire_type'] == 3) & (df['hfi'] >= 0)
    df.loc[crown_fire, 'flame_length_model'] = 'Butler et al. (2004)'
    df.loc[crown_fire, 'flame_length_m'] = fc.get_flame_length(
        model='Butler_HEAD',
        fire_intensity=df.loc[crown_fire, 'hfi'].to_numpy()
    ) + df.loc[crown_fire, 'ht_ovrstry_live'].to_numpy()

    # Use Byram_HEAD model for other fires
    other_fire = (df['fire_type'] != 3) & (df['hfi'] >= 0)
    df.loc[other_fire, 'flame_length_model'] = 'Byram (1959)'
    df.loc[other_fire, 'flame_length_m'] = fc.get_flame_length(
        model='Byram_HEAD',
        fire_intensity=df.loc[other_fire, 'hfi'].to_numpy()
    )

    return df


def _calc_flame_height(
        df: pd.DataFrame,
        fh_model: str = 'Nelson',
        recalc_crown_fire: bool = False
) -> pd.DataFrame:
    """
    Calculate flame height using the Nelson model.

    :param df: DataFrame with required columns.
    :param fh_model: Model used to estimate flame height (only "Nelson" & "Finney" models are currently supported).
    :param recalc_crown_fire: If True, recalculate existing crown fire flame heights using Finney model.
    :return: DataFrame with flame height values.
    """
    if recalc_crown_fire:
        # Verify that required columns for the Finney model exist
        required_cols = ['flame_length_m', 'flame_tilt_deg', 'slope']
        missing_cols = set(required_cols) - set(df.columns)
        if missing_cols:
            raise ValueError(f'Required columns for flame length calculation not found in DataFrame: {missing_cols}')

        # Use Finney model for crown fires only
        crown_fire = (df['fire_type'] == 3) & (df['hfi'] >= 0)
        df.loc[crown_fire, 'flame_ht_model'] = 'Finney and Martin (1992)'
        df.loc[crown_fire, 'flame_ht_m'] = fc.get_flame_height(
            model='Finney',
            flame_length=df.loc[crown_fire, 'flame_length_m'].to_numpy(),
            flame_tilt=df.loc[crown_fire, 'flame_tilt_deg'].to_numpy(),
            slope_angle=df.loc[crown_fire, 'slope'].to_numpy(),
            slope_units='percent'
        )
    else:
        # Verify that required columns for the Nelson model exist
        required_cols = ['fire_type', 'hfi', 'instand_ws_mps', 'flame_length_m']
        missing_cols = set(required_cols) - set(df.columns)
        if missing_cols:
            raise ValueError(f'Required columns for flame length calculation not found in DataFrame: {missing_cols}')

        # Calculate flame height
        df['flame_ht_model'] = pd.Series([nan] * len(df), dtype='object')
        df['flame_ht_m'] = full(len(df), nan)
        # Use Nelson model
        nelson_model = df['instand_ws_mps'].notna() & df['hfi'].notna() & df['fire_type'].notna()
        df.loc[nelson_model, 'flame_ht_model'] = 'Nelson and Adkins (1986)'
        df.loc[nelson_model, 'flame_ht_m'] = fc.get_flame_height(
            model='Nelson',
            flame_length=df.loc[nelson_model, 'flame_length_m'].to_numpy(),
            fire_type=df.loc[nelson_model, 'fire_type'].to_numpy(),
            fire_intensity=df.loc[nelson_model, 'hfi'].to_numpy(),
            midflame_ws=df.loc[nelson_model, 'instand_ws_mps'].to_numpy()
        )

    return df


def _calc_flame_tilt(df: pd.DataFrame) -> pd.Series:
    """
    Calculate flame tilt using FLAME components.

    :param df: DataFrame with required columns.
    :return: Series with flame tilt values.
    """
    # Verify that required columns exist
    required_cols = ['fire_type', 'hfi']
    missing_cols = set(required_cols) - set(df.columns)
    if missing_cols:
        raise ValueError(f'Required columns for flame tilt calculation not found in DataFrame: {missing_cols}')

    # Calculate flame tilt
    df['flame_tilt_model'] = pd.Series([nan] * len(df), dtype='object')
    df['flame_tilt_deg'] = full(len(df), nan)
    # Use Butler model for crown fires
    butler_model = (df['fire_type'] == 3) & (df['hfi'] >= 0)
    df.loc[butler_model, 'flame_tilt_model'] = 'Butler et al. (2004)'
    df.loc[butler_model, 'flame_tilt_deg'] = fc.get_flame_tilt(
        model='Butler',
        wind_speed=df.loc[butler_model, 'ws'].to_numpy(),
        wind_speed_units='kph',
        canopy_ht=df.loc[butler_model, 'ht_ovrstry_live'].to_numpy()
    )

    # Use Standard model if slope is less than 10% and not a crown fire
    standard_model = (df['fire_type'] != 3) & (df['hfi'] >= 0) & (df['slope'] <= 10)
    df.loc[standard_model, 'flame_tilt_model'] = 'Standard Geometry'
    df.loc[standard_model, 'flame_tilt_deg'] = fc.get_flame_tilt(
        model='Standard',
        flame_length=df.loc[standard_model, 'flame_length_m'].to_numpy(),
        flame_height=df.loc[standard_model, 'flame_ht_m'].to_numpy()
    )

    # Use Finney model if slope is greater than 10% and not a crown fire
    finney_model = (df['fire_type'] != 3) & (df['hfi'] >= 0) & (df['slope'] > 10)
    df.loc[finney_model, 'flame_tilt_model'] = 'Finney and Martin (1992)'
    df.loc[finney_model, 'flame_tilt_deg'] = fc.get_flame_tilt(
        model='Finney',
        flame_length=df.loc[finney_model, 'flame_length_m'].to_numpy(),
        flame_height=df.loc[finney_model, 'flame_ht_m'].to_numpy(),
        slope_angle=df.loc[finney_model, 'slope'].to_numpy(),
        slope_units='percent'
    )

    return df


def _calc_flame_res_time(df: pd.DataFrame, force_flame_res_time_limits: bool = True) -> pd.DataFrame:
    """
    Calculate flame residence time using FLAME components.

    Optionally clips the result to FOFEM/Burnup's valid residence-time
    range (see :data:`_FOFEM_MIN_FLAME_RES_TIME_S` /
    :data:`_FOFEM_MAX_FLAME_RES_TIME_S`) so out-of-range scenarios are
    adjusted rather than silently dropped from Burnup's consumption/
    emissions merge (``BurnupError`` 11 below the min; Burnup already
    clips internally above the max).

    :param df: DataFrame with required columns.
    :param force_flame_res_time_limits: If True (default), clip
        ``flame_res_time_sec`` values below :data:`_FOFEM_MIN_FLAME_RES_TIME_S`
        up to that minimum, and values above :data:`_FOFEM_MAX_FLAME_RES_TIME_S`
        down to that maximum.
    :return: DataFrame with flame residence time values, plus
        ``flame_res_time_sec_orig`` (the unclipped value) and
        ``flame_res_time_comment`` (set on rows that were clipped,
        blank/``NA`` elsewhere).
    """
    # Verify that required columns exist
    required_cols = ['hros', 'tfc', 'instand_ws_mps']
    missing_cols = set(required_cols) - set(df.columns)
    if missing_cols:
        raise ValueError(f'Required columns for flame resident time calculation not found in DataFrame: {missing_cols}')

    # Calculate flame residence time
    df['flame_res_time_model'] = pd.Series([nan] * len(df), dtype='object')
    df['flame_res_time_min'] = full(len(df), nan)
    df['flame_res_time_sec'] = full(len(df), nan)
    # Use Nelson and Adkins (1988) model
    valid_mask = df[required_cols].notna().all(axis=1)
    df.loc[valid_mask, 'flame_res_time_model'] = 'Nelson and Adkins (1988)'
    df.loc[valid_mask, 'flame_res_time_min'] = fc.get_flame_residence_time(
        ros=df.loc[valid_mask, 'hros'].to_numpy(),
        fuel_consumption=df.loc[valid_mask, 'tfc'].to_numpy(),
        midflame_ws=df.loc[valid_mask, 'instand_ws_mps'].to_numpy(),
        units='min'
    )
    df.loc[valid_mask, 'flame_res_time_sec'] = df.loc[valid_mask, 'flame_res_time_min'] * 60

    df['flame_res_time_sec_orig'] = df['flame_res_time_sec']
    df['flame_res_time_comment'] = pd.Series([pd.NA] * len(df), dtype='object')
    if force_flame_res_time_limits:
        too_low = df['flame_res_time_sec'] < _FOFEM_MIN_FLAME_RES_TIME_S
        too_high = df['flame_res_time_sec'] > _FOFEM_MAX_FLAME_RES_TIME_S
        adjusted = (too_low | too_high) & df['flame_res_time_sec'].notna()
        df.loc[too_low, 'flame_res_time_sec'] = _FOFEM_MIN_FLAME_RES_TIME_S
        df.loc[too_high, 'flame_res_time_sec'] = _FOFEM_MAX_FLAME_RES_TIME_S
        df.loc[adjusted, 'flame_res_time_comment'] = (
            'Flame residence time values adjusted to fit within FOFEM limits'
        )
        # Keep flame_res_time_min consistent with the (possibly clipped)
        # seconds value, since _calc_flame_depth() consumes minutes.
        df.loc[adjusted, 'flame_res_time_min'] = df.loc[adjusted, 'flame_res_time_sec'] / 60

    return df


def _calc_flame_depth(df: pd.DataFrame) -> pd.DataFrame:
    """
    Calculate flame depth using FLAME components.

    :param df: DataFrame with required columns.
    :return: DataFrame with flame depth values.
    """
    # Verify that required columns exist
    required_cols = ['hros', 'flame_res_time_min']
    missing_cols = set(required_cols) - set(df.columns)
    if missing_cols:
        raise ValueError(f'Required columns for flame depth calculation not found in DataFrame: {missing_cols}')

    # Calculate flame depth
    df['flame_depth_model'] = pd.Series([nan] * len(df), dtype='object')
    df['flame_depth_m'] = full(len(df), nan)
    # Use Fons et al. (1963) model
    valid_mask = df[required_cols].notna().all(axis=1)
    df.loc[valid_mask, 'flame_depth_model'] = 'Fons et al. (1963)'
    df.loc[valid_mask, 'flame_depth_m'] = fc.get_flame_depth(
        ros=df.loc[valid_mask, 'hros'].to_numpy(),
        res_time=df.loc[valid_mask, 'flame_res_time_min'].to_numpy(),
    )

    return df


def _conpyro_supports(parameter: str) -> bool:
    """
    Check whether the bundled ConPyro's initialize() accepts a keyword.

    Settings that only newer ConPyro releases accept (such as cf_thresh) are passed only when the vendored copy
    declares them, so the wrapper keeps working with the older copy until ConPyro is vendored again.

    :param parameter: Keyword name of conpyro.ConPyro.initialize().
    :return: True when initialize() declares the keyword.
    """
    return parameter in inspect.signature(conpyro.ConPyro.initialize).parameters


def _get_cf_thresh(subset_df: pd.DataFrame, input_params: dict):
    """
    Return the crown fire occurrence probability threshold of one ConPyro run.

    :param subset_df: ConPyro input rows of the run, in the order passed to ConPyro.
    :param input_params: ConPyro input parameter dictionary; a missing or None cf_thresh (dictionaries written
        before the setting existed) means 0.5.
    :return: The scalar threshold, or for "use_csv" a float array aligned row by row with subset_df whose blank
        cells stay NaN (ConPyro uses 0.5 for a missing threshold). Values are checked by _validate_cf_thresh().
    """
    threshold = input_params.get('cf_thresh', 0.5)
    if threshold is None:
        return 0.5
    if isinstance(threshold, str) and threshold == 'use_csv':
        return pd.to_numeric(subset_df['cf_thresh'], errors='coerce').to_numpy(dtype=float)
    return float(threshold)


def _get_fofem_fire_csv(fire_csv_path: str, out_dir: str, plot_id_col: str) -> Optional[str]:
    """
    Exclude explicitly non-burning scenarios from a FOFEM stage's fire inputs.

    :param fire_csv_path: Original ConPyro results CSV; this file is never modified.
    :param out_dir: Stage output directory for a filtered copy when needed.
    :param plot_id_col: Column identifying plots in the fire results.
    :return: Original or filtered CSV path, or None if no scenarios remain. Log skipped
        scenarios by plot and write a filtered CSV only when burning scenarios remain.
    """
    fire_df = pd.read_csv(fire_csv_path, low_memory=False)
    if fire_df.empty:
        return None
    if 'fire_type' not in fire_df.columns:
        return fire_csv_path
    nonburning = fire_df['fire_type'].eq(0).fillna(False)
    if not nonburning.any():
        return fire_csv_path

    stage = os.path.basename(out_dir).replace('_', ' ')
    for plot_id, rows in fire_df.loc[nonburning].groupby(plot_id_col, dropna=False):
        logger.warning(
            f'Skipped {len(rows)} non-burning scenario(s) (fire_type=0) in {stage}. '
            'ConPyro results are retained; fire effects are not modelled for these scenarios.',
            extra={'unique_id': plot_id, 'issue_code': 'fofem_nonburning_scenario'},
        )
    burning_df = fire_df.loc[~nonburning]
    if burning_df.empty:
        return None
    filtered_path = os.path.join(out_dir, 'conpyro_burning_scenarios.csv')
    scenario_column = fofem_units.FOFEM_SCENARIO_ID
    helper.export_csv(burning_df.drop(columns=scenario_column, errors='ignore'), filtered_path)
    if scenario_column not in burning_df:
        return filtered_path
    stage_input = os.path.join(os.path.dirname(fire_csv_path), f'{os.path.basename(out_dir)}_burning.csv')
    helper.export_csv(burning_df, stage_input)
    return stage_input


def _get_stand_codes(values: pd.Series):
    """
    Preserve forest labels while restoring numeric stand codes read from mixed CSVs.

    :param values: Stand-type column containing text labels and optional numeric codes.
    :return: Object array accepted by ConPyro, including numeric grass code 10.
    """
    result = values.astype(object).copy()
    numeric = pd.to_numeric(values, errors='coerce')
    recognized = numeric.isin([0, 1, 2, 3, 4, 5, 10, 20, 21, 22])
    result.loc[recognized] = numeric.loc[recognized].astype(int)
    return result.to_numpy()


def _has_burning_scenarios(df: pd.DataFrame) -> bool:
    """
    Check whether there are scenarios eligible for fire-effects modelling.

    :param df: Fire results, optionally including the ConPyro fire type.
    :return: True when any row is present and not explicitly non-burning.
    """
    return not df.empty and ('fire_type' not in df or not df['fire_type'].eq(0).fillna(False).all())


def _log_cfis_fuel_type_issues(df: pd.DataFrame, input_params: dict, plot_id_col: str = 'unique_id') -> None:
    """
    Log a warning for each plot whose CFIS surface fuel consumption is calculated without an FBP fuel type.

    Only the CFIS crown fire initiation model (cfo_model 10) uses the FBP fuel type, in its surface fuel consumption.
    ConPyro receives the fuel types of a run only when every plot of the same weather date and time has one (this
    mirrors _single_run_fire_behavior()). Otherwise CFIS calculates surface fuel consumption without a fuel type, which
    gives the value of the other crown fire initiation models, and nothing else reports it. A plot with no fuel type is
    logged with its own message. A plot that has one but shares its date and time with such a plot is logged
    separately, since it loses its fuel type too.

    :param df: ConPyro input DataFrame, with the plot ID column and an fbp_fuel_type column.
    :param input_params: ConPyro input parameter dictionary (cfo_model, wx_date, and time).
    :param plot_id_col: Name of the plot ID column (conpyro_params['plot_id_col_name']); the warnings are tagged with
        its values as the plot unique ID.
    :return: None. Logs warnings through error_handling.
    """
    if 'fbp_fuel_type' not in df.columns:
        return
    if input_params.get('cfo_model') == 'use_csv':
        cfis_rows = pd.to_numeric(df['cfo_model'], errors='coerce').eq(10)
    else:
        cfis_rows = pd.Series(input_params.get('cfo_model') == 10, index=df.index)
    if not cfis_rows.any():
        return

    # ConPyro runs one task per weather date and time when those come from the CSV, otherwise one task for all rows
    keys = [column for column in ('wx_date', 'time') if input_params.get(column) == 'use_csv']
    groups = [group for _, group in df.groupby(keys, dropna=False)] if keys else [df]

    missing_plots, lost_plots = [], []
    for group in groups:
        no_type = group['fbp_fuel_type'].isna()
        group_cfis = cfis_rows.loc[group.index]
        if not no_type.any() or not group_cfis.any():
            continue
        ids = group[plot_id_col] if plot_id_col in group.columns else pd.Series(pd.NA, index=group.index)
        missing_plots.extend(ids[group_cfis & no_type])
        lost_plots.extend(ids[group_cfis & ~no_type])

    missing_plots = list(dict.fromkeys(missing_plots))
    lost_plots = [unique_id for unique_id in dict.fromkeys(lost_plots) if unique_id not in missing_plots]
    for unique_id in missing_plots:
        logger.warning(
            'No FBP fuel type for this plot, so the CFIS model (cfo_model 10) calculated its surface fuel consumption '
            'without one, which gives the value of the other crown fire initiation models. Run '
            'process_fbp_fuel_type() on the ConPyro input first to assign fuel types.',
            extra={'unique_id': unique_id, 'issue_code': 'cfis_missing_fuel_type'},
        )
    for unique_id in lost_plots:
        logger.warning(
            'This plot has an FBP fuel type, but ConPyro uses fuel types only when every plot with the same weather '
            'date and time has one, so the CFIS model (cfo_model 10) calculated its surface fuel consumption without '
            'it. Another plot has no fuel type (see its entry).',
            extra={'unique_id': unique_id, 'issue_code': 'cfis_fuel_type_not_used'},
        )


def _log_csv_season_issues(df: pd.DataFrame, input_params: dict, plot_id_col: str = 'unique_id') -> None:
    """
    Log a warning for each plot with rows whose "use_csv" moisture season cannot be resolved.

    The season of each row comes from the conpyro_season column, a canonical label in the older season column, or
    the weather date (see season_calendar.resolve_csv_seasons()). A row with none of these is run without a season,
    so ConPyro falls back to FFMC-only moisture for it. The check runs here, in the parent process, because log
    records raised inside the ConPyro worker processes are not collected. One warning is written per plot and reason,
    with the number of affected rows.

    :param df: ConPyro input DataFrame, with conpyro_season and/or season columns.
    :param input_params: ConPyro input parameter dictionary (season and wx_date).
    :param plot_id_col: Name of the plot ID column (conpyro_params['plot_id_col_name']); the warnings are tagged with
        its values as the plot unique ID.
    :return: None. Logs warnings through error_handling.
    """
    if input_params.get('season') != 'use_csv' or df.empty:
        return
    wx_setting = input_params.get('wx_date')
    if wx_setting == 'use_csv':
        date_options = [None]
    else:
        date_options = list(wx_setting) if isinstance(wx_setting, (list, tuple)) else [wx_setting]
    counts = {}
    for wx_date in date_options:
        _, reasons = season_calendar.resolve_csv_seasons(df, wx_date)
        unusable = reasons.ne('')
        if not unusable.any():
            continue
        ids = (df.loc[unusable, plot_id_col] if plot_id_col in df.columns
               else pd.Series(pd.NA, index=df.index[unusable]))
        for unique_id, reason in zip(ids, reasons[unusable]):
            counts[(unique_id, reason)] = counts.get((unique_id, reason), 0) + 1
    for (unique_id, reason), rows in counts.items():
        logger.warning(
            f'ConPyro season unresolved for {rows} row(s): {reason}. These rows run without a season, so ConPyro '
            f'uses FFMC-only moisture for them. Supply a conpyro_season column (Sp, Sp-Su, Su, or F) or a valid '
            f'wx_date.',
            extra={'unique_id': unique_id, 'issue_code': 'conpyro_season_unresolved'},
        )


def _log_missing_by_surface_inputs(df: pd.DataFrame, plot_id_col: str) -> None:
    """
    Report unusable inputs to explicit BY consumption before worker dispatch.

    :param df: ConPyro inputs after stand and surface-model filtering.
    :param plot_id_col: Column identifying plots in the input dataframe.
    :return: None. Logs one WARNING per affected plot naming invalid input fields and counts;
        does not replace missing fuel loads or change the input dataframe.
    """
    category = df.get('surface_fuel_type', pd.Series('', index=df.index))
    rows = df.loc[category.eq('forest_floor')]
    if rows.empty:
        return
    fields = ['duff_fuel_load', 'litter_fuel_load', 'woody_fuel_load', 'bui']
    values = rows[fields].apply(pd.to_numeric, errors='coerce')
    invalid = ~isfinite(values)
    affected = rows.loc[invalid.any(axis=1)]
    for plot_id, group in affected.groupby(plot_id_col, dropna=False):
        missing = [field for field in fields if invalid.loc[group.index, field].any()]
        logger.warning(
            'BY surface consumption is unknown for %s of %s scenario(s) with missing, nonnumeric, '
            'or nonfinite %s. SFC remains missing; no zero is substituted. Check source '
            'fuel loads and weather BUI, then regenerate the ConPyro/weather inputs.',
            len(group), int(rows[plot_id_col].eq(plot_id).sum()), ', '.join(missing),
            extra={'unique_id': plot_id, 'issue_code': 'conpyro_by_consumption_inputs_missing'},
        )


def _log_missing_shrub_proxy_loads(df, plot_id_col):
    """
    Report missing components of shrub-proxy consumption once per plot.

    :param df: ConPyro inputs after stand and surface-model filtering.
    :param plot_id_col: Column identifying plots in the input dataframe.
    :return: None. Logs plot warnings without changing input values.
    """
    surface_type = df.get('surface_fuel_type', pd.Series('', index=df.index))
    shrub_rows = df.loc[surface_type.eq('shrubs')]
    if shrub_rows.empty:
        return
    load_columns = ['herbaceous_fuel_load', 'shrub_fuel_load']
    missing = shrub_rows[load_columns].isna()
    affected = shrub_rows.loc[missing.any(axis=1)]
    for plot_id in affected[plot_id_col].drop_duplicates():
        plot_rows = affected[plot_id_col].eq(plot_id)
        fields = [column for column in load_columns if affected.loc[plot_rows, column].isna().any()]
        logger.warning(
            f'Shrub-proxy consumption is unknown for scenarios with missing {", ".join(fields)}. '
            'The combined herbaceous and shrub load remains missing; no zero is substituted. '
            'Check the source fuel loads and regenerate the ConPyro/weather inputs.',
            extra={'unique_id': plot_id, 'issue_code': 'conpyro_missing_shrub_proxy_load'},
        )


def _log_skipped_empty_stand_plots(
        skipped_df: pd.DataFrame,
        empty_cols: list,
        plot_id_col: str = 'unique_id',
) -> None:
    """
    Log a warning for each plot that run_conpyro() leaves out because a required stand column is empty.

    Explain the distinct canopy-cover and live-species inputs used for the two
    stand fields. Exported cover can already be zero-filled, so the skip stage
    must not infer the original missing-data cause from that value. A plot with
    several rows (one per weather date) is logged once.

    :param skipped_df: Rows removed from the ConPyro input, with the plot ID column and the empty columns.
    :param empty_cols: Names of the required columns that were checked for empty values.
    :param plot_id_col: Name of the plot ID column (conpyro_params['plot_id_col_name']); the warnings are tagged with
        its values as the plot unique ID.
    :return: None. Logs warnings through error_handling.
    """
    if skipped_df.empty:
        return
    ids = skipped_df[plot_id_col] if plot_id_col in skipped_df.columns else pd.Series(pd.NA, index=skipped_df.index)
    for unique_id in dict.fromkeys(ids):
        rows = skipped_df[ids.eq(unique_id)] if pd.notna(unique_id) else skipped_df[ids.isna()]
        names = [col for col in empty_cols if rows[col].isna().any()]
        details = []
        if 'stand_density' in names:
            details.append(
                'stand_density is the L/M/H canopy-cover class, not trees per hectare. '
                'Missing or out-of-range source canopy cover can leave it empty even with live trees. '
                'Check the configured cover field (default cc, valid range 0-100%) in master_fuel_df.csv; '
                'exported canopy_cover may have been filled with zero.'
            )
        if 'stand_type' in names:
            details.append(
                'stand_type is derived from live species composition; no usable live species '
                'composition can leave it empty.'
            )
        details.append(
            'Tree exclusions can also clear these fields. Check the Trees and ConPyro Attributes '
            'columns of fuelanalyst_errors.csv, correct the source inputs, and regenerate the '
            'ConPyro input CSV and weather merge.'
        )
        logger.warning(
            f'This plot was skipped and is not in the results, because {" and ".join(names)} '
            f'{"is" if len(names) == 1 else "are"} empty. ' + ' '.join(details),
            extra={'unique_id': unique_id, 'issue_code': 'conpyro_plot_skipped_empty_stand'},
        )


def _log_unknown_ladder_inputs(df: pd.DataFrame, input_params: dict, plot_id_col: str = 'unique_id') -> None:
    """
    Log a warning for each plot whose ladder fuel cohorts are unknown when ladder processing is on.

    A known zero load marks an absent cohort, even when its geometry is blank. A blank load, or a positive load
    with blank geometry, leaves the cohort unknown, so ConPyro cannot calculate the ladder-conditional crowning
    inputs of those scenarios. The inputs are passed to ConPyro unchanged; nothing is filled in.

    :param df: ConPyro input DataFrame after stand and surface-model filtering.
    :param input_params: ConPyro input parameter dictionary (process_ladder).
    :param plot_id_col: Name of the plot ID column (conpyro_params['plot_id_col_name']); the warnings are tagged
        with its values as the plot unique ID.
    :return: None. Logs one warning per plot and cohort through error_handling.
    """
    if not input_params.get('process_ladder') or df.empty:
        return
    # Ladder fuels apply to the burning forest domain only
    surface_type = df.get('surface_fuel_type', pd.Series('forest', index=df.index)).fillna('forest')
    nonfuel = pd.to_numeric(df.get('stand_type', pd.Series(nan, index=df.index)), errors='coerce').eq(0)
    forest = surface_type.eq('forest') & ~nonfuel
    cohorts = {
        'live sapling': ('cfl_midstry', ['ht_midstry_live', 'cbh_midstry', 'cbh_ovrstry']),
        'small snag': ('dead_branch_fl_midstry', ['ht_midstry_dead']),
    }
    ids = df[plot_id_col] if plot_id_col in df.columns else pd.Series(pd.NA, index=df.index)
    for cohort, (load_column, geometry) in cohorts.items():
        if load_column not in df or any(column not in df for column in geometry):
            continue
        load = pd.to_numeric(df[load_column], errors='coerce')
        blank_geometry = df[geometry].apply(pd.to_numeric, errors='coerce').isna().any(axis=1)
        unknown = forest & (load.isna() | (load.gt(0) & blank_geometry))
        for unique_id, rows in df.loc[unknown].groupby(ids[unknown], dropna=False):
            logger.warning(
                f'The {cohort} ladder cohort is unknown for {len(rows)} scenario(s): {load_column} is blank, or '
                f'positive with blank {", ".join(geometry)}. ConPyro cannot calculate the ladder-conditional crown '
                f'fire occurrence of these scenarios. A zero load marks an absent cohort; regenerate the ConPyro '
                f'input from the observations to resolve unknown loads.',
                extra={'unique_id': unique_id, 'issue_code': 'conpyro_ladder_inputs_unknown'},
            )


def _merge_fofem_scenarios(df: pd.DataFrame, effects: pd.DataFrame) -> pd.DataFrame:
    """
    Attach fire-effects results to the scenario that produced them.

    :param df: Fire results with a unique FOFEM scenario identifier per row.
    :param effects: Mortality or emissions results for the scenarios modelled.
    :return: Fire results with the newly calculated effects columns.
    """
    scenario_column = fofem_units.FOFEM_SCENARIO_ID
    if scenario_column not in effects:
        raise ValueError('FOFEM results are missing their scenario identifiers.')
    scenario_ids = fofem_units.validate_fofem_scenario_ids(effects[scenario_column])
    result_columns = [column for column in effects if column not in df]
    results = effects[result_columns].assign(**{scenario_column: scenario_ids})
    return df.merge(results, on=scenario_column, how='left', validate='one_to_one')


def _numeric_column(subset_df: pd.DataFrame, column: str):
    """
    Return one ConPyro input column as a float array, row by row.

    :param subset_df: ConPyro input rows of the run, in the order passed to ConPyro.
    :param column: Column to convert.
    :return: Float array aligned with subset_df; blank and nonnumeric cells are NaN (unknown), never zero.
    """
    return pd.to_numeric(subset_df[column], errors='coerce').to_numpy(dtype=float)


def _single_run_fire_behavior(args, use_fuel_type: Optional[bool] = None):
    """
    Run one ConPyro fire-behavior calculation for a weather date and time.

    :param args: Weather date, time, input subset, model parameters, and requested outputs.
    :param use_fuel_type: Original batch's all-or-none FBP availability when partitioning
        surface domains; None determines availability from the supplied batch.
    :return: ConPyro results for the supplied date and time, preserving input row order.
    """
    wx_date, time, subset_df, input_params, conpyro_out_list = args
    # Index labels are not scenario identifiers; use unique row positions internally.
    subset_df = subset_df.reset_index(drop=True)
    if use_fuel_type is None:
        use_fuel_type = bool(subset_df['fbp_fuel_type'].notna().all())
    by_surface = subset_df.get('surface_fuel_type', pd.Series('', index=subset_df.index)).eq('forest_floor')
    if by_surface.any() and not by_surface.all():
        # Explicit SFC applies only to BY rows; other domains keep ConPyro's normal SFC path.
        parts = []
        for selected in (by_surface, ~by_surface):
            part = _single_run_fire_behavior(
                (wx_date, time, subset_df.loc[selected], input_params, conpyro_out_list),
                use_fuel_type=use_fuel_type)
            part.index = subset_df.index[selected]
            parts.append(part)
        return pd.concat(parts).reindex(subset_df.index).reset_index(drop=True)
    supplied_sfc = _calc_by_surface_consumption(subset_df) if by_surface.any() else None
    floor_loads = subset_df[['duff_fuel_load', 'litter_fuel_load']]
    if by_surface.any():
        floor_loads = floor_loads.apply(pd.to_numeric, errors='coerce')
    if input_params['sros_model'] != 'use_csv':
        subset_df = subset_df.copy()
        subset_df['sros_model'] = input_params['sros_model']
    if wx_date is not None and input_params['wx_date'] != 'use_csv':
        subset_df['wx_date'] = wx_date
    if time is not None and input_params['time'] != 'use_csv':
        subset_df['time'] = time
    cp = conpyro.ConPyro()
    season = input_params['season']
    if season == 'use_csv':
        # Prefer the dedicated conpyro_season column; an older merged CSV carries only the three-season FBP label in
        # season, so those rows take the ConPyro season of their weather date. A row with no usable season (logged by
        # _log_csv_season_issues() before the run) gets a missing season, which ConPyro handles with its FFMC fallback.
        csv_seasons, _ = season_calendar.resolve_csv_seasons(subset_df)
        season = csv_seasons.map(season_calendar.CONPYRO_SEASON_CODES).to_numpy(dtype=float)
    elif season is None and wx_date is not None:
        # ConPyro 0.3 uses FFMC-only moisture when season is absent.
        # Preserve FuelAnalyst's date-based default for a supplied weather date.
        try:
            wx_day = date.fromisoformat(str(wx_date))
        except ValueError as error:
            raise ValueError('wx_date must be formatted as: YYYYMMDD') from error
        season = season_calendar.calc_conpyro_season(wx_day.month * 100 + wx_day.day)
    grass_load = subset_df['herbaceous_fuel_load'].copy()
    surface_type = subset_df.get('surface_fuel_type', pd.Series('', index=subset_df.index))
    shrub_proxy = surface_type.eq('shrubs')
    grass_load.loc[shrub_proxy] += subset_df.loc[shrub_proxy, 'shrub_fuel_load']
    # The bundled ConPyro may predate cf_thresh; it then keeps its fixed 0.5 threshold (other values are rejected
    # before the run by _validate_cf_thresh()).
    threshold_kwargs = (
        {'cf_thresh': _get_cf_thresh(subset_df, input_params)} if _conpyro_supports('cf_thresh') else {}
    )
    cp.initialize(
        cfo_model=(input_params['cfo_model'] if input_params['cfo_model'] != 'use_csv' else subset_df['cfo_model'].values.astype(int)),
        sros_model=(input_params['sros_model'] if input_params['sros_model'] != 'use_csv' else subset_df['sros_model'].to_numpy()),
        cros_model=(input_params['cros_model'] if input_params['cros_model'] != 'use_csv' else subset_df['cros_model'].values.astype(int)),
        smooth_ros=bool(input_params['smooth_ros']),
        model_terrain_effects_on_wind=bool(input_params['model_terrain_effects_on_wind']),
        model_terrain_effects_on_ffmc=bool(input_params['model_terrain_effects_on_ffmc']),
        process_ladder=input_params['process_ladder'],
        season=season,
        density=subset_df['stand_density'].to_numpy(dtype=str),
        stand_type=_get_stand_codes(subset_df['stand_type']),
        cbd=subset_df['cbd_ovrstry'].values,
        cfl_ovrstry=subset_df['cfl_ovrstry'].values,
        fsg=subset_df['fsg'].values,
        ffl=floor_loads.sum(axis=1, min_count=2 if by_surface.any() else 0).values,
        wfl=subset_df['woody_fuel_load'].values,
        gfl=grass_load.to_numpy(),
        gcf=input_params.get('grass_curing', 60),
        ws=subset_df['ws'].values,
        wd=subset_df['wd'].values,
        slope=subset_df['slope'].values,
        aspect=subset_df['aspect'].values,
        wx_date=wx_date,
        ffmc=subset_df['ffmc'].values,
        dmc=subset_df['dmc'].values,
        bui=subset_df['bui'].values,
        fuel_type=(subset_df['fbp_fuel_type'].to_numpy(dtype=str) if use_fuel_type else None),
        pct_cnfr=subset_df['pct_cnfr'].values,
        # Ladder inputs keep blank cells as NaN, row by row: ConPyro reads a zero load as an absent cohort and a
        # blank load, or a positive load with blank geometry, as an unknown cohort.
        ht_midstry_live=_numeric_column(subset_df, 'ht_midstry_live'),
        ht_midstry_dead=_numeric_column(subset_df, 'ht_midstry_dead'),
        cbh_ovrstry=_numeric_column(subset_df, 'cbh_ovrstry'),
        cbh_midstry=_numeric_column(subset_df, 'cbh_midstry'),
        cfl_midstry=_numeric_column(subset_df, 'cfl_midstry'),
        dead_branch_fl=_numeric_column(subset_df, 'dead_branch_fl_midstry'),
        fmc=(input_params['fmc'] if input_params['fmc'] != 'use_csv' else subset_df['fmc'].values.astype(float)),
        time=time,
        # temp, rh, and elevation are cast to float64 explicitly: an all-whole-number column
        # reads as int64 from CSV, and ConPyro's own validate_numeric() preserves that dtype
        # when wrapping it in a numpy.ma.MaskedArray. CFIS's Rothermel-MC helpers - only
        # reachable via cfo_model=10, never exercised by the default cfo_model - then call
        # .filled(np.nan) on it (get_temp_index()/get_rh_index() for temp/rh,
        # get_elevation_class() for site_elev/stn_elev), which numpy refuses for an int64
        # array regardless of whether any value is actually masked, raising 'TypeError:
        # Cannot convert fill_value nan to dtype int64'. aspect/slope/canopy_cover use the
        # same masked-array pattern but fill with 0 (valid for any numeric dtype), so they
        # don't need this cast; every other ConPyro input is never passed to .filled() at all
        # in the vendored package (confirmed by inspection), so isn't at risk either.
        temp=subset_df['temp'].to_numpy(dtype=float),
        rh=subset_df['rh'].to_numpy(dtype=float),
        cc=subset_df['canopy_cover'].values,
        site_elev=subset_df['elevation'].to_numpy(dtype=float),
        stn_elev=subset_df['elevation'].to_numpy(dtype=float),
        elevation=subset_df['elevation'].to_numpy(dtype=float),
        lat=subset_df['lat'].values,
        long=subset_df['long'].values,
        d0=None,
        dj=None,
        sfc=supplied_sfc,
        suppress_messages=input_params['suppress_messages'],
        **threshold_kwargs,
    )
    cp.run_conpyro()
    temp_df = _stack_conpyro_outputs(
        cp.return_params(out_request=conpyro_out_list), conpyro_out_list, len(subset_df),
    )
    subset_df = subset_df.drop(columns=[col for col in subset_df.columns if col in temp_df.columns], errors='ignore')
    subset_df = subset_df.reset_index(drop=True)
    subset_df = pd.concat([subset_df, temp_df], axis=1)
    subset_df = fofem_moisture.derive_grass_duff_moisture(subset_df)
    del cp, temp_df
    return subset_df


def _stack_conpyro_outputs(values: list, columns: list, n_rows: int) -> pd.DataFrame:
    """
    Arrange ConPyro outputs as one column per requested name.

    ConPyro returns a scalar missing value for a name it does not hold, for example a crowning diagnostic
    (crowning_fsg, crowning_sfc_raw, crowning_sfc) requested from a release without it. Such a value is repeated
    for every row, so the requested column is still written.

    :param values: Outputs of ConPyro.return_params(), one per requested name.
    :param columns: Requested output names, in the order of values.
    :param n_rows: Number of scenarios in the run.
    :return: DataFrame of object columns with n_rows rows, one column per requested name.
    """
    stacked = [full(n_rows, asarray(value).item(), dtype=object) if asarray(value).ndim == 0 else value
               for value in values]
    return pd.DataFrame(column_stack(array(stacked, dtype=object)), columns=columns)


def _model_fire_behavior(
        df: pd.DataFrame,
        input_params: dict,
        conpyro_out_list: list,
        conpyro_params: dict,
        num_workers: int = 1
) -> pd.DataFrame:
    """
    Run ConPyro for each weather date and time combination and return the resulting DataFrame.

    :param df: Input DataFrame with required columns.
    :param input_params: Dictionary of input parameters for ConPyro.
    :param conpyro_out_list: List of output parameters to request from ConPyro.
    :param conpyro_params: Dictionary of ConPyro model parameters.
    :param num_workers: Number of parallel workers to use (default 1 = no multiprocessing).
    :return: DataFrame with ConPyro results.
    """
    if df.empty:
        scenario_columns = [column for column in ('sros_model', 'wx_date', 'time') if input_params[column] is not None]
        input_columns = dict.fromkeys([*df.columns, *scenario_columns])
        columns = [column for column in input_columns if column not in conpyro_out_list] + conpyro_out_list
        return df.reindex(columns=columns)

    # Prepare all combinations
    wx_dates = (
        input_params['wx_date'] if isinstance(input_params['wx_date'], list)
        else [input_params['wx_date']] if isinstance(input_params['wx_date'], (int, type(None)))
        else list(set(df['wx_date'].astype(int)))
    )
    times = (
        input_params['time'] if isinstance(input_params['time'], list)
        else [input_params['time']] if isinstance(input_params['time'], (int, type(None)))
        else list(set(df['time'].astype(int)))
    )
    tasks = []
    for wx_date in wx_dates:
        for time in times:
            subset_df = (df[(df['wx_date'] == wx_date)] if input_params['wx_date'] == 'use_csv' else df)
            subset_df = (subset_df[(subset_df['time'] == time)] if input_params['time'] == 'use_csv' else subset_df)
            tasks.append((wx_date, time, subset_df.copy(), input_params, conpyro_out_list))

    if num_workers > 1:
        if _TQDM_PROCESS_MAP_AVAILABLE:
            results = process_map(_single_run_fire_behavior, tasks, max_workers=num_workers, desc='ConPyro', chunksize=1)
        else:
            with concurrent.futures.ProcessPoolExecutor(max_workers=num_workers) as executor:
                results = list(tqdm.tqdm(executor.map(_single_run_fire_behavior, tasks), total=len(tasks), desc='ConPyro'))
    else:
        results = [
            _single_run_fire_behavior(task) for task in tqdm.tqdm(tasks, desc='ConPyro')
        ]
    df = pd.concat(results, ignore_index=True)
    for col in df.select_dtypes(include=['object']).columns:
        try:
            df[col] = pd.to_numeric(df[col])
        except ValueError:
            pass
    df = df.sort_values(by=[conpyro_params['plot_id_col_name'], 'wx_date']).reset_index(drop=True)

    return df


def _model_flame_components(
        df: pd.DataFrame,
        force_flame_res_time_limits: bool = True,
) -> pd.DataFrame:
    """
    Model flame components using ConPyro output fire behavior parameters.

    :param df: DataFrame with ConPyro output parameters.
    :param force_flame_res_time_limits: Passed through to :func:`_calc_flame_res_time`.
    :return: DataFrame with additional flame component columns. Non-burning rows
        retain their ConPyro metrics and have missing, inapplicable flame quantities.
    """
    if df.empty:
        columns = list(dict.fromkeys([*df.columns, *FLAME_COMPONENT_COLUMNS]))
        return df.reindex(columns=columns)

    # FLAME models accept burning types 1-3, not ConPyro's non-burning type 0.
    # Temporarily mask the consumed fire metrics, then restore the engine outputs.
    nonburning = df['fire_type'].eq(0)
    original_fire = None
    if nonburning.any():
        fire_columns = ['fire_type', 'hfi', 'hros', 'tfc']
        original_fire = df[fire_columns].copy()
        df = df.copy()
        for column in fire_columns:
            df[column] = df[column].where(~nonburning)

    # Calculate in-stand wind speed (km/h)
    print('\tCalculating in-stand wind speed...')
    df = _calc_instand_ws(df)

    # Calculate flame length (m)
    print('\tCalculating flame length...')
    df = _calc_flame_length_m(df)

    # Calculate flame height (m)
    print('\tCalculating flame height...')
    df = _calc_flame_height(df)

    # Calculate flame tilt (degrees)
    print('\tCalculating flame tilt...')
    df = _calc_flame_tilt(df)

    # Recalculate crown fire flame ht using tilt values
    print('\tRecalculating flame height for crown fires using new tilt values...')
    df = _calc_flame_height(df, recalc_crown_fire=True)

    # Calculate flame residence time
    print('\tCalculating flame residence time...')
    df = _calc_flame_res_time(df, force_flame_res_time_limits=force_flame_res_time_limits)

    # Calculate flame depth
    print('\tCalculating flame depth...')
    df = _calc_flame_depth(df)
    fofem_units.add_burnup_ignition_intensity(df)

    if original_fire is not None:
        df[original_fire.columns] = original_fire
    return df


def _model_fofem_emissions(
        df: pd.DataFrame,
        fire_csv_path: str,
        fofem_emissions_params: dict,
        in_fofem_consume_csv_path: str,
        out_dir: str,
        conpyro_params: dict,
        num_workers: int = 1,
) -> pd.DataFrame:
    """
    Run FOFEM emissions modelling and merge results with the input DataFrame.

    :param df: DataFrame with plot-level fire behavior results from ConPyro.
    :param fire_csv_path: Path to the CSV file with fire behavior results.
    :param fofem_emissions_params: Dictionary of FOFEM emissions model parameters, including
        'emissions_units' ('SI' or 'Imperial'; defaults to 'SI'). Validated against
        in_fofem_consume_csv_path's unit-bearing filename before either backend runs.
    :param in_fofem_consume_csv_path: Path to the input CSV file containing FOFEM fuel
        consumption data for emissions modelling. Its filename must be one of the canonical,
        unit-bearing names from fofem_units.consume_filename() and must match emissions_units.
    :param out_dir: Directory to save FOFEM emissions output files.
    :param conpyro_params: Dictionary of ConPyro model parameters.
    :param num_workers: Number of parallel workers to use (default 1 = no multiprocessing).
    :return: DataFrame with FOFEM emissions results merged.
    """
    # Create FOFEM emissions output directory and remove any existing files if it already exists
    emissions_dir = os.path.join(out_dir, 'fofem_emissions')
    os.makedirs(emissions_dir, exist_ok=True)
    helper.delete_files(emissions_dir)

    # Validate the configured units and the input file's unit-bearing filename before importing
    # or running either backend, so a mismatched/renamed file fails clearly upfront rather than
    # being silently misinterpreted (or surfacing as a per-row error deep inside a worker).
    emissions_units = fofem_units.validate_fofem_units(
        fofem_emissions_params.get('emissions_units', 'SI')
    )
    fofem_units.validate_consume_units(in_fofem_consume_csv_path, emissions_units)

    model_select = str(fofem_emissions_params.get('model_select', 'pyfofem')).strip().lower()
    if model_select not in ('pyfofem', 'fof_gui'):
        raise ValueError(
            f'Invalid fofem_emissions model_select "{fofem_emissions_params.get("model_select")}". '
            f'Valid options are: ["pyfofem", "fof_gui"]'
        )
    fire_csv_path = _get_fofem_fire_csv(
        fire_csv_path, emissions_dir, conpyro_params['plot_id_col_name']
    )
    if fire_csv_path is None:
        return df

    if model_select == 'pyfofem':
        from .components import fofem_emissions as fe

        process_emissions_kwargs = {
            'plot_wx_fire_csv_path': fire_csv_path,
            'plot_id_col_name': fofem_emissions_params['plot_id_col_name'],
            'fofem_consume_csv_path': in_fofem_consume_csv_path,
            'out_dir': emissions_dir,
            'emissions_mode': fofem_emissions_params.get('emissions_mode', 'legacy'),
            'model_soil_heating': fofem_emissions_params.get('model_soil_heating', False),
            'emissions_units': emissions_units,
            'num_workers': num_workers,
            'return_df': True,
        }
    elif model_select == 'fof_gui':
        from .components import fofem_gui_emissions as fe

        process_emissions_kwargs = {
            'plot_wx_fire_csv_path': fire_csv_path,
            'plot_id_col_name': fofem_emissions_params['plot_id_col_name'],
            'fofem_consume_csv_path': in_fofem_consume_csv_path,
            'out_dir': emissions_dir,
            'model_soil_heating': fofem_emissions_params.get('model_soil_heating', False),
            'emissions_units': emissions_units,
            'num_workers': num_workers,
            'return_df': True,
        }

    # Run FOFEM emissions modelling with the plot-level fire behavior results from ConPyro
    emiss_df = fe.process_emissions(**process_emissions_kwargs)

    return _merge_fofem_scenarios(df, emiss_df.drop(columns='#PlotId', errors='ignore'))


def _model_fofem_mortality(
        df: pd.DataFrame,
        fire_csv_path: str,
        in_tree_csv_path: str,
        out_dir: str,
        fofem_mortality_params: dict,
        conpyro_params: dict,
) -> pd.DataFrame:
    """
    Run FOFEM mortality modelling and merge results with the input DataFrame.

    :param df: DataFrame with plot-level fire behavior results from ConPyro.
    :param fire_csv_path: Path to the CSV file with fire behavior results.
    :param in_tree_csv_path: Path to the input CSV file containing tree data for FOFEM mortality modelling.
    :param out_dir: Directory to save FOFEM mortality output files.
    :param fofem_mortality_params: Dictionary of FOFEM mortality model parameters.
    :param conpyro_params: Dictionary of ConPyro model parameters.
    :return: DataFrame with FOFEM mortality results merged.
    """
    # Create FOFEM mortality output directory and remove any existing files if it already exists
    mortality_dir = os.path.join(out_dir, 'fofem_mortality')
    os.makedirs(mortality_dir, exist_ok=True)
    helper.delete_files(mortality_dir)

    fire_csv_path = _get_fofem_fire_csv(
        fire_csv_path, mortality_dir, conpyro_params['plot_id_col_name']
    )
    if fire_csv_path is None:
        return df

    from .components import fofem_mortality as fm

    # Run FOFEM mortality modelling with the plot-level fire behavior results from ConPyro
    tree_mort_df, severity_df = fm.process_mortality(
        plot_wx_fire_csv_path=fire_csv_path,
        fofem_tree_csv_path=in_tree_csv_path,
        out_dir=mortality_dir,
        plot_id_col_name=fofem_mortality_params['plot_id_col_name'],
        fofem_tree_id_col_name=fofem_mortality_params['fofem_tree_id_col_name'],
        return_dfs=True
    )
    del tree_mort_df

    return _merge_fofem_scenarios(df, severity_df)


def _validate_cf_thresh(df: pd.DataFrame, input_params: dict, plot_id_col: str = 'unique_id') -> None:
    """
    Check the crown fire occurrence probability threshold before any ConPyro run.

    The setting is a finite number from 0 to 1, or "use_csv" to read a numeric cf_thresh column of the input. A
    missing setting (dictionaries written before it existed) or None means 0.5. A blank cell in the column keeps
    ConPyro's missing-value rule (0.5 for that scenario) and is reported; other rows keep their own values.

    :param df: ConPyro input DataFrame after stand and surface-model filtering.
    :param input_params: ConPyro input parameter dictionary (cf_thresh).
    :param plot_id_col: Name of the plot ID column (conpyro_params['plot_id_col_name']); the warnings are tagged
        with its values as the plot unique ID.
    :return: None. Raises ValueError for an invalid setting or column value, or for a threshold other than 0.5
        when the bundled ConPyro does not accept cf_thresh; logs one warning per plot with blank cells.
    """
    threshold = input_params.get('cf_thresh', 0.5)
    if threshold is None:
        threshold = 0.5
    use_csv = isinstance(threshold, str) and threshold == 'use_csv'
    if not use_csv and (isinstance(threshold, bool) or not isinstance(threshold, numbers.Real)
                        or not math.isfinite(threshold) or not 0 <= threshold <= 1):
        raise ValueError('cf_thresh must be a finite number from 0 to 1, or "use_csv" to read a cf_thresh column.')
    if not _conpyro_supports('cf_thresh') and (use_csv or float(threshold) != 0.5):
        raise ValueError(
            'cf_thresh other than 0.5 needs a ConPyro release that accepts it; the bundled ConPyro uses a fixed '
            'crown fire occurrence threshold of 0.5. Set cf_thresh to 0.5.'
        )
    if not use_csv or df.empty:
        return

    values = df['cf_thresh']
    text = values.astype('string').str.strip()
    blank = (values.isna() | text.eq('').fillna(False)).astype(bool)
    numeric = pd.to_numeric(values.where(~blank), errors='coerce')
    # True/False would otherwise read as 1 and 0
    flags = values.map(lambda value: isinstance(value, (bool, bool_))).astype(bool)
    invalid = ~blank & (numeric.isna() | ~numeric.between(0, 1) | flags)
    ids = df[plot_id_col] if plot_id_col in df.columns else pd.Series(pd.NA, index=df.index)
    if invalid.any():
        raise ValueError(
            'The cf_thresh column must hold numbers from 0 to 1, or blank cells (0.5). Invalid values for plots: '
            f'{list(dict.fromkeys(ids[invalid]))}.'
        )
    for unique_id, rows in df.loc[blank].groupby(ids[blank], dropna=False):
        logger.warning(
            f'cf_thresh is blank for {len(rows)} scenario(s); ConPyro uses its default crown fire occurrence '
            f'threshold of 0.5 for them.',
            extra={'unique_id': unique_id, 'issue_code': 'conpyro_cf_thresh_missing'},
        )


@error_handling.run_guard
def run_conpyro(
        out_dir: str,
        in_conpyro_csv_path: str,
        in_tree_csv_path: Optional[str] = None,
        in_fofem_consume_csv_path: Optional[str] = None,
        fire_modelling_params: Optional[dict] = None
) -> None:
    """
    Run configured ConPyro, FOFEM mortality, and FOFEM emissions workflows.

    :param out_dir: Directory to save output CSV files.
    :param in_conpyro_csv_path: Path to the input CSV file containing required columns for ConPyro.
        If only running FOFEM mortality or emissions modelling, this should be the path to a CSV file with
        ConPyro results.
    :param in_tree_csv_path: Optional path to the input CSV file containing tree data for
        FOFEM mortality modelling.
    :param in_fofem_consume_csv_path: Optional path to the input CSV file containing
        FOFEM fuel consumption data for emissions modelling.
    :param fire_modelling_params: Optional dictionary containing fire modelling parameters for ConPyro,
        FOFEM mortality, and FOFEM emissions modelling.
    :return: None. Writes selected model outputs and run_conpyro_errors.csv.
    """
    # Ensure the output directory exists
    os.makedirs(out_dir, exist_ok=True)
    # Set default fire modelling parameters if not provided
    if fire_modelling_params is None:
        fire_modelling_params = default_fire_modelling_dict

    # Get ConPyro, FOFEM mortality, and FOFEM emissions parameters from fire_modelling_params
    num_workers = fire_modelling_params['num_workers']
    conpyro_params = fire_modelling_params['conpyro']
    fofem_mortality_params = fire_modelling_params['fofem_mortality']
    fofem_emissions_params = fire_modelling_params['fofem_emissions']

    # Get modelling parameters
    input_params = conpyro_params['input_params']
    conpyro_out_list = conpyro_params['output_params']['out_request']

    skipped_df = pd.DataFrame()  # plots left out of the ConPyro input because of empty stand columns
    if conpyro_params['run_model']:
        curing = input_params.get('grass_curing', 60)
        if isinstance(curing, bool) or not isinstance(curing, numbers.Real) or not math.isfinite(curing) or not 0 <= curing <= 100:
            raise ValueError('grass_curing must be a finite percentage between 0 and 100.')
        # Create fire behavior output directory and remove any existing files if it already exists
        fire_dir = os.path.join(out_dir, 'fire_behavior')
        os.makedirs(fire_dir, exist_ok=True)
        helper.delete_files(fire_dir)

        # Get dataframe of plot data for ConPyro modelling
        df = pd.read_csv(in_conpyro_csv_path, low_memory=False)

        # Drop rows with empty values in required columns, and report each skipped plot
        drop_empty_rows_in_cols = ['stand_density', 'stand_type']
        nonfuel = pd.to_numeric(df['stand_type'], errors='coerce').eq(0)
        df['stand_density'] = df['stand_density'].astype(object)
        df.loc[nonfuel & df['stand_density'].isna(), 'stand_density'] = 'L'
        skipped_df = df[df[drop_empty_rows_in_cols].isna().any(axis=1)]
        df = df.drop(index=skipped_df.index)
        _log_skipped_empty_stand_plots(skipped_df, drop_empty_rows_in_cols, conpyro_params['plot_id_col_name'])

        # Validate that required columns are present before running ConPyro.
        # Core weather columns must be merged in advance via extract_nrcan_wx -> merge_wx_data.
        # The wrapper forwards temp and rh for each run. CFIS and Cheney use their values.
        # Additional columns are required for any input_params value set to 'use_csv'.
        required_cols = ['ws', 'wd', 'ffmc', 'dmc', 'bui']
        use_csv_params = ['wx_date', 'time', 'fmc', 'cfo_model', 'sros_model', 'cros_model', 'cf_thresh']
        for param in use_csv_params:
            if input_params.get(param) == 'use_csv':
                required_cols.append(param)
        # A "use_csv" season reads conpyro_season, or the older season column when conpyro_season is absent
        if input_params.get('season') == 'use_csv' and 'conpyro_season' not in df.columns:
            required_cols.append('season')
        if not df.empty or input_params.get('cfo_model') == 10:
            required_cols.extend(['temp', 'rh'])
        missing_cols = helper.get_missing_df_columns(df, required_cols)
        if missing_cols:
            raise ValueError(
                f'Columns required by ConPyro are missing from the input CSV: {missing_cols}. '
                f'Weather columns (ws, wd, ffmc, dmc, bui, temp, rh) require running '
                f'extract_nrcan_wx -> merge_wx_data first. '
                f'Columns corresponding to input_params set to "use_csv" must also be present. '
                f'For sros_model, regenerate the ConPyro input and weather merge, or select an explicit scalar model.'
            )

        if input_params.get('sros_model') == 'use_csv':
            nonfuel = pd.to_numeric(df['stand_type'], errors='coerce').eq(0)
            missing_model = df['sros_model'].isna() & ~nonfuel
            for plot_id in df.loc[missing_model, conpyro_params['plot_id_col_name']].drop_duplicates():
                logger.warning(
                    'ConPyro scenario skipped: sros_model is unassigned. Check live-tree observations '
                    'and dominant substrate, then regenerate the ConPyro/weather inputs.',
                    extra={'unique_id': plot_id, 'issue_code': 'conpyro_missing_surface_model'},
                )
            skipped_df = pd.concat([skipped_df, df.loc[missing_model]])
            df = df.loc[~missing_model]

        _log_cfis_fuel_type_issues(df, input_params, conpyro_params['plot_id_col_name'])
        _log_csv_season_issues(df, input_params, conpyro_params['plot_id_col_name'])
        _log_missing_by_surface_inputs(df, conpyro_params['plot_id_col_name'])
        _log_missing_shrub_proxy_loads(df, conpyro_params['plot_id_col_name'])
        _validate_cf_thresh(df, input_params, conpyro_params['plot_id_col_name'])
        _log_unknown_ladder_inputs(df, input_params, conpyro_params['plot_id_col_name'])

        # ### MODEL FIRE BEHAVIOR WITH CONPYRO ###
        print('\n>>>> Running ConPyro...')
        df = _model_fire_behavior(
            df=df,
            input_params=input_params,
            conpyro_out_list=conpyro_out_list,
            conpyro_params=conpyro_params,
            num_workers=num_workers,
        )

        # ### MODEL FLAME COMPONENTS ###
        print('\n>>>> Modelling flame components with ConPyro output...')
        df = _model_flame_components(
            df,
            force_flame_res_time_limits=fofem_emissions_params.get('force_flame_res_time_limits', True),
        )

        # Save ConPyro results to CSV
        fire_csv_path = os.path.join(fire_dir, 'conpyro_results.csv')
        print(f'\tSaving results to {fire_csv_path}...')
        helper.export_csv(df, fire_csv_path)
    else:
        if os.path.exists(in_conpyro_csv_path):
            print(f'\nLoading existing ConPyro results from {in_conpyro_csv_path}...')
            df = pd.read_csv(in_conpyro_csv_path, low_memory=False)
            fire_csv_path = in_conpyro_csv_path
            missing_ignition = helper.get_missing_df_columns(df, ['hfi', 'flame_depth_m'])
            if missing_ignition and fofem_emissions_params['run_model'] and _has_burning_scenarios(df):
                raise ValueError(
                    f'Existing ConPyro results are missing Burnup columns: {missing_ignition}. '
                    'Regenerate fire behaviour results before running FOFEM emissions.'
                )
            df = fofem_moisture.derive_grass_duff_moisture(df)
            if not missing_ignition:
                fofem_units.add_burnup_ignition_intensity(df)
        else:
            raise FileNotFoundError(f'ConPyro results CSV not found at {in_conpyro_csv_path}.'
                                    f'Please run ConPyro model first or provide existing results CSV.')

    run_mortality = fofem_mortality_params['run_model']
    run_emissions = fofem_emissions_params['run_model']
    if run_mortality or run_emissions:
        if run_mortality and in_tree_csv_path is None:
            raise ValueError('The in_tree_csv_path parameter was not provided. '
                             'Unable to run FOFEM mortality modelling')
        if run_emissions and in_fofem_consume_csv_path is None:
            raise ValueError('The in_fofem_consume_csv_path parameter was not provided. '
                             'Unable to run FOFEM emissions modelling')

        fofem_ext = ''
        scenario_column = fofem_units.FOFEM_SCENARIO_ID
        df[scenario_column] = range(len(df))
        os.makedirs(out_dir, exist_ok=True)
        temporary_input = (
            TemporaryDirectory(prefix='fofem-input-', dir=out_dir, ignore_cleanup_errors=True)
            if _has_burning_scenarios(df) else nullcontext()
        )
        with temporary_input as input_dir:
            stage_input = fire_csv_path
            if input_dir is not None:
                stage_input = os.path.join(input_dir, 'fire_scenarios.csv')
                helper.export_csv(df, stage_input)
            if run_mortality:
                print('\n>>>> Running FOFEM mortality modelling...')
                df = _model_fofem_mortality(
                    df=df,
                    fire_csv_path=stage_input,
                    in_tree_csv_path=in_tree_csv_path,
                    out_dir=out_dir,
                    fofem_mortality_params=fofem_mortality_params,
                    conpyro_params=conpyro_params,
                )
                fofem_ext += '_mortality'
            if run_emissions:
                print('\n>>>> Running FOFEM emissions modelling...')
                df = _model_fofem_emissions(
                    df=df,
                    fire_csv_path=stage_input,
                    fofem_emissions_params=fofem_emissions_params,
                    in_fofem_consume_csv_path=in_fofem_consume_csv_path,
                    out_dir=out_dir,
                    conpyro_params=conpyro_params,
                    num_workers=num_workers,
                )
                fofem_ext += '_emissions'

        out_csv_path = os.path.join(out_dir, f'conpyro{fofem_ext}_results.csv')
        print(f'\nSaving final modelling results to {out_csv_path}...')
        df = df.sort_values(by=[conpyro_params['plot_id_col_name'], 'wx_date', scenario_column])
        df = df.drop(columns=scenario_column).reset_index(drop=True)
        helper.export_csv(df, out_csv_path)

    error_report_path = os.path.join(out_dir, 'run_conpyro_errors.csv')
    print(f'\nSaving the Error Report to: {error_report_path}')
    error_handling.write_report(
        error_report_path,
        plot_df=pd.concat([df, skipped_df]) if not skipped_df.empty else df,
    )

    return


# Test routine for ConPyro modelling
if __name__ == '__main__':
    # Define input and output folders
    examples_dir = helper.get_examples_dir(os.path.dirname(__file__))
    _out_dir = os.path.join(examples_dir, 'results', 'conpyro')
    # The ConPyro input dataframe must have weather data attached for ConPyro/FOFEM modelling
    # Required weather columns for ConPyro modelling: 'ws', 'wd', 'ffmc', 'dmc', 'bui', 'temp', 'rh'
    # Required weather columns for FOFEM mortality modelling: 'ws', 'temp'
    _in_dir = os.path.join(examples_dir, 'results', 'wx_extract')
    _in_conpyro_csv_path = os.path.join(_in_dir, 'conpyro_df_wx.csv')
    _tree_csv_path = os.path.join(examples_dir, 'results', 'fuel_analyst', 'master_tree_df.csv')
    _fofem_consume_csv_path = os.path.join(
        examples_dir, 'results', 'fuel_analyst', fofem_units.consume_filename('SI')
    )
    _fire_modelling_dict = default_fire_modelling_dict

    # Run ConPyro modelling
    run_conpyro(
        out_dir=_out_dir,
        in_conpyro_csv_path=_in_conpyro_csv_path,
        in_tree_csv_path=_tree_csv_path,
        in_fofem_consume_csv_path=_fofem_consume_csv_path,
        fire_modelling_params=_fire_modelling_dict,
    )
