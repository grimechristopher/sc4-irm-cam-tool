"""Build the single override .dat from approved findings.

Two kinds of in-place fixes are handled, each producing a same-instance
override exemplar with every property copied from the original except the
ones intentionally touched:

- IRM zone-type fixes (`proposed_fix["zone_types"]`): patches the
  LotConfigurations exemplar's Zone Types (and, if present, the paired
  Wealth/Purpose Types arrays, kept the same length as Zone Types for
  consistency).
- CAM growth-stage fixes (`proposed_fix["growth_stage"]`): patches Growth
  Stage on the LotConfigurations exemplar *and* Capacity Satisfied plus the
  capacity-derived stat block (pollution, power/water consumed, building
  value) on the Building exemplar, since those two properties live on
  different exemplars in different files.

A finding may carry either fix, both, or neither; findings with no
recognized key in proposed_fix are skipped rather than guessed at. CAM
sibling-lot generation (creating new stage-appropriate lots rather than
mutating existing ones) is separate, follow-up work.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .constants import (
    PROP_BUILDING_VALUE,
    PROP_CAPACITY_SATISFIED,
    PROP_GROWTH_STAGE,
    PROP_OCCUPANT_SIZE,
    PROP_POLLUTION_AT_CENTER,
    PROP_POWER_CONSUMED,
    PROP_PURPOSE,
    PROP_PURPOSE_TYPES,
    PROP_WATER_CONSUMED,
    PROP_WEALTH_TYPES,
    PROP_ZONE_TYPES,
)
from .dbpf.container import EXEMPLAR_TYPE, read_index
from .dbpf.container import write_dbpf
from .dbpf.entry_reader import read_exemplar
from .dbpf.exemplar import Property, parse_text, serialize_text
from .rules import STAGE_VS_DENSITY, compute_derived_stats
from .state import LotFinding

_ZONE_TYPES_TOUCHED_PROPERTY_IDS = {PROP_ZONE_TYPES, PROP_WEALTH_TYPES, PROP_PURPOSE_TYPES}
_GROWTH_STAGE_LOT_TOUCHED_PROPERTY_IDS = {PROP_GROWTH_STAGE}
_GROWTH_STAGE_BUILDING_TOUCHED_PROPERTY_IDS = {
    PROP_CAPACITY_SATISFIED,
    PROP_POLLUTION_AT_CENTER,
    PROP_POWER_CONSUMED,
    PROP_WATER_CONSUMED,
    PROP_BUILDING_VALUE,
}


def _verify_only_touched_properties_changed(original_props, new_props, touched_ids) -> bool:
    """Diff a generated property set against the parsed original.

    Per the design spec's "Fix mechanics" section: before writing, assert
    only the intentionally-touched fields differ from the original. Returns
    False on any unexpected addition, removal, or mutation so the caller can
    skip writing a mismatched override rather than aborting the whole patch.
    """
    for pid, original_prop in original_props.items():
        if pid in touched_ids:
            continue
        new_prop = new_props.get(pid)
        if new_prop is None or new_prop.values != original_prop.values:
            return False
    # also make sure nothing was dropped that wasn't touched
    for pid in new_props:
        if pid not in original_props and pid not in touched_ids:
            return False
    return True


def _find_lotconfig_exemplar(file_path: Path):
    data = Path(file_path).read_bytes() if Path(file_path).is_file() else None
    if data is None:
        # file_path may be a package folder; search it for the LotConfigurations file
        for candidate in sorted(Path(file_path).rglob("*")):
            if candidate.suffix.lower() not in (".sc4lot",):
                continue
            data = candidate.read_bytes()
            break
    if data is None:
        return None, None, None
    for entry in read_index(data):
        if entry.type != EXEMPLAR_TYPE:
            continue
        props = read_exemplar(data, entry)
        if props and PROP_ZONE_TYPES in props:
            return data, entry, props
    return None, None, None


def _find_building_exemplar(file_path: Path):
    data = Path(file_path).read_bytes() if Path(file_path).is_file() else None
    if data is None:
        # file_path may be a package folder; search it for the Building file
        for candidate in sorted(Path(file_path).rglob("*")):
            if candidate.suffix.lower() != ".sc4desc":
                continue
            data = candidate.read_bytes()
            break
    if data is None:
        return None, None, None
    for entry in read_index(data):
        if entry.type != EXEMPLAR_TYPE:
            continue
        props = read_exemplar(data, entry)
        if props and PROP_PURPOSE in props:
            return data, entry, props
    return None, None, None


def _finalize_and_append(entry, props, original_props, touched_ids, entries: list) -> None:
    """Fill in unnamed properties, serialize, re-parse, run the
    only-touched-properties-changed safety check, and append to `entries` if
    it passes. Shared by every fix kind so they can't drift on the safety
    check itself.
    """
    for pid, prop in props.items():
        if prop.name is None:
            prop.name = f"Property_0x{pid:08x}"

    payload = serialize_text(props)

    reparsed = parse_text(payload)
    if not _verify_only_touched_properties_changed(original_props, reparsed, touched_ids):
        return

    entries.append((entry.type, entry.group, entry.instance, payload))


def _apply_zone_types_fix(finding: LotFinding, fix: dict, entries: list) -> None:
    _data, entry, props = _find_lotconfig_exemplar(Path(finding.file_path))
    if entry is None:
        return

    original_props = copy.deepcopy(props)

    new_zone_types = fix["zone_types"]
    props[PROP_ZONE_TYPES] = Property(
        id=PROP_ZONE_TYPES, name="LotConfigPropertyZoneTypes",
        type="Uint8", values=new_zone_types, is_array=True,
    )
    if PROP_WEALTH_TYPES in props:
        props[PROP_WEALTH_TYPES].values = [props[PROP_WEALTH_TYPES].values[0]] * len(new_zone_types)
    if PROP_PURPOSE_TYPES in props:
        props[PROP_PURPOSE_TYPES].values = [props[PROP_PURPOSE_TYPES].values[0]] * len(new_zone_types)

    _finalize_and_append(entry, props, original_props, _ZONE_TYPES_TOUCHED_PROPERTY_IDS, entries)


def _apply_growth_stage_fix(finding: LotFinding, fix: dict, entries: list) -> None:
    target_stage = fix["growth_stage"]

    # 1. LotConfigurations exemplar: Growth Stage.
    _lot_data, lot_entry, lot_props = _find_lotconfig_exemplar(Path(finding.file_path))
    if lot_entry is not None:
        original_lot_props = copy.deepcopy(lot_props)
        lot_props[PROP_GROWTH_STAGE] = Property(
            id=PROP_GROWTH_STAGE, name="Growth Stage",
            type="Uint8", values=[target_stage], is_array=False,
        )
        _finalize_and_append(
            lot_entry, lot_props, original_lot_props, _GROWTH_STAGE_LOT_TOUCHED_PROPERTY_IDS, entries
        )

    # 2. Building exemplar: Capacity Satisfied + capacity-dependent stats.
    _bldg_data, bldg_entry, bldg_props = _find_building_exemplar(Path(finding.file_path))
    if bldg_entry is None or PROP_OCCUPANT_SIZE not in bldg_props or PROP_CAPACITY_SATISFIED not in bldg_props:
        return

    tiles = finding.tiles
    purpose = finding.purpose_type
    if tiles is None or purpose not in STAGE_VS_DENSITY:
        return

    original_bldg_props = copy.deepcopy(bldg_props)

    ratio = STAGE_VS_DENSITY[purpose][target_stage - 1]
    new_capacity = round(tiles * ratio)

    width, height, depth = bldg_props[PROP_OCCUPANT_SIZE].values
    stats = compute_derived_stats(purpose, new_capacity, width, height, depth)

    demand_id = bldg_props[PROP_CAPACITY_SATISFIED].values[0]
    bldg_props[PROP_CAPACITY_SATISFIED] = Property(
        id=PROP_CAPACITY_SATISFIED, name="Capacity Satisfied",
        type="Uint32", values=[demand_id, new_capacity], is_array=True,
    )
    bldg_props[PROP_POLLUTION_AT_CENTER].values = [
        stats["pollution_air"], stats["pollution_water"], stats["pollution_garbage"], 0,
    ]
    bldg_props[PROP_POWER_CONSUMED] = Property(
        id=PROP_POWER_CONSUMED, name="Power Consumed",
        type="Uint32", values=[stats["power_consumed"]], is_array=False,
    )
    bldg_props[PROP_WATER_CONSUMED] = Property(
        id=PROP_WATER_CONSUMED, name="Water Consumed",
        type="Uint32", values=[stats["water_consumed"]], is_array=False,
    )
    bldg_props[PROP_BUILDING_VALUE] = Property(
        id=PROP_BUILDING_VALUE, name="Building value",
        type="Sint64", values=[stats["building_value"]], is_array=False,
    )
    _finalize_and_append(
        bldg_entry, bldg_props, original_bldg_props, _GROWTH_STAGE_BUILDING_TOUCHED_PROPERTY_IDS, entries
    )


def build_patch(findings: list[LotFinding]) -> bytes:
    entries: list[tuple[int, int, int, bytes]] = []

    for finding in findings:
        if finding.decision != "approved" or not finding.proposed_fix:
            continue
        fix = json.loads(finding.proposed_fix)

        if "zone_types" in fix:
            _apply_zone_types_fix(finding, fix, entries)

        if "growth_stage" in fix:
            _apply_growth_stage_fix(finding, fix, entries)

    return write_dbpf(entries)
