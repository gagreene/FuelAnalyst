# -*- coding: utf-8 -*-
"""
Metric rules for stand-summary entries, shared by the pipeline and the Trees component.

The pipeline applies these rules to the merged stand-summary dictionary before processing, and
the Trees component applies them again before aggregating, so direct process_trees() calls are
normalized identically. Rechecking an entry that already follows the rules is silent, so a
top-level run reports each actual override once.
"""
__author__ = ['Gregory A. Greene']

from . import error_handling


# Attributes averaged with a tree weight, in the order of their tree_{att}_wtd columns.
WEIGHTED_ATTRIBUTES = (
    'ht',
    'cbh',
    'dcbh',
    'fsg',
    'crwn_dpth',
    'flame_length',
    'fire_intensity',
)

# Mean metrics and the per-hectare tree field that weights each: 'mean' is the standard
# (per-stem) mean weighted by tree density, 'mean_bawtd' the basal-area-weighted mean.
MEAN_WEIGHT_FIELDS = {
    'mean': 'tree_dens_ha',
    'mean_bawtd': 'tree_ba_ha',
}
# 'mean_blend' is the arithmetic average of the two means of the same group, (mean + mean_bawtd) / 2,
# missing when either mean is missing. It is calculated for WEIGHTED_ATTRIBUTES only, not for CBD.
BLEND_METRIC = 'mean_blend'
MEAN_METRICS = (*MEAN_WEIGHT_FIELDS, BLEND_METRIC)

# Metrics fixed by the default dictionaries, keyed by an entry's resolved att_source.
# The BA-weighted attributes (WEIGHTED_ATTRIBUTES) are not listed because their comments
# describe allowed options rather than a fixed value. CBD has its own rule (CBD_METRICS).
FIXED_STAND_SUMMARY_METRICS = {
    'dens': ['sum'],
    'ba': ['sum'],
    'cfl': ['sum'],
    'foliage': ['sum'],
    'branches': ['sum'],
    'wood': ['sum'],
    'bark': ['sum'],
    'foliage_fofem': ['sum'],
    'branches_fofem': ['sum'],
}

# CBD (summed canopy fuel load divided by the mean crown depth) accepts the two crown-depth
# weightings (not mean_blend). Legacy empty requests normalize silently to the BA-weighted value.
CBD_METRICS = tuple(MEAN_WEIGHT_FIELDS)
CBD_DEFAULT_METRICS = ['mean_bawtd']

# ConPyro stand attributes must each produce one column, so these fixed-name entries hold exactly
# one metric; anything else falls back to SINGLE_METRIC_DEFAULT.
SINGLE_METRIC_CONPYRO_ENTRIES = (
    'conpyro_ht_ovrstry_live',
    'conpyro_ht_midstry_live',
    'conpyro_ht_midstry_dead',
    'conpyro_cbh_ovrstry',
    'conpyro_cbh_midstry',
    'conpyro_fsg',
)
SINGLE_METRIC_CONPYRO_CBD_ENTRIES = (
    'conpyro_cbd_ovrstry',
    'conpyro_cbd_midstry',
)
SINGLE_METRIC_OPTIONS = ('min', 'max', 'mean', 'mean_bawtd', 'mean_blend')
SINGLE_METRIC_DEFAULT = ['mean_bawtd']

# Metrics a raw source outside WEIGHTED_ATTRIBUTES can supply to a fixed-name model entry.
_UNWEIGHTED_SOURCE_METRICS = ('min', 'max')


class StandSummaryMetricError(ValueError):
    """Raised when a required fixed-name model field cannot be calculated from its source."""


def _log_override(message: str, issue_code: str) -> None:
    """
    Log one metric override as a Trees warning.

    :param message: Complete warning message.
    :param issue_code: Issue code recorded with the warning.
    :return: None. Logs one warning on the Trees logger.
    """
    error_handling.get_logger('trees').warning(message, extra={'issue_code': issue_code})


def _source_metrics(att: str) -> tuple:
    """
    Return the metrics a resolved att_source can supply to a single-metric model entry.

    :param att: Resolved att_source of the entry.
    :return: Allowed metric names, in SINGLE_METRIC_OPTIONS order (only mean and mean_bawtd
        for cbd).
    """
    if att == 'cbd':
        return CBD_METRICS
    if att in WEIGHTED_ATTRIBUTES:
        return SINGLE_METRIC_OPTIONS
    return _UNWEIGHTED_SOURCE_METRICS


def _with_metrics(params: dict, metrics: list) -> dict:
    """
    Return the entry unchanged when it already stores the metric list, otherwise a copy.

    :param params: Stand-summary entry.
    :param metrics: Canonical metric list.
    :return: The original entry when its metrics equal the list (as a list), else a shallow copy
        holding a new list.
    """
    current = params.get('metrics')
    if isinstance(current, list) and current == metrics:
        return params
    # Different metrics, or the same metrics in a non-list form (None, 'sum'): store the list.
    return {**params, 'metrics': list(metrics)}


def enforce_stand_summary_metrics(stand_summary_params: dict) -> dict:
    """
    Apply the stand-summary metric rules to every entry of a dictionary.

    :param stand_summary_params: Stand-summary entries keyed by entry name.
    :return: A new dictionary; entries that already follow the rules are the original objects,
        overridden entries are shallow copies. The input dictionary and its entries are never
        modified. Each override is logged once (see normalize_stand_summary_entry()).
    """
    return {
        name: normalize_stand_summary_entry(name, params)
        for name, params in stand_summary_params.items()
    }


