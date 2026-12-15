# -*- coding: utf-8 -*-
"""
Created on Wed Feb 12, 15:00:00 2026

@author: Gregory A. Greene
"""
__author__ = ['Gregory A. Greene']

import logging
import os
import numpy as np
import pandas as pd
from typing import Optional, Union

from ..components import helper
from ..components import season_calendar

logger = logging.getLogger(__name__)


def _add_conpyro_season_column(merged_df: pd.DataFrame, plot_id_col: Optional[str] = None) -> pd.DataFrame:
    """
    Add a 'conpyro_season' column with the ConPyro moisture season of each weather date.

    The ConPyro calendar (Sp through 31 May, Sp-Su through 15 June, Su through 31 August, and F
    after that) is independent of the three-season calendar behind the 'season' column, which
    refines FBP fuel types and keeps its own boundaries. A missing or invalid weather date leaves
    the season blank and is logged once per plot.

    :param merged_df: DataFrame containing merged plot and weather data, with a 'wx_date' column.
    :param plot_id_col: Name of the plot ID column used to tag warnings for rows with an unusable
        weather date; None logs them without a plot ID.
    :return: DataFrame with 'conpyro_season' placed immediately after 'season' (or after
        'wx_date' when there is no 'season' column); unchanged when 'wx_date' is absent.
    """
    if 'wx_date' not in merged_df.columns:
        return merged_df
    month_day = season_calendar.parse_month_day(merged_df['wx_date'])
    conpyro_season = season_calendar.calc_conpyro_season(month_day)
    invalid = conpyro_season.isna()
    if invalid.any():
        if plot_id_col is not None and plot_id_col in merged_df.columns:
            plot_ids = merged_df.loc[invalid, plot_id_col].drop_duplicates().tolist()
        else:
            plot_ids = [None]
        for plot_id in plot_ids:
            logger.warning(
                'conpyro_season is blank for rows whose wx_date is missing or not a valid YYYYMMDD date.',
                extra={'unique_id': plot_id, 'issue_code': 'conpyro_season_invalid_wx_date'},
            )
    merged_df = merged_df.drop(columns=['conpyro_season'], errors='ignore')
    anchor = 'season' if 'season' in merged_df.columns else 'wx_date'
    position = list(merged_df.columns).index(anchor) + 1
    merged_df.insert(position, 'conpyro_season', conpyro_season.reindex(merged_df.index).values)
    return merged_df


def _add_season_column(
        merged_df: pd.DataFrame,
        Summer_start: int,
        fall_start: int
) -> pd.DataFrame:
    """
    Add a 'season' column to merged_df based on 'wx_date' and given seasonal boundaries.

    :param merged_df: DataFrame containing merged plot and weather data, with 'wx_date' column
    :param Summer_start: Integer representing the month and day (MMDD) when Summer starts (e.g., 615 for June 15)
    :param fall_start: Integer representing the month and day (MMDD) when fall starts (e.g., 915 for September 15)
    :return: DataFrame with added 'season' column
    """
    if 'wx_date' in merged_df.columns:
        merged_df['month_day'] = merged_df['wx_date'].astype(str).str[4:8].astype(int)
        conditions = [
            merged_df['month_day'] < Summer_start,
            (merged_df['month_day'] >= Summer_start) & (merged_df['month_day'] < fall_start),
            merged_df['month_day'] >= fall_start
        ]
        choices = ['Spring', 'Summer', 'Fall']
        merged_df['season'] = np.select(conditions, choices, default='fall')
        # Move 'season' column immediately after 'wx_date'
        cols = list(merged_df.columns)
        if 'wx_date' in cols and 'season' in cols:
            wx_idx = cols.index('wx_date')
            cols.insert(wx_idx + 1, cols.pop(cols.index('season')))
            merged_df = merged_df[cols]
        merged_df = merged_df.drop(columns=['month_day'])
    return merged_df


