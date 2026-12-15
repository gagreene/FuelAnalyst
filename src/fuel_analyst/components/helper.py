# -*- coding: utf-8 -*-
"""
Created on Tue May 27, 9:25:00 2025

@author: Gregory A. Greene
"""
__author__ = ['Gregory A. Greene']

import csv as CSV
import os
import re
import shutil
import pandas as pd

# The source columns that identify a plot within a survey year.
PLOT_IDENTIFIER_COLUMNS = ('treatment_area', 'treatment_unit', 'treatment_type', 'plot_id')

# Internal calculation exclusion marker set by trees.process_trees(); not exported to CSV.
TREES_EXCLUDED_COLUMN = '_trees_excluded'

# Fixed-name ConPyro midstory load entries. trees.process_trees() marks each plot whose sampled trees establish that
# an entry's size class is empty with an internal '_<entry>_class_empty' column (not exported to CSV).
MIDSTORY_LOAD_ENTRIES = ('conpyro_cfl_midstry', 'conpyro_cbd_midstry', 'conpyro_dead_branch_fl_midstry')
MIDSTORY_CLASS_EMPTY_SUFFIX = '_class_empty'


def add_line_to_csv(file_path: str, add_list: list, position: int) -> None:
    """
    Add a line to a CSV file at a specified position.

    :param file_path: Path to the CSV file.
    :param add_list: List of values to add as a new line in the CSV.
    :param position: Line number (0-indexed) where the new line should be inserted.
    :return: None
    """
    with open(file_path, 'r') as in_file:
        reader = list(CSV.reader(in_file))
        reader.insert(position, add_list)

    with open(file_path, 'w', newline='') as out_file:
        writer = CSV.writer(out_file)
        for line in reader:
            writer.writerow(line)


def attach_columns(df: pd.DataFrame, columns: dict | pd.DataFrame) -> pd.DataFrame:
    """
    Attach calculated columns while replacing existing columns with the same names.

    :param df: DataFrame receiving the calculated columns.
    :param columns: Mapping (or DataFrame) of output column names to calculated Series.
    :return: DataFrame with calculated columns attached and existing output columns
        replaced in their original positions.
    """
    output_names = list(columns)
    column_order = list(df.columns)
    column_order.extend(name for name in output_names if name not in df.columns)

    base_df = df.drop(columns=output_names, errors='ignore')
    result = pd.concat([base_df, pd.DataFrame(columns, index=df.index)], axis=1)
    return result.loc[:, column_order]


def delete_files(src_dir: str) -> None:
    """
    Delete all files and folders in the specified source directory.

    :param src_dir: Path to the source directory where files and folders will be deleted.
    :return: None
    """

    # Delete folders and files in src_dir if they already exist
    for item in os.listdir(src_dir):
        item_path = os.path.join(src_dir, item)
        if os.path.isfile(item_path):
            os.remove(item_path)
        elif os.path.isdir(item_path):
            shutil.rmtree(item_path)


def export_csv(df: pd.DataFrame, csv_path: str) -> None:
    """
    Export a DataFrame to a CSV file, overwriting the file if it already exists.

    :param df: DataFrame to export.
    :param csv_path: Path to the output CSV file.
    :return: None
    """
    # Remove the file if it already exists to avoid appending or file corruption
    if os.path.exists(csv_path):
        os.remove(csv_path)
    # Write the DataFrame to CSV without the index
    df.to_csv(csv_path, sep=',', index=False)
    return


def file_exists(file_path: str) -> bool:
    """
    Check if a file exists at the given path.

    :param file_path: Path to the file.
    :return: True if the file exists, False otherwise.
    """
    return os.path.isfile(file_path)


def get_development_dir(start_dir: str) -> str:
    """
    Get the root-level development directory for experimental scripts.

    :param start_dir: Directory to start searching from.
    :return: Absolute path to the repository development directory.
    """
    return os.path.join(get_repo_root(start_dir), 'development')


def get_df(csv_path: str) -> pd.DataFrame:
    """
    Read a CSV file into a pandas DataFrame.

    :param csv_path: Path to the CSV file.
    :return: DataFrame containing the CSV data.
    """
    print(f'\tGetting DataFrame from CSV file at: {csv_path}')
    # Read the CSV file with header row and no index column
    return pd.read_csv(csv_path, header=0, index_col=False, low_memory=False)


def get_examples_dir(start_dir: str) -> str:
    """
    Get the root-level examples directory for sample inputs and outputs.

    :param start_dir: Directory to start searching from.
    :return: Absolute path to the repository examples directory.
    """
    return os.path.join(get_repo_root(start_dir), 'examples')


def get_missing_df_columns(df: pd.DataFrame, required_columns: list) -> list:
    """
    Get a list of missing columns from a DataFrame based on a list of required column names.

    :param df: DataFrame to check.
    :param required_columns: List of required column names.
    :return: List of missing required columns.
    """
    missing_columns = [col for col in required_columns if col not in df.columns]
    return missing_columns