def normalize_metrics(requested) -> list:
    """
    Convert a metrics value to a list without duplicates.

    :param requested: None, a single metric name, or an iterable of metric names.
    :return: Metric names in request order with repeats removed; an empty list for None.
    """
    if requested is None:
        return []
    if isinstance(requested, str):
        return [requested]
    # Repeated metrics add nothing (and would otherwise look like several metrics).
    return list(dict.fromkeys(requested))


def normalize_stand_summary_entry(name: str, params: dict) -> dict:
    """
    Apply the metric rules to one stand-summary entry.

    Entries are matched by their resolved att_source (the entry key when att_source is omitted).
    The rules apply in order: fixed additive sources (sum only); CBD (mean, mean_bawtd, or both,
    one only for the fixed-name ConPyro entries; mean_blend is not accepted); then the
    single-metric rule of the fixed-name ConPyro entries (one of min, max, mean, mean_bawtd, or
    mean_blend), intersected with the metrics the source can supply. Other entries are returned
    unchanged.

    :param name: Stand-summary entry name.
    :param params: Stand-summary entry; never modified.
    :return: The original entry when it already follows the rules (or no rule applies), else a
        shallow copy with the canonical metric list. Overrides are logged once as Trees warnings
        with issue code 'fixed_metrics_overridden' (fixed sources and ordinary CBD entries) or
        'single_metric_overridden' (fixed-name ConPyro entries). Legacy empty CBD requests
        (omitted, None, or []) become ['mean_bawtd'] silently. Raises StandSummaryMetricError,
        after logging an error with issue code 'model_field_metric_unsupported', when a
        fixed-name ConPyro entry's source cannot supply any allowed metric, or when another
        fixed-name entry (override_field_name True) requests a mean (mean, mean_bawtd, or
        mean_blend) from a source outside WEIGHTED_ATTRIBUTES and cbd.
    """
    requested = normalize_metrics(params.get('metrics'))
    att = params.get('att_source', name)
    fixed = FIXED_STAND_SUMMARY_METRICS.get(att)
    fixed_name = name in SINGLE_METRIC_CONPYRO_ENTRIES or name in SINGLE_METRIC_CONPYRO_CBD_ENTRIES

    if fixed is not None:
        if requested != fixed:
            _log_override(
                f"Stand summary '{name}' (att_source '{att}') has fixed metrics {fixed}; "
                f"the requested metrics {requested} were replaced.",
                'fixed_metrics_overridden',
            )
        return _with_metrics(params, fixed)

    if att == 'cbd' and not fixed_name:
        if not requested:
            return _with_metrics(params, CBD_DEFAULT_METRICS)
        valid = [metric for metric in requested if metric in CBD_METRICS]
        canonical = valid or list(CBD_DEFAULT_METRICS)
        if len(valid) != len(requested):
            _log_override(
                f"Stand summary '{name}' (att_source 'cbd') accepts the metrics {list(CBD_METRICS)}; "
                f"the requested metrics {requested} were replaced with {canonical}.",
                'fixed_metrics_overridden',
            )
        return _with_metrics(params, canonical)

    if not fixed_name:
        unsupported = [metric for metric in requested if metric in MEAN_METRICS]
        if params.get('override_field_name', False) and att not in WEIGHTED_ATTRIBUTES and unsupported:
            # A fixed-name column cannot drop the mean it was configured to hold (ordinary entries
            # skip it with a warning in the Trees component instead)
            message = (
                f"Stand attribute '{name}' (att_source '{att}') requires the metrics "
                f"{unsupported}, which are calculated only for {list(WEIGHTED_ATTRIBUTES)} "
                f"(mean and mean_bawtd also for cbd)."
            )
            error_handling.get_logger('trees').error(
                message, extra={'issue_code': 'model_field_metric_unsupported'}
            )
            raise StandSummaryMetricError(message)
        # Store the materialized list: a one-shot or stream-backed iterable was consumed by
        # normalization, and an entry that already holds this list is returned unchanged
        return _with_metrics(params, requested)

    entry_options = CBD_METRICS if name in SINGLE_METRIC_CONPYRO_CBD_ENTRIES else SINGLE_METRIC_OPTIONS
    source_options = _source_metrics(att)
    allowed = [metric for metric in entry_options if metric in source_options]
    if len(requested) == 1 and requested[0] in allowed:
        return _with_metrics(params, requested)
    if att == 'cbd' and not requested:
        # Legacy empty CBD request: the historical BA-weighted value, without a warning.
        return _with_metrics(params, SINGLE_METRIC_DEFAULT)
    if SINGLE_METRIC_DEFAULT[0] not in allowed:
        message = (
            f"ConPyro stand attribute '{name}' needs exactly one metric from {allowed}, but its "
            f"att_source '{att}' cannot supply the requested metrics {requested}."
            if allowed else
            f"ConPyro stand attribute '{name}' needs one of the metrics {list(entry_options)}, "
            f"which its att_source '{att}' cannot supply."
        )
        error_handling.get_logger('trees').error(
            message, extra={'issue_code': 'model_field_metric_unsupported'}
        )
        raise StandSummaryMetricError(message)
    _log_override(
        f"ConPyro stand attribute '{name}' must have exactly one metric from {allowed}; "
        f"the requested metrics {requested} were replaced with {SINGLE_METRIC_DEFAULT}.",
        'single_metric_overridden',
    )
    return _with_metrics(params, SINGLE_METRIC_DEFAULT)