def _refine_fbp_fuel_types_by_season(merged_df: pd.DataFrame) -> pd.DataFrame:
    """
    Refine seasonal FBP fuel types based on user-defined season.
        - O1a/O1b codes changed to O1a in Spring, O1b otherwise.
        - M1/M2 codes changed to M2 in Summer, M1 otherwise.
        - M3/M4 codes changed to M4 in Summer, M3 otherwise.
        - D1/D2 codes changed to D2 in Summer, D1 otherwise.

    :param merged_df: DataFrame containing merged plot and weather data, with 'fbp_fuel_type' and 'season' columns
    :return: DataFrame with refined 'fbp_fuel_type' based on season
    """
    if 'fbp_fuel_type' in merged_df.columns and 'season' in merged_df.columns:
        # Text operations need a text column; an all-empty column can arrive as floating-point missing values
        merged_df['fbp_fuel_type'] = merged_df['fbp_fuel_type'].astype('string')
        # O1a/O1b
        merged_df.loc[merged_df['season'] == 'Spring', 'fbp_fuel_type'] = (
            merged_df.loc[merged_df['season'] == 'Spring', 'fbp_fuel_type'].str.replace('O1b', 'O1a')
        )
        merged_df.loc[merged_df['season'] != 'Spring', 'fbp_fuel_type'] = (
            merged_df.loc[merged_df['season'] != 'Spring', 'fbp_fuel_type'].str.replace('O1a', 'O1b')
        )
        # M1/M2
        merged_df.loc[merged_df['season'] == 'Summer', 'fbp_fuel_type'] = (
            merged_df.loc[merged_df['season'] == 'Summer', 'fbp_fuel_type'].str.replace('M1', 'M2')
        )
        merged_df.loc[merged_df['season'] != 'Summer', 'fbp_fuel_type'] = (
            merged_df.loc[merged_df['season'] != 'Summer', 'fbp_fuel_type'].str.replace('M2', 'M1')
        )
        # M3/M4
        merged_df.loc[merged_df['season'] == 'Summer', 'fbp_fuel_type'] = (
            merged_df.loc[merged_df['season'] == 'Summer', 'fbp_fuel_type'].str.replace('M3', 'M4')
        )
        merged_df.loc[merged_df['season'] != 'Summer', 'fbp_fuel_type'] = (
            merged_df.loc[merged_df['season'] != 'Summer', 'fbp_fuel_type'].str.replace('M4', 'M3')
        )
        # D1/D2
        merged_df.loc[merged_df['season'] == 'Summer', 'fbp_fuel_type'] = (
            merged_df.loc[merged_df['season'] == 'Summer', 'fbp_fuel_type'].str.replace('D1', 'D2')
        )
        merged_df.loc[merged_df['season'] != 'Summer', 'fbp_fuel_type'] = (
            merged_df.loc[merged_df['season'] != 'Summer', 'fbp_fuel_type'].str.replace('D2', 'D1')
        )
    return merged_df