def get_repo_root(start_dir: str) -> str:
    """
    Find the repository root by walking upward from a starting directory.

    :param start_dir: Directory to start searching from.
    :return: Absolute path to the repository root.
    """
    current_dir = os.path.abspath(start_dir)

    while True:
        if (
            os.path.isdir(os.path.join(current_dir, 'src', 'fuel_analyst'))
            and os.path.isfile(os.path.join(current_dir, 'pyproject.toml'))
        ):
            return current_dir

        parent_dir = os.path.dirname(current_dir)
        if parent_dir == current_dir:
            raise FileNotFoundError(f'Could not locate the repository root from: {start_dir}')
        current_dir = parent_dir


def get_tree_excluded_plots(df: pd.DataFrame) -> pd.Series:
    """
    Flag effective tree calculation exclusions after the explicit-absence exception.

    Trees marks calculation exclusions internally. Confirmed all-N absence bypasses a sampling exclusion,
    but never an unlisted-species exclusion. Unknown inputs must not become zero stand fuels.

    :param df: Plot-level DataFrame, which may carry the marker column from process_trees().
    :return: Boolean Series aligned with df. True identifies a species exclusion or an
        exclusion without confirmed empty inventory; missing observations are classified separately.
    """
    if TREES_EXCLUDED_COLUMN not in df.columns:
        return pd.Series(False, index=df.index, dtype=bool)
    excluded = df[TREES_EXCLUDED_COLUMN].fillna(False).astype(bool)
    absent = df.get('_trees_confirmed_absent', pd.Series(False, index=df.index)).fillna(False).astype(bool)
    species = df.get('_trees_species_excluded', pd.Series(False, index=df.index)).fillna(False).astype(bool)
    return species | (excluded & ~absent)


