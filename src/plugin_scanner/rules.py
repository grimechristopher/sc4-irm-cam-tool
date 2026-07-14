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


def natural_stage(purpose: str, tiles: int, capacity: int) -> int:
    """The stage (1-9) whose density ratio best matches this lot's own
    tiles/capacity -- i.e. which stage the lot's current capacity was
    probably intended for, even if its declared Growth Stage says
    otherwise. Used as the anchor point for CAM stage-fix targeting.

    Ties favor the lower stage (strict `<` comparison, first match wins).
    Caller must ensure `purpose` is one of STAGE_VS_DENSITY's keys
    (I-D/I-M/I-HT) -- an out-of-range purpose raises KeyError, matching the
    unguarded-lookup convention `compute_derived_stats` also uses.
    """
    ratios = STAGE_VS_DENSITY[purpose]
    best_stage = 1
    best_diff = None
    for i, ratio in enumerate(ratios):
        stage = i + 1
        implied_capacity = tiles * ratio
        diff = abs(implied_capacity - capacity)
        if best_diff is None or diff < best_diff:
            best_diff = diff
            best_stage = stage
    return best_stage


def cam_target_stage(natural: int) -> int:
    """Target stage for an in-place CAM fix: the top of the lot's natural
    3-stage range `[natural-1, natural, natural+1]`, capped at 9 -- the top
    of STAGE_VS_DENSITY's verified range.

    This mirrors the CAM manual's own convention of deriving a 3-stage-wide
    candidate range from a model's geometry and picking a stage within it
    for a *new* lot -- but applied to an *existing* lot whose current
    stage/capacity already sits at (or near) that range's natural middle.
    Since the point of this fix is to move the lot into CAM's comparatively
    starved stage 4-9 range rather than leave it unchanged, the top of its
    own natural range is the right anchor: the highest stage still
    consistent with the lot's own geometry-implied density, not an
    arbitrary jump past it. See design spec's "CAM stage fix" section for
    the full rationale; this is a considered policy choice, not a
    documented standard.
    """
    return min(natural + 1, 9)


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


def is_growable_industrial_zone(zone_types: set[int] | None) -> bool:
    """True if `zone_types` is a non-empty set containing only real
    growable-industrial-density values (Low/Medium/High Industrial).
    False for ploppable lots (Plopped=15), civic/utility zone types
    (Military/Airport/Seaport/Spaceport/Landfill), missing data (None or an
    empty set -- both treated identically), or any mix that includes a
    non-industrial value -- IRM and CAM growth-stage rules only apply to
    genuinely growable industrial zoning.

    A mixed set (e.g. one real industrial value plus a non-industrial one)
    most plausibly indicates malformed or unusual exemplar data, rather than
    a specific known failure mode -- erring toward not-evaluating rather
    than guessing is the safe default. Note this is NOT what a multi-lot
    folder bundle produces: scanner.py's scan_folder accumulator overwrites
    zone_types per matching entry (`zone_types = new_zone_types`, no union),
    so a folder holding one real industrial lot and one unrelated ploppable
    lot ends up cleanly `{8}` or cleanly `{15}` (whichever file sorts last),
    never a merged `{8, 15}`. A genuinely mixed set can only come from a
    single exemplar whose own ZoneTypes property already lists multiple
    values including a non-industrial one. (The real multi-lot-bundle risk
    is purpose/zone_types cross-contamination -- purpose from one lot's
    Building exemplar paired with zone_types from a different lot's
    LotConfig exemplar in the same folder -- which the ploppable-rejection
    above happens to catch on its own whenever the contaminating lot is
    ploppable, with no "reject mixes" reasoning needed to explain it.)
    """
    if not zone_types:
        return False
    industrial_values = {ZONE_LOW, ZONE_MEDIUM, ZONE_HIGH}
    return zone_types.issubset(industrial_values)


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