def merge_weather_data(
        plot_data_path: str,
        plot_merge_col_name: str,
        wx_data_path: str,
        wx_merge_col_name: Union[str, None],
        wx_merge_vars: Union[list[str], None],
        out_path: str,
        add_season: bool = True,
        refine_fbp_seasonally: bool = True,
        summer_start: int = 615,
        fall_start: int = 915,
) -> None:
    """
    Merge extracted weather data with other plot-level data from a CSV.

    :param plot_data_path: Path to the CSV file containing plot-level data to merge
        (must include plot_merge_col_name)
    :param plot_merge_col_name: Name of the unique ID column in the plot data CSV used for merging
        (e.g., "unique_id")
    :param wx_data_path: Path to the CSV file containing extracted weather data to merge
        (must include wx_merge_col_name)
    :param wx_merge_col_name: Name of the unique ID column in the weather data CSV used for merging,
        or None to merge all weather data with each plot row
    :param wx_merge_vars: Weather columns to merge, or None to use every non-ID
        weather column
    :param out_path: Path to save the merged CSV file
    :param add_season: Whether to add a 'season' column based on 'wx_date' (default: True). It also adds a
        'conpyro_season' column (Sp, Sp-Su, Su, or F) from the ConPyro moisture-season calendar, independent of
        summer_start and fall_start, which run_conpyro() prefers when season is 'use_csv'
    :param refine_fbp_seasonally: Whether to refine FBP fuel types based on season
        (e.g., convert 'D' to 'S' for Summer) if 'fbp_fuel_type' column is present (default: True)
    :param summer_start: Integer representing the month and day (MMDD) when Summer starts (default: 615 for June 15)
        Required if add_season or refine_fbp_seasonally is True
    :param fall_start: Integer representing the month and day (MMDD) when fall starts (default: 915 for September 15)
        Required if add_season or refine_fbp_seasonally is True
    :return: None. Writes the merged table to out_path. For a keyed merge
        (wx_merge_col_name is not None), plot rows with no matching weather row are excluded
        from out_path and written instead to missing_wx.csv beside it - written even when every
        plot matches, in which case it contains headers and no data rows. Cartesian-product mode
        (wx_merge_col_name is None) does not produce missing_wx.csv.
    """
    # Check if required parameters are provided when adding season or refining FBP fuel types
    if (add_season or refine_fbp_seasonally) and (summer_start is None or fall_start is None):
        raise ValueError('Summer_start and fall_start parameters must be provided when add_season or '
                         'refine_fbp_seasonally is True.')

    # Ensure output directory exists
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    print('Merging extracted weather data with other plot data...')
    plot_df = helper.get_df(plot_data_path)
    wx_df = helper.get_df(wx_data_path)
    # fbp_fuel_type is text, but an empty placeholder column (the state before FBP fuel typing) is read from a CSV
    # as floating-point missing values, so declare it as text
    if 'fbp_fuel_type' in plot_df.columns:
        plot_df['fbp_fuel_type'] = plot_df['fbp_fuel_type'].astype('string')
    # Get weather variables to merge
    if wx_merge_vars is not None:
        wx_merge_vars = [var for var in wx_merge_vars if var in wx_df.columns]
    else:
        wx_merge_vars = [col for col in wx_df.columns if ((col != wx_merge_col_name) and (col != plot_merge_col_name))]
    if plot_merge_col_name not in plot_df.columns:
        raise ValueError(f'Plot ID column "{plot_merge_col_name}" not found in '
                         f'plot data columns: {list(plot_df.columns)}')
    if wx_merge_col_name is not None:
        if wx_merge_col_name not in wx_df.columns:
            raise ValueError(f'Plot ID column "{wx_merge_col_name}" not found in '
                             f'weather data columns: {list(wx_df.columns)}')
        # Merge on the specified ID columns. Use pandas' own merge indicator to detect an
        # unmatched plot row rather than a weather value like wx_date: wx_date may be missing
        # from a matched weather row, or omitted from wx_merge_vars entirely when seasonal
        # behavior is disabled, so it cannot reliably stand in for match status.
        merge_indicator_col = '_wx_merge_status'
        wx_merge_cols = [wx_merge_col_name] + wx_merge_vars
        if merge_indicator_col in plot_df.columns or merge_indicator_col in wx_merge_cols:
            raise ValueError(
                f'Internal merge-indicator column name "{merge_indicator_col}" collides with '
                'an existing plot or weather data column. Rename that column before merging.'
            )
        # pandas matches a null left key against a null right key. Drop right-side rows with a
        # missing merge key first, so a plot row with a missing key can never spuriously match a
        # weather row that also has a missing key - it becomes left_only, as a missing plot key
        # genuinely has no real weather match.
        wx_df_for_merge = wx_df[wx_merge_cols]
        wx_df_for_merge = wx_df_for_merge.loc[wx_df_for_merge[wx_merge_col_name].notna()]
        merged_df = plot_df.merge(
            wx_df_for_merge,
            left_on=plot_merge_col_name,
            right_on=wx_merge_col_name,
            how='left',
            indicator=merge_indicator_col,
        )

        # Split out plot rows with no matching weather row before any wx_date/season/FBP
        # processing below, so an unmatched row's missing weather values never influence that
        # processing and its own missing values are never mistaken for an unmatched row.
        missing_mask = merged_df[merge_indicator_col].eq('left_only')
        missing_wx_df = merged_df.loc[missing_mask].drop(columns=merge_indicator_col)
        merged_df = merged_df.loc[~missing_mask].drop(columns=merge_indicator_col)

        # Always (re)write missing_wx.csv, even when every plot matches, so a stale diagnostic
        # from an earlier run is never mistaken for the current result. Fail clearly instead of
        # silently overwriting an input or the primary output if the fixed diagnostic name
        # happens to collide with one of those paths.
        missing_wx_path = os.path.join(os.path.dirname(out_path), 'missing_wx.csv')
        colliding_paths = {
            name: path for name, path in
            (('out_path', out_path), ('plot_data_path', plot_data_path), ('wx_data_path', wx_data_path))
            if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(missing_wx_path))
        }
        if colliding_paths:
            raise ValueError(
                f'The missing-weather diagnostic path "{missing_wx_path}" collides with '
                f'{list(colliding_paths.keys())}. Choose an out_path whose directory does not '
                'already contain a file named "missing_wx.csv" that must be preserved.'
            )
        missing_wx_df.to_csv(missing_wx_path, index=False)
    else:
        # Remove plot_merge_col_name from wx_df if it exists to avoid duplication in the merge
        if plot_merge_col_name in wx_df.columns:
            wx_df = wx_df.drop(columns=[plot_merge_col_name])
        # Filter wx_df to only include the specified weather variables
        wx_df = wx_df[wx_merge_vars]
        # Cartesian product: merge all wx_df rows with each plot_df row
        plot_df['_tmp_key'] = 1
        wx_df['_tmp_key'] = 1
        merged_df = plot_df.merge(wx_df, on='_tmp_key').drop('_tmp_key', axis=1)

    # Change FBP fuel types to match season of weather data (if applicable)
    if 'fbp_fuel_type' in merged_df.columns:
        merged_df['month_day'] = pd.to_datetime(merged_df['wx_date']).dt.strftime('%m%d').astype(int)
        merged_df['season'] = merged_df['month_day'].apply(
            lambda x: 'Summer' if summer_start <= x < fall_start else 'Fall/Winter'
        )
        # Update FBP fuel types based on season
        merged_df['fbp_fuel_type'] = merged_df.apply(
            lambda row: row['fbp_fuel_type'].replace('D', 'S') if row['season'] == 'Summer' else row['fbp_fuel_type'],
            axis=1
        )
        merged_df = merged_df.drop(columns=['month_day', 'season'])

    # Add a 'season' column based on 'wx_date' and Summer/fall start dates if requested
    if add_season or refine_fbp_seasonally:
        merged_df = _add_season_column(merged_df, summer_start, fall_start)

    # With season output enabled, also write the ConPyro moisture season (Sp, Sp-Su, Su, F). It uses the shared
    # ConPyro calendar, not summer_start/fall_start, which only drive the FBP-oriented 'season' column
    if add_season:
        merged_df = _add_conpyro_season_column(merged_df, plot_merge_col_name)

    # Refine FBP fuel types based on season
    if refine_fbp_seasonally and ('fbp_fuel_type' in merged_df.columns):
        merged_df = _refine_fbp_fuel_types_by_season(merged_df)
        # Drop 'season' column if it was only added for refining FBP fuel types and not requested to be kept
        if not add_season:
            merged_df = merged_df.drop(columns=['season'], errors='ignore')

    merged_df.to_csv(out_path, index=False)
    print('Saved merged data: ', out_path)

    return


