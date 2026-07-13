"""IRM zone-density rule and CAM stage/stat-block formulas.

STAGE_VS_DENSITY ratios and the pollution/power/water/value/bulldoze/
construction-time/fire-stage formulas are sourced from SC4PIM-X's lot
generation ruleset (a reference the user provided), independently
re-implemented here (see design spec for the licensing rationale). Every
number below was cross-checked against Astra Zeneca Laboratory's real,
installed stat block and matched exactly.
"""
from __future__ import annotations

import math

from .constants import ZONE_HIGH, ZONE_LOW, ZONE_MEDIUM

# Jobs-per-tile ratio for growth stages 1-9, indexed [stage - 1].
STAGE_VS_DENSITY = {
    "I-D": [5, 8.1, 12.7, 19.2, 28.1, 39.6, 53.9, 70.9, 90],
    "I-M": [6.3, 10.2, 15.9, 24, 35.1, 49.5, 67.4, 88.6, 112.5],
    "I-HT": [7.5, 12.2, 19.1, 28.9, 42.1, 59.4, 80.9, 106, 135],
}

# Per-purpose constants for the derived stat-block formulas.
_PURPOSE_FACTORS = {
    "I-D": dict(worth_k=3.299998, building_value_factor=7.4, air=0.1, water=0.06,
                garbage=0.012, power=0.3, water_consumed=0.85),
    "I-M": dict(worth_k=3.599997, building_value_factor=7.63, air=0.06, water=0.04,
                garbage=0.01, power=0.06, water_consumed=0.9),
    "I-HT": dict(worth_k=3.900000, building_value_factor=7.86, air=0.025, water=0.01,
                 garbage=0.008, power=0.18, water_consumed=0.17),
}

_IRM_REQUIRED_ZONE = {"I-D": {ZONE_MEDIUM}, "I-HT": {ZONE_HIGH}}


def irm_violation(purpose: str, zone_types: set[int]) -> bool:
    """True if `zone_types` doesn't match IRM's required bucket for `purpose`.

    I-M is never flagged: IRM permits it at either Medium or High density,
    a stylistic choice made by the lot's original author that can't be
    verified mechanically (see design spec's "Known limitation").
    """
    required = _IRM_REQUIRED_ZONE.get(purpose)
    if required is None:
        return False
    return zone_types != required


def biased_bc(capacity: int) -> int:
    return round(min(500, capacity) * max(1, math.sqrt(capacity / 500)))


def compute_derived_stats(purpose: str, capacity: int, width: float, height: float, depth: float) -> dict:
    """Recompute the capacity-dependent and geometry-dependent stat block.

    Capacity-dependent (via BiasedBC): pollution_air/water/garbage,
    power_consumed, water_consumed, building_value.
    Geometry-dependent only (unchanged if the model/Occupant Size is
    unchanged, e.g. when adding a CAM stage sibling of an existing lot):
    worth, bulldoze_cost, construction_time, max_fire_stage.
    """
    f = _PURPOSE_FACTORS[purpose]
    bbc = biased_bc(capacity)

    volume = width * height * depth
    calculated_elevation = max(height, volume / (width * depth))
    worth = int(30.0 + 10.0 / 3.0 * calculated_elevation * f["worth_k"])

    if volume < 619:
        max_fire_stage = 1
    elif volume < 3068:
        max_fire_stage = 2
    elif volume < 18869:
        max_fire_stage = 3
    elif volume < 326987:
        max_fire_stage = 4
    else:
        max_fire_stage = 5

    return {
        "pollution_air": max(1, int(bbc * f["air"])),
        "pollution_water": max(1, int(bbc * f["water"])),
        "pollution_garbage": max(4, int(bbc * f["garbage"])),
        "power_consumed": int(1 + bbc * f["power"]),
        "water_consumed": int(0 + bbc * f["water_consumed"]),
        "building_value": int(bbc * f["building_value_factor"]),
        "worth": worth,
        "bulldoze_cost": worth,
        "construction_time": int(worth / 10),
        "max_fire_stage": max_fire_stage,
    }
