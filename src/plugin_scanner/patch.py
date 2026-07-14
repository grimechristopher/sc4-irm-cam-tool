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
    path = Path(file_path)
    if path.is_file():
        candidates = [path]
    else:
        # file_path may be a package folder; search ALL .sc4lot files in it
        # (not just the alphabetically-first one) for the one containing a
        # LotConfigurations exemplar -- same class of bug as
        # _find_building_exemplar, since a folder can hold more than one
        # .SC4Lot file (e.g. alternate lot configs).
        candidates = [c for c in sorted(path.rglob("*")) if c.suffix.lower() == ".sc4lot"]
    for candidate in candidates:
        try:
            data = candidate.read_bytes()
            for entry in read_index(data):
                if entry.type != EXEMPLAR_TYPE:
                    continue
                props = read_exemplar(data, entry)
                if props and PROP_ZONE_TYPES in props:
                    return data, entry, props
        except (ValueError, OSError, IndexError):
            # Malformed/corrupt candidate file -- skip it and keep looking,
            # same as "no match in this file" (matches scanner.py's
            # scan_folder convention for exactly this situation).
            continue
    return None, None, None


def _find_building_exemplar(file_path: Path):
    path = Path(file_path)
    if path.is_file():
        candidates = [path]
    else:
        # file_path may be a package folder containing several .sc4desc
        # files (alternate building states, prop models, etc.) -- only one
        # of which is the actual Building exemplar with a Purpose property.
        # Search ALL of them rather than giving up after the first.
        candidates = [c for c in sorted(path.rglob("*")) if c.suffix.lower() == ".sc4desc"]
    for candidate in candidates:
        try:
            data = candidate.read_bytes()
            for entry in read_index(data):
                if entry.type != EXEMPLAR_TYPE:
                    continue
                props = read_exemplar(data, entry)
                if props and PROP_PURPOSE in props:
                    return data, entry, props
        except (ValueError, OSError, IndexError):
            # Malformed/corrupt candidate file -- skip it and keep looking,
            # same as "no match in this file" (matches scanner.py's
            # scan_folder convention for exactly this situation).
            continue
    return None, None, None


def _build_finalized_entry(entry, props, original_props, touched_ids):
    """Fill in unnamed properties, serialize, re-parse, run the
    only-touched-properties-changed safety check, and return the entry
    tuple if it passes (None otherwise). Shared by every fix kind so they
    can't drift on the safety check itself. Callers decide whether/when to
    append the result to the patch's entry list, which lets a caller hold
    multiple candidate entries and apply them atomically as a group (see
    `build_patch`'s handling of combined zone_types+growth_stage fixes and
    the two halves of a growth_stage fix).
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
    produce two conflicting override entries for the same instance (Bug 1).

    Returns the entry tuple, or None if the exemplar can't be found or the
    change fails its safety check.
    """
    _data, entry, props = _find_lotconfig_exemplar(Path(finding.file_path))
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
    override for a growth_stage fix, without appending it anywhere. Returns
    None if the Building exemplar can't be found or the change fails its
    safety check, so the caller can enforce atomicity with the
    LotConfigurations half (Bug 2).
    """
    _bldg_data, bldg_entry, bldg_props = _find_building_exemplar(Path(finding.file_path))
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


def build_patch(findings: list[LotFinding]) -> tuple[bytes, list[str]]:
    entries: list[tuple[int, int, int, bytes]] = []
    skipped_content_hashes: list[str] = []

    for finding in findings:
        if finding.decision != "approved" or not finding.proposed_fix:
            continue
        if finding.multi_lot_bundle:
            # A multi_lot_bundle finding's diagnosis may not correspond to
            # the same lot the fix would actually be applied to (a known,
            # documented ambiguity from scan_folder's last-write-wins
            # accumulation across multiple lots in one folder). Refuse to
            # act on it even if it was approved by mistake.
            skipped_content_hashes.append(finding.content_hash)
            continue
        fix = json.loads(finding.proposed_fix)

        has_zone_types = "zone_types" in fix
        has_growth_stage = "growth_stage" in fix

        if not has_zone_types and not has_growth_stage:
            skipped_content_hashes.append(finding.content_hash)
            continue

        entries_before = len(entries)

        # Atomicity (Bug 2): the growth_stage fix's Building-exemplar half
        # (Capacity Satisfied + derived stats) must succeed before its
        # LotConfigurations-exemplar half (Growth Stage) is applied. Compute
        # the Building half first, without appending it anywhere yet.
        growth_stage_building_entry = None
        if has_growth_stage:
            growth_stage_building_entry = _build_growth_stage_building_entry(
                finding, fix["growth_stage"]
            )

        # Only fold growth_stage into the LotConfigurations write if its
        # Building half succeeded; a standalone zone_types fix on the same
        # finding is independent and still applies even if growth_stage
        # can't be applied atomically.
        apply_growth_stage_on_lotconfig = has_growth_stage and growth_stage_building_entry is not None
        lotconfig_fix: dict = {}
        if has_zone_types:
            lotconfig_fix["zone_types"] = fix["zone_types"]
        if apply_growth_stage_on_lotconfig:
            lotconfig_fix["growth_stage"] = fix["growth_stage"]

        if lotconfig_fix:
            lotconfig_entry = _build_lotconfig_entry(finding, lotconfig_fix)
            # If lotconfig_entry is None, the LotConfigurations half didn't
            # succeed (exemplar not found or safety check failed) -- if it
            # included the growth_stage change, Bug 2 atomicity means the
            # Building half must not be written either (handled below by
            # simply not appending it). Nothing else to salvage. If it's
            # not None, both halves (when applicable) are written together.
            if lotconfig_entry is not None:
                entries.append(lotconfig_entry)
                if apply_growth_stage_on_lotconfig:
                    entries.append(growth_stage_building_entry)
        # else: growth_stage was requested but its Building half failed, and
        # there's no zone_types fix to fall back to -- nothing to write.

        if len(entries) == entries_before:
            skipped_content_hashes.append(finding.content_hash)

    return write_dbpf(entries), skipped_content_hashes