# Test routine for merging weather data with plot data
if __name__ == '__main__':
    # Define input and output directories
    examples_dir = helper.get_examples_dir(os.path.dirname(__file__))
    _out_dir = os.path.join(examples_dir, 'results', 'wx_extract')
    _out_file_name = 'wx_data'
    # No FBP typing available yet (blocked on a new FBP-prep dataset, see
    # development/plans/2026-08-31-demo-dataset-replacement-and-section3.md
    # Open Question #2) so this reads the plain ConPyro table, not an
    # FBP-typed one, and disables FBP seasonal refinement below.
    _plot_data_path = os.path.join(examples_dir, 'results', 'fuel_analyst', 'conpyro_df.csv')
    _plot_merge_col_name = 'unique_id'
    _wx_data_path = os.path.join(_out_dir, f'{_out_file_name}.csv')
    _wx_merge_col_name = 'unique_id'  # Assign as None to merge all weather data with each plot
    _wx_merge_vars = None
    _out_path = os.path.join(_out_dir, f'conpyro_df_wx.csv')
    _add_season = True
    _refine_fbp_seasonally = False  # No 'fbp_fuel_type' column present; see note above
    _summer_start = 615
    _fall_start = 915

    merge_weather_data(
        plot_data_path=_plot_data_path,
        plot_merge_col_name=_plot_merge_col_name,
        wx_data_path=_wx_data_path,
        wx_merge_col_name=_wx_merge_col_name,
        wx_merge_vars=_wx_merge_vars,
        out_path=_out_path,
        add_season=_add_season,
        refine_fbp_seasonally=_refine_fbp_seasonally,
        summer_start=_summer_start,
        fall_start=_fall_start
    )
