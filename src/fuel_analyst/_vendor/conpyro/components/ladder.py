"""
Created on Thu Oct 16, 11:45:00 2025

@author: Gregory A. Greene
"""
__author__ = ['Gregory A. Greene']

import warnings
from dataclasses import dataclass
from datetime import datetime as dt

import numpy as np
from numpy import ma as mask

from .equations.ladder_eqs import (
    _round_r_2,
    calc_fmc,
    calc_live_sapling_contributions,
    calc_small_snag_contributions,
)

_LADDER_MEASUREMENTS = (
    'sfc', 'fsg', 'ht_midstry_live', 'ht_midstry_dead', 'cbh_ovrstry',
    'cbh_midstry', 'cfl_midstry', 'dead_branch_fl', 'fmc', 'lat', 'long',
    'elevation', 'd0', 'dj',
)
_LEGACY_LADDER_DEFAULTS = {'multiply_cfl': False, 'm': 4.2}


@dataclass(frozen=True)
class _LadderInputs:
    sfc: mask.MaskedArray
    fsg: mask.MaskedArray
    hs: mask.MaskedArray
    zs: mask.MaskedArray
    zp: mask.MaskedArray
    lnfl: mask.MaskedArray
    cons: mask.MaskedArray
    cl: mask.MaskedArray
    fmc: mask.MaskedArray
    eligible: np.ndarray
    live_absent: np.ndarray
    dead_absent: np.ndarray
    live_active: np.ndarray
    dead_active: np.ndarray


