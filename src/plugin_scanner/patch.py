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
recognized key in proposed_fix are skipped rather than guessed at.

Findings are located by the exact (file, group, instance) recorded in the
database at scan time (see scanner.py's correlation logic) rather than by
searching a folder -- this removes the ambiguity risk a folder search would
reintroduce whenever more than one candidate file exists.

Multiple approved findings can share one Building exemplar (e.g. two
footprint variants of the same lot, both needing a growth_stage fix): they
must produce exactly ONE Building override between them, not one per
finding, or the patch would contain duplicate, conflicting entries for the
same instance. See `build_patch`'s grouping step below.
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
    for pid in new_props:
        if pid not in original_props and pid not in touched_ids:
            return False
    return True


def _read_exemplar_at(file: str | Path | None, group: int | None, instance: int | None):
    """Open `file` and return the exact exemplar entry at (group, instance),
    or (None, None, None) if any of the three is missing, the file can't be
    read, or no entry matches -- never searches or guesses.
    """
    if file is None or group is None or instance is None:
        return None, None, None
    try:
        data = Path(file).read_bytes()
        for entry in read_index(data):
            if entry.type == EXEMPLAR_TYPE and entry.group == group and entry.instance == instance:
                props = read_exemplar(data, entry)
                if props:
                    return data, entry, props
    except (ValueError, OSError, IndexError):
        pass
    return None, None, None


def _build_finalized_entry(entry, props, original_props, touched_ids):
    """Fill in unnamed properties, serialize, re-parse, run the
    only-touched-properties-changed safety check, and return the entry
    tuple if it passes (None otherwise). Shared by every fix kind so they
    can't drift on the safety check itself.
    """
    for pid, prop in props.items():
        if prop.name is None:
            prop.name = f"Property_0x{pid:08x}"

    payload = serialize_text(props)

    reparsed = parse_text(payload)
    if not _verify_only_touched_properties_changed(original_props, reparsed, touched_ids):
        return None

    return (entry.type, entry.group, entry.instance, payload)


def _build_lotconfig_entry(finding: LotFinding, fix: dict):
    """Build the LotConfigurations override for whichever of {Zone Types,
    Growth Stage} are present in `fix`, as a SINGLE combined entry, so a
    finding that needs both an IRM zone fix and a CAM stage fix doesn't
    produce two conflicting override entries for the same instance.

    Returns the entry tuple, or None if the exemplar can't be found or the
    change fails its safety check.
    """
    _data, entry, props = _read_exemplar_at(
        finding.lot_config_file, finding.lot_config_group, finding.lot_config_instance
    )
    if entry is None:
        return None

    original_props = copy.deepcopy(props)
    touched_ids: set[int] = set()

    if "zone_types" in fix:
        new_zone_types = fix["zone_types"]
        props[PROP_ZONE_TYPES] = Property(
            id=PROP_ZONE_TYPES, name="LotConfigPropertyZoneTypes",
            type="Uint8", values=new_zone_types, is_array=True,
        )
        if PROP_WEALTH_TYPES in props:
            props[PROP_WEALTH_TYPES].values = [props[PROP_WEALTH_TYPES].values[0]] * len(new_zone_types)
        if PROP_PURPOSE_TYPES in props:
            props[PROP_PURPOSE_TYPES].values = [props[PROP_PURPOSE_TYPES].values[0]] * len(new_zone_types)
        touched_ids |= _ZONE_TYPES_TOUCHED_PROPERTY_IDS

    if "growth_stage" in fix:
        target_stage = fix["growth_stage"]
        props[PROP_GROWTH_STAGE] = Property(
            id=PROP_GROWTH_STAGE, name="Growth Stage",
            type="Uint8", values=[target_stage], is_array=False,
        )
        touched_ids |= _GROWTH_STAGE_LOT_TOUCHED_PROPERTY_IDS

    return _build_finalized_entry(entry, props, original_props, touched_ids)


def _build_growth_stage_building_entry(finding: LotFinding, target_stage: int):
    """Compute the Building exemplar's Capacity Satisfied + derived-stats
    override for a growth_stage fix, using `finding`'s own tiles/purpose as
    the reference (callers pick which finding among a group of Building-
    sharing siblings to pass in here -- see `build_patch`). Returns None if
    the Building exemplar can't be found or the change fails its safety
    check.
    """
    _bldg_data, bldg_entry, bldg_props = _read_exemplar_at(
        finding.building_file, finding.building_group, finding.building_instance
    )
    if bldg_entry is None or PROP_OCCUPANT_SIZE not in bldg_props or PROP_CAPACITY_SATISFIED not in bldg_props:
        return None

    tiles = finding.tiles
    purpose = finding.purpose_type
    if tiles is None or purpose not in STAGE_VS_DENSITY:
        return None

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
    return _build_finalized_entry(
        bldg_entry, bldg_props, original_bldg_props, _GROWTH_STAGE_BUILDING_TOUCHED_PROPERTY_IDS
    )


def _building_key(finding: LotFinding) -> tuple:
    return (finding.building_file, finding.building_group, finding.building_instance)


def build_patch(findings: list[LotFinding]) -> tuple[bytes, list[str]]:
    entries: list[tuple[int, int, int, bytes]] = []
    skipped_content_hashes: list[str] = []

    eligible: list[tuple[LotFinding, dict]] = []
    for finding in findings:
        if finding.decision != "approved":
            continue
        if not finding.proposed_fix:
            skipped_content_hashes.append(finding.content_hash)
            continue
        if finding.multi_lot_bundle:
            skipped_content_hashes.append(finding.content_hash)
            continue
        fix = json.loads(finding.proposed_fix)
        if "zone_types" not in fix and "growth_stage" not in fix:
            skipped_content_hashes.append(finding.content_hash)
            continue
        eligible.append((finding, fix))

    # Findings sharing one Building exemplar (Category A footprint-variant
    # siblings) must get exactly ONE Building override between them: compute
    # it once, from whichever sibling has the largest tiles, keyed by the
    # Building's own (file, group, instance). The (finding, fix) pair is
    # carried together so the target stage used for the Building's capacity
    # always comes from the SAME finding chosen as the tiles/purpose
    # reference -- a separately-populated target-stage dict would silently
    # decouple the two if a future finding set ever had siblings disagreeing
    # on growth_stage.
    siblings_by_building: dict[tuple, list[tuple[LotFinding, dict]]] = {}
    for finding, fix in eligible:
        if "growth_stage" in fix:
            key = _building_key(finding)
            siblings_by_building.setdefault(key, []).append((finding, fix))

    building_entry_by_key: dict[tuple, tuple | None] = {}
    for key, siblings in siblings_by_building.items():
        reference_finding, reference_fix = max(siblings, key=lambda pair: pair[0].tiles or 0)
        building_entry_by_key[key] = _build_growth_stage_building_entry(
            reference_finding, reference_fix["growth_stage"]
        )

    building_key_written: set[tuple] = set()
    for finding, fix in eligible:
        has_zone_types = "zone_types" in fix
        has_growth_stage = "growth_stage" in fix
        entries_before = len(entries)

        key = _building_key(finding) if has_growth_stage else None
        apply_growth_stage_on_lotconfig = has_growth_stage and building_entry_by_key.get(key) is not None

        lotconfig_fix: dict = {}
        if has_zone_types:
            lotconfig_fix["zone_types"] = fix["zone_types"]
        if apply_growth_stage_on_lotconfig:
            lotconfig_fix["growth_stage"] = fix["growth_stage"]

        if lotconfig_fix:
            lotconfig_entry = _build_lotconfig_entry(finding, lotconfig_fix)
            if lotconfig_entry is not None:
                entries.append(lotconfig_entry)
                if apply_growth_stage_on_lotconfig:
                    building_key_written.add(key)

        if len(entries) == entries_before:
            skipped_content_hashes.append(finding.content_hash)

    for key in building_key_written:
        entries.append(building_entry_by_key[key])

    return write_dbpf(entries), skipped_content_hashes
