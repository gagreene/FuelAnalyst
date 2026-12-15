# -*- coding: utf-8 -*-
"""
ConPyro moisture-season calendar shared by the weather merge and the ConPyro runner.

The four ConPyro moisture seasons (``Sp``, ``Sp-Su``, ``Su``, ``F``) are independent of the
three-season calendar that ``merge_weather_data()`` uses to refine FBP fuel types (summer from
15 June and fall from 15 September by default). The cutoffs below are inclusive MMDD upper
bounds, matching the ConPyro calendar: 31 May, 15 June, 31 August, and 31 December. A date after
31 August (1 September onward) is fall.

The calendar is implemented here rather than imported from the vendored ConPyro package, which
keeps FuelAnalyst's date-derived seasons correct for any vendored ConPyro version.
"""
import numpy as np
import pandas as pd
from typing import Optional, Union

# Inclusive MMDD upper bounds of the ConPyro moisture seasons, in calendar order.
CONPYRO_SEASON_CUTOFFS = (('Sp', 531), ('Sp-Su', 615), ('Su', 831), ('F', 1231))

# ConPyro's numeric season codes (Python numbering).
CONPYRO_SEASON_CODES = {'Sp': 1, 'Sp-Su': 2, 'Su': 3, 'F': 4}

# Accepted spellings of the canonical labels (case-insensitive); 'T' is ConPyro's alias of 'Sp-Su'.
_LABEL_ALIASES = {'sp': 'Sp', 'sp-su': 'Sp-Su', 't': 'Sp-Su', 'su': 'Su', 'f': 'F'}


def _as_text(values: pd.Series) -> pd.Series:
    """
    Convert values to stripped text, leaving missing values and blanks missing.

    :param values: Series of labels or dates.
    :return: Object Series of stripped strings, with missing values and blank strings as NaN.
    """
    text = values.astype('object').where(values.notna(), np.nan)
    text = text.map(lambda value: value if pd.isna(value) else str(value).strip())
    return text.where(text.fillna('') != '', np.nan)


def _normalize_labels(values: pd.Series) -> pd.Series:
    """
    Map season labels to the canonical ConPyro labels.

    :param values: Series of season labels, in any case, including the ConPyro alias ``T``.
    :return: Object Series of ``Sp``, ``Sp-Su``, ``Su``, or ``F``; anything else is NaN.
    """
    text = _as_text(values)
    return text.map(lambda value: np.nan if pd.isna(value) else _LABEL_ALIASES.get(value.lower(), np.nan))


def calc_conpyro_season(month_day: Union[int, float, pd.Series, np.ndarray]) -> Union[str, pd.Series, np.ndarray]:
    """
    Convert month-and-day values (MMDD) to ConPyro moisture-season labels.

    The cutoffs are inclusive: 531 and below is ``Sp``, 532 to 615 is ``Sp-Su``, 616 to 831 is
    ``Su``, and 832 to 1231 is ``F``.

    :param month_day: One MMDD value (for example 531 for 31 May), or a Series or array of them.
        Missing values and values outside 101 to 1231 give a missing result.
    :return: A label string for a scalar input, a Series (same index) for a Series input, or an
        object array for an array input; a missing or invalid month and day gives NaN.
    """
    labels = np.array([label for label, _ in CONPYRO_SEASON_CUTOFFS], dtype=object)
    cutoffs = np.array([cutoff for _, cutoff in CONPYRO_SEASON_CUTOFFS])
    values = np.asarray(month_day, dtype=float)
    valid = np.isfinite(values) & (values >= 101) & (values <= cutoffs[-1])
    positions = np.searchsorted(cutoffs, np.where(valid, values, cutoffs[-1]), side='left')
    chosen = np.asarray(labels[np.minimum(positions, len(labels) - 1)], dtype=object)
    result = np.where(valid, chosen, np.array(np.nan, dtype=object)).astype(object)
    if isinstance(month_day, pd.Series):
        return pd.Series(result, index=month_day.index, dtype=object)
    if result.ndim == 0:
        return result.item()
    return result