class LadderFuels:
    def __init__(self):
        # Ladder Fuel input variables
        self.multiply_cfl = _LEGACY_LADDER_DEFAULTS['multiply_cfl']
        self.sfc = None
        self.ht_midstry_live = None
        self.ht_midstry_dead = None
        self.cbh_ovrstry = None
        self.cbh_midstry = None
        self.cfl_midstry = None
        self.dead_branch_fl = None
        self.fmc = None

        # Initialize flags
        self.ladder_return_array = False
        self.ladder_inputs_verified = False

        # Initialize Foliar Moisture Content (FMC) variables
        self.ref_array = None  # Reference array for masked calculations
        self.wx_date = None  # Date of weather observation (used for fmc calculation) (YYYYMMDD)
        self.lat = None  # Latitude (decimal degrees)
        self.long = None  # Longitude (decimal degrees)
        self.elevation = None  # Elevation (meters)
        self.latn = None  # Normalized latitude
        self.d0 = None  # Date of minimum foliar moisture content
        self.dj = None  # Julian date
        self.nd = None  # Number of days between Dj and D0

        # Initialize interim Ladder Fuel variables
        self.fsg_live_ladder = None
        self.fsg_dead_ladder = None
        self.fsg = None
        self.sfc_live_ladder = None
        self.sfc_dead_ladder = None
        self.sfc = None
        self.crowning_fsg = None
        self.crowning_sfc_raw = None
        self.crowning_sfc = None

        # ### Ladder Fuel Multiplier
        # This multiplier is used to adjust the live ladder SFC value to equilibriate the vertical heat flux
        # contributions to crown fire initiation between ladder fuel consumption and surface fuel consumption
        # Calculated as M = (4.45 / 3.26)^1.5 = 2.59
        # Refer to Perrakis et al. (202X) for details
        # self.m = 2.59
        # self.m = 3.5
        self.m = _LEGACY_LADDER_DEFAULTS['m']

    def _ladder_arrays(self, eligible=None):
        """Validate measurement types and set their stage grid without input masks."""
        values = {}
        shapes = set()
        for name in _LADDER_MEASUREMENTS:
            value = getattr(self, name)
            if value is not None and not isinstance(value, (int, float, np.number, np.ndarray)):
                raise TypeError(f'{name} must be a real numeric scalar or numpy ndarray')
            values[name] = array = mask.asarray(np.nan if value is None else value)
            if array.dtype.kind not in 'iuf':
                raise TypeError(f'{name} must be a real numeric scalar or numpy ndarray')
            if array.ndim:
                shapes.add(array.shape)
        if eligible is not None:
            shapes.add(eligible.shape)
        shape = np.broadcast_shapes(*shapes)
        if eligible is not None and shape != eligible.shape:
            raise ValueError('Ladder measurements cannot expand the stage grid.')
        self.ladder_return_array = bool(shapes)
        return values, shape or (1,)

    def _prepare_ladder_inputs(self, eligible=None) -> _LadderInputs:
        """Prepare independent operands and preserve the original caller inputs."""
        values, shape = self._ladder_arrays(eligible)

        def measurement(name):
            value = values[name]
            data = np.broadcast_to(np.asarray(value.data, dtype=np.float64), shape)
            missing = np.broadcast_to(mask.getmaskarray(value), shape) | ~np.isfinite(data)
            return mask.array(data, mask=missing, copy=False)

        sfc = measurement('sfc')
        nonburning = (~sfc.mask) & (sfc.data <= 0)
        eligible = ~nonburning if eligible is None else eligible & ~nonburning

        def cohort(name):
            load = measurement(name)
            if getattr(self, name) is None:
                absent = np.ones(shape, dtype=bool)
            else:
                absent = ~load.mask & (load.data == 0)
            active = eligible & ~load.mask & (load.data > 0)
            return mask.array(load.data, mask=~active, copy=False), absent, active

        lnfl, live_absent, live_active = cohort('cfl_midstry')
        cons, dead_absent, dead_active = cohort('dead_branch_fl')
        self.latn = self.nd = None
        if self.fmc is not None:
            fmc = mask.clip(measurement('fmc'), 80.0, 120.0)
            fmc.mask |= ~live_active
        else:
            fmc = self._derive_ladder_fmc(measurement, live_active)

        return _LadderInputs(
            sfc=sfc, fsg=measurement('fsg'), hs=measurement('ht_midstry_live'),
            zs=measurement('cbh_midstry'), zp=measurement('cbh_ovrstry'),
            lnfl=lnfl, cons=cons, cl=measurement('ht_midstry_dead') / 2.0, fmc=fmc,
            eligible=eligible, live_absent=live_absent, dead_absent=dead_absent,
            live_active=live_active, dead_active=dead_active,
        )

    def _derive_ladder_fmc(self, measurement, live_active) -> mask.MaskedArray:
        fmc = mask.array(np.zeros(live_active.shape), mask=True)
        if not np.any(live_active):
            return fmc
        if self.wx_date is None and (self.d0 is None or self.dj is None):
            return fmc

        wx_date = self.wx_date
        if wx_date is not None:
            if not isinstance(wx_date, (int, np.integer, str)):
                raise TypeError('wx_date must be an int or string in YYYYMMDD format')
            date_string = str(wx_date)
            dt.fromisoformat(f'{date_string[:4]}-{date_string[4:6]}-{date_string[6:]}')
            wx_date = int(date_string)

        lat, long, elevation = (measurement(name) for name in ('lat', 'long', 'elevation'))
        d0 = None if self.d0 is None else measurement('d0')
        dj = None if self.dj is None else measurement('dj')
        valid = live_active & ~lat.mask & ~long.mask & ~elevation.mask
        for day in (d0, dj):
            if day is not None:
                valid &= ~day.mask
        if not np.any(valid):
            return fmc

        derived, latn, _, _, nd = calc_fmc(
            lat.data[valid], long.data[valid], elevation.data[valid], wx_date=wx_date,
            d0=None if d0 is None else d0.data[valid],
            dj=None if dj is None else dj.data[valid],
        )
        fmc[valid] = mask.clip(derived, 80.0, 120.0)
        self.latn = mask.array(np.zeros(live_active.shape), mask=True)
        self.nd = mask.array(np.zeros(live_active.shape), mask=True)
        self.latn[valid] = latn
        self.nd[valid] = nd
        return fmc

    def initialize_ladder_fuels(
            self,
            sfc: float | np.ndarray,
            ht_midstry_live: float | np.ndarray | None = None,
            ht_midstry_dead: float | np.ndarray | None = None,
            cbh_ovrstry: float | np.ndarray | None = None,
            cbh_midstry: float | np.ndarray | None = None,
            cfl_midstry: float | np.ndarray | None = None,
            dead_branch_fl: float | np.ndarray | None = None,
            fmc: float | np.ndarray | None = None,
            wx_date: int | str | None = None,
            lat: float | np.ndarray | None = None,
            long: float | np.ndarray | None = None,
            elevation: float | np.ndarray | None = None,
            d0: float | np.ndarray | None = None,
            dj: float | np.ndarray | None = None,
            *,
            fsg: float | np.ndarray | None = None,
    ) -> None:
        """
        Function to initialize LadderFuels class inputs.

        :param sfc: Estimated surface fuel consumption (kg/m2)
        :param ht_midstry_live: Mean height of live midstory trees (saplings) (m)
        :param ht_midstry_dead: Mean height of the dead midstory cohort (saplings) (m)
        :param cbh_ovrstry: Live overstory canopy base height (aka LCBH) (m)
        :param cbh_midstry: Mean live canopy base height of midstory trees (saplings) (m)
        :param cfl_midstry: Midstory canopy fuel load (kg/m2). None disables live saplings.
        :param dead_branch_fl: Estimated biomass of branches (roundwood) <= 1 cm diameter (kg/m2).
            Assumes:  (1) continuity with surface fuels,
                      (2) branches are completely consumed  (<= 1 cm roundwood)
            None disables snags.
        :param fmc: Foliar moisture content of live midstory trees (saplings) (%)
            Finite values are clipped to [80, 120] for the calculation. None requests derivation
            from latitude, longitude, elevation, and the weather date or explicit Julian dates.
        :param wx_date: Date of weather observation (used for fmc calculation) (YYYYMMDD)
        :param lat: Latitude (decimal degrees)
        :param long: Longitude (decimal degrees)
        :param elevation: Elevation (meters)
        :param d0: Date of minimum foliar moisture content
        :param dj: Julian date
        :param fsg: Base stand fuel strata gap (m)
        :return: None
        """
        # Initialize inputs
        self.sfc = sfc
        self.ht_midstry_live = ht_midstry_live
        self.ht_midstry_dead = ht_midstry_dead
        self.cbh_ovrstry = cbh_ovrstry
        self.cbh_midstry = cbh_midstry
        self.cfl_midstry = cfl_midstry
        self.dead_branch_fl = dead_branch_fl
        self.fmc = fmc
        self.wx_date = wx_date
        self.lat = lat
        self.long = long
        self.elevation = elevation
        self.d0 = d0
        self.dj = dj
        self.fsg = fsg

        self.latn = self.nd = None
        self._ladder_arrays()

    def get_ladder_params(self, keys: list) -> dict:
        """
        Function to get MoistureContent parameters as a dictionary.

        :param keys: List of Ladder parameter names to retrieve from the Ladder class object
        :return: Dictionary of parameter names and their values
        """
        params = {}
        for key in keys:
            if hasattr(self, key):
                value = getattr(self, key)
                params[key] = value
        return params

    def set_ladder_params(self, set_dict: dict) -> None:
        """
        Function to set Ladder parameters to specific values.

        :param set_dict: Dictionary of Ladder parameter names and the values to assign to the Ladder class object
        :return: None
        """
        # Iterate through the set dictionary and assign values
        for key, value in set_dict.items():
            if hasattr(self, key):  # Check if the class has the attribute
                if value is None or key == 'wx_date':
                    # None disables a cohort or requests FMC derivation. The
                    # derivation accepts a single calendar date for the grid.
                    setattr(self, key, value)
                elif isinstance(value, np.ndarray):
                    setattr(self, key, mask.array(value, mask=np.isnan(value)))
                else:
                    setattr(self, key, mask.array([value], mask=np.isnan([value])))

    def run_ladder_fuels(self, *, eligible: np.ndarray | None = None) -> None:
        """Set crowning diagnostics conditional on the active ladder cohorts.

        The optional eligibility mask limits the stage to selected cells.
        Base gap, physical consumption, and measured cohort loads remain inputs.
        Non-default legacy multiplier settings warn and have no effect.
        """
        overrides = [
            name for name, default in _LEGACY_LADDER_DEFAULTS.items()
            if np.any(mask.filled(mask.asarray(getattr(self, name)) != default, False))
        ]
        if overrides:
            warnings.warn(
                f'The current ladder calculation ignores deprecated overrides for {", ".join(overrides)}.',
                FutureWarning,
                stacklevel=2,
            )
        inputs = self._prepare_ladder_inputs(eligible)
        _, live_fsg, _, _, live_sfc = calc_live_sapling_contributions(
            inputs.hs, inputs.zs, inputs.zp, inputs.lnfl, inputs.fmc, inputs.sfc,
        )
        dead_fsg, dead_sfc = calc_small_snag_contributions(inputs.cons, inputs.cl, inputs.fsg)

        crowning_fsg = mask.array(np.full(inputs.sfc.shape, np.nan), mask=True)
        base_gap = inputs.eligible & inputs.live_absent
        crowning_fsg[base_gap] = inputs.fsg[base_gap]
        crowning_fsg[inputs.live_active] = live_fsg[inputs.live_active]

        raw_sfc = mask.array(np.full(inputs.sfc.shape, np.nan), mask=True)
        no_ladders = base_gap & inputs.dead_absent
        snags_only = base_gap & ~dead_sfc.mask & ~inputs.sfc.mask
        saplings_only = ~live_sfc.mask & inputs.dead_absent
        raw_sfc[no_ladders] = inputs.sfc[no_ladders]
        raw_sfc[snags_only] = inputs.sfc.data[snags_only] + dead_sfc.data[snags_only]
        raw_sfc[saplings_only] = live_sfc.data[saplings_only]

        # Express the mixed snag contribution in the sapling gap frame.
        # The standalone snag diagnostic above always uses the base stand gap.
        both = (
            ~live_sfc.mask & inputs.dead_active & ~inputs.cl.mask
            & (inputs.cl.data >= 0.5) & (inputs.cl.data <= 15.0)
            & (inputs.cons.data >= 0.1) & (inputs.cons.data <= 10.0)
        )
        zp = inputs.zp.data[both]
        snag_distance = zp - np.minimum(inputs.cl.data[both], zp - 0.5)
        mixed_snag_sfc = _round_r_2(
            np.float_power(live_fsg.data[both] / snag_distance, 1.5)
            * inputs.cons.data[both] * 3.1
        )
        raw_sfc[both] = live_sfc.data[both] + mixed_snag_sfc

        crowning_sfc = raw_sfc.copy()
        with_ladders = snags_only | saplings_only | both
        crowning_sfc[with_ladders] = np.clip(raw_sfc.data[with_ladders], 0.1, 6.0)

        self.fsg_live_ladder = live_fsg
        self.sfc_live_ladder = live_sfc
        self.fsg_dead_ladder = dead_fsg
        self.sfc_dead_ladder = dead_sfc
        self.crowning_fsg = crowning_fsg
        self.crowning_sfc_raw = raw_sfc
        self.crowning_sfc = crowning_sfc