def get_tree_model_eligibility(df: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """
    Distinguish collected, known tree observations from missing or excluded inputs.

    :param df: Merged plot data carrying Trees parent, explicit-absence, and presence markers.
    :return: Eligible mask and unknown reasons. Unchecked Trees uses surface inputs;
        sampled Trees requires resolved live presence or covered zero-live absence.
    """
    selected = df.get('form_select', pd.Series('trees', index=df.index)).fillna('').str.contains(r'\btrees\b', regex=True)
    parent = df.get('_tree_parent_present', pd.Series(False, index=df.index)).fillna(False).astype(bool)
    absent = df.get('_trees_confirmed_absent', pd.Series(False, index=df.index)).fillna(False).astype(bool)
    present = df.get('conpyro_live_trees_present', df.get('_tree_live_trees_present', pd.Series(pd.NA, index=df.index)))
    known = (present.eq(True) | present.eq(False)).fillna(False)
    excluded = get_tree_excluded_plots(df)
    eligible = (~excluded if 'form_select' not in df else ~selected | (parent & (known | absent) & ~excluded))
    reason = pd.Series('', index=df.index, dtype=object)
    reason.loc[~eligible] = 'sampled tree observations do not establish live presence or covered zero-live absence'
    evidence = df.get('_tree_model_unknown_reason', pd.Series('', index=df.index)).fillna('')
    reason.loc[~eligible & evidence.ne('')] = evidence.loc[~eligible & evidence.ne('')]
    reason.loc[excluded & selected] = 'tree inputs were excluded after a data validation error'
    reason.loc[~parent & selected & evidence.eq('')] = 'Trees parent row is missing'
    reason.loc[eligible] = ''
    return eligible, reason


def get_unique_id(df: pd.DataFrame, keep_latest: bool = True) -> pd.DataFrame:
    """
    Build canonical plot identifiers and retain the latest duplicate survey record.

    :param df: Survey123 parent-form DataFrame containing identity and date fields.
    :param keep_latest: Whether to discard older records for duplicate canonical IDs.
    :return: DataFrame with survey years and canonical IDs, sorted by survey timestamp.
    """
    # Parse _date to datetime; try both known formats
    parsed = pd.to_datetime(df['_date'], format='%m/%d/%Y %H:%M', errors='coerce')
    mask = parsed.isna()
    if mask.any():
        parsed = parsed.copy()
        parsed[mask] = pd.to_datetime(df.loc[mask, '_date'], format='%m/%d/%Y %I:%M:%S %p', errors='coerce')

    still_missing = parsed.isna()
    if still_missing.any():
        bad_samples = df.loc[still_missing, '_date'].head(3).tolist()
        raise ValueError(
            f"'_date' column contains {still_missing.sum()} unparseable value(s). "
            f"Expected '%m/%d/%Y %H:%M' or '%m/%d/%Y %I:%M:%S %p'. "
            f"Sample bad values: {bad_samples}"
        )

    df['year'] = parsed.dt.year
    df['unique_id'] = df[[*PLOT_IDENTIFIER_COLUMNS, 'year']].apply(
        lambda x: '_'.join(x.astype(str)), axis=1)

    # Sort by parsed datetime (not raw string) so keep='last' correctly retains most recent
    df = df.assign(_date_parsed=parsed).sort_values(by='_date_parsed')
    if keep_latest:
        df = df.drop_duplicates(subset='unique_id', keep='last')
    return df.drop(columns=['_date_parsed'])


def log_tree_model_issues(df: pd.DataFrame, eligible: pd.Series, reasons: pd.Series) -> None:
    """
    Report unresolved sampled Trees once, retaining existing calculation errors.

    :param df: Model-source rows containing canonical plot identities.
    :param eligible: Boolean eligibility mask aligned with df.
    :param reasons: Specific missing-class or invalid-observation explanations.
    :return: None. Writes one Trees error per unresolved plot, without duplicate exclusion errors.
    """
    from . import error_handling

    report = ~eligible & ~get_tree_excluded_plots(df)
    for unique_id in df.loc[report, 'unique_id'].drop_duplicates():
        reason = reasons.loc[df['unique_id'].eq(unique_id)].iloc[0]
        error_handling.get_logger('trees').error(
            'Plot omitted from ConPyro and FOFEM consumption: %s; no model stand inputs are generated.',
            reason, extra={'unique_id': unique_id, 'issue_code': 'tree_model_inputs_unknown'},
        )


def prepare_tree_model_inputs(df: pd.DataFrame, log_issues: bool = True) -> pd.DataFrame:
    """
    Select model-eligible rows and clear ignored or inapplicable live-tree inputs.

    :param df: Merged plot data; the original inventory is never modified.
    :param log_issues: Whether to report unknown observations omitted by this preparation.
    :return: Model copy with unknown sampled Trees omitted and surface-only fire behavior
        attributes set to zero. Consumption retains measured crown loads when Trees is selected.
    """
    from . import error_handling

    eligible, reasons = get_tree_model_eligibility(df)
    if log_issues:
        log_tree_model_issues(df, eligible, reasons)
    result = df.loc[eligible].copy()
    if 'form_select' not in result:
        error_handling.get_logger('trees').warning(
            'form_select is missing; preserving legacy tree inputs without applying the unticked-Trees rule.',
            extra={'issue_code': 'tree_model_inputs_form_select_missing'},
        )
    selected = result.get('form_select', pd.Series('trees', index=result.index)).fillna('').str.contains(r'\btrees\b')
    for public, private in [('conpyro_live_trees_present', '_tree_live_trees_present'),
                            ('conpyro_live_tree_density', '_tree_live_tree_density')]:
        if public not in result and private in result:
            result[public] = result[private]
    if 'form_select' not in result and 'conpyro_live_trees_present' not in result:
        density = pd.to_numeric(result.get('conpyro_live_tree_density',
                                          pd.Series(float('nan'), index=result.index)), errors='coerce')
        result['conpyro_live_trees_present'] = density.gt(0).astype('boolean').mask(density.isna())
    present = result.get('conpyro_live_trees_present', pd.Series(pd.NA, index=result.index))
    result['conpyro_live_trees_present'] = present
    surface = ~selected | present.eq(False).fillna(False)
    if not surface.any():
        return result
    ignored = ~selected
    for column in ['_trees_excluded', '_trees_species_excluded']:
        if column in result:
            result.loc[ignored, column] = False
    result['conpyro_live_trees_present'] = present.mask(ignored, False)
    fields = [
        'conpyro_live_tree_density', 'stand_pct_cnfr_live', 'conpyro_cfl_ovrstry', 'conpyro_cbd_ovrstry',
        'conpyro_cfl_midstry', 'conpyro_cbd_midstry', 'conpyro_dead_branch_fl_midstry',
        'conpyro_ht_ovrstry_live', 'conpyro_ht_midstry_live', 'conpyro_ht_midstry_dead',
        'conpyro_cbh_ovrstry', 'conpyro_cbh_midstry', 'conpyro_fsg',
    ]
    for column in fields:
        if column not in result:
            result[column] = pd.Series(float('nan'), index=result.index)
        result.loc[surface, column] = 0.
    canopy_absent = ignored | result.get(
        '_trees_confirmed_absent', pd.Series(False, index=result.index),
    ).fillna(False).astype(bool)
    for column in ['stand_foliage_fofem_kgpm2_sum', 'stand_branches_fofem_kgpm2_sum']:
        if column not in result:
            result[column] = pd.Series(float('nan'), index=result.index)
        result.loc[canopy_absent, column] = 0.
    for index in range(1, 7):
        code, percent = f'SPECIES_CD_{index}', f'SPECIES_PCT_{index}'
        if code not in result:
            result[code] = pd.Series(None, index=result.index, dtype=object)
        else:
            result[code] = result[code].astype(object)
        result.loc[surface, code] = None
        if percent not in result:
            result[percent] = pd.Series(float('nan'), index=result.index)
        result.loc[surface, percent] = 0.
    return result


def sort_list(lst: list) -> list:
    """
    Sort a list of strings in alphanumeric order, handling both numbers and text correctly.

    :param lst: List of strings to be sorted.
    :return: Sorted list in alphanumeric order.
    """
    def alphanum_key(key):
        """
        Split one string into lowercase text and integer sort components.

        :param key: String value to convert into a natural-sort key.
        :return: Text and integer components used for alphanumeric sorting.
        """
        return [int(text) if text.isdigit() else text.lower()
                for text in re.split(r'(\d+)', key)]

    return sorted(lst, key=alphanum_key)