def parse_month_day(wx_date: pd.Series) -> pd.Series:
    """
    Extract the month and day (MMDD) from weather dates, accepting real calendar dates only.

    :param wx_date: Series of weather dates as YYYYMMDD integers, floats, or text, or as ISO
        ``YYYY-MM-DD`` text.
    :return: Float Series of MMDD values (for example 531 for 31 May); a missing value, a value
        that is not an eight-digit date, or an impossible date (such as 20230229) is NaN.
    """
    text = _as_text(wx_date)
    text = text.map(lambda value: value if pd.isna(value) else value.replace('-', ''))
    text = text.str.replace(r'\.0+$', '', regex=True)
    text = text.where(text.str.fullmatch(r'\d{8}').fillna(False), np.nan)
    dates = pd.to_datetime(text, format='%Y%m%d', errors='coerce')
    return (dates.dt.month * 100 + dates.dt.day).astype(float)


def resolve_csv_seasons(
        df: pd.DataFrame,
        wx_dates: Optional[Union[pd.Series, int, str]] = None
) -> tuple:
    """
    Resolve the ConPyro moisture season of each row of an input table that supplies seasons.

    The dedicated ``conpyro_season`` column wins when a row has a value. A nonblank value that is
    not a canonical label (``Sp``, ``Sp-Su``, ``T``, ``Su``, or ``F``) is unusable. Otherwise a
    canonical label in the legacy ``season`` column is used. Any other row, including one whose
    ``season`` holds an ambiguous three-season label (``Spring``, ``Summer``, ``Fall``) or is
    blank, takes the season of its weather date from the ConPyro calendar. A row with no usable
    label and no valid date is unusable.

    :param df: Input table, with ``conpyro_season`` and/or ``season`` columns and, when the
        dates are not supplied separately, a ``wx_date`` column.
    :param wx_dates: Weather dates for the rows: a Series aligned to df, one date for every row,
        or None to read df's ``wx_date`` column.
    :return: Tuple of two Series indexed like df: the canonical season labels (NaN where
        unusable) and a text reason for each unusable row (empty text for usable rows).
    """
    labels = pd.Series(np.nan, index=df.index, dtype=object)
    reasons = pd.Series('', index=df.index, dtype=object)
    dedicated_value = pd.Series(np.nan, index=df.index, dtype=object)
    if 'conpyro_season' in df.columns:
        dedicated_value = _as_text(df['conpyro_season'])
        labels = _normalize_labels(df['conpyro_season'])
        invalid_dedicated = dedicated_value.notna() & labels.isna()
    else:
        invalid_dedicated = pd.Series(False, index=df.index)
    legacy_value = pd.Series(np.nan, index=df.index, dtype=object)
    if 'season' in df.columns:
        legacy_value = _as_text(df['season'])
        labels = labels.where(labels.notna() | invalid_dedicated, _normalize_labels(df['season']))

    if wx_dates is None:
        wx_dates = df['wx_date'] if 'wx_date' in df.columns else pd.Series(np.nan, index=df.index, dtype=object)
    elif not isinstance(wx_dates, pd.Series):
        wx_dates = pd.Series(wx_dates, index=df.index, dtype=object)
    else:
        wx_dates = wx_dates.reindex(df.index)

    needs_date = labels.isna() & ~invalid_dedicated
    if needs_date.any():
        derived = calc_conpyro_season(parse_month_day(wx_dates))
        labels = labels.where(~needs_date, derived)

    for row in df.index[invalid_dedicated]:
        reasons[row] = (f"conpyro_season value '{dedicated_value[row]}' is not Sp, Sp-Su, T, Su, or F")
    unusable = labels.isna() & ~invalid_dedicated
    for row in df.index[unusable]:
        season_text = ('blank' if pd.isna(legacy_value[row]) else f"'{legacy_value[row]}'")
        date_value = wx_dates[row]
        date_text = ('missing' if pd.isna(date_value) else f"'{date_value}'")
        reasons[row] = (f"no usable moisture season: the season label is {season_text} (not Sp, Sp-Su, T, Su, "
                        f"or F) and wx_date is {date_text}, which is not a valid YYYYMMDD date")
    return labels.where(~invalid_dedicated, np.nan), reasons
