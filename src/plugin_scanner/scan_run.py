"""Orchestrates one scan pass: walk Plugins, hash each found lot, and upsert
new/changed findings into the state store (unchanged hashes are skipped)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .rules import cam_target_stage, irm_violation, is_growable_industrial_zone, natural_stage
from .scanner import LotRecord, scan_folder
from .sc4pac_meta import PackageIndex
from .state import LotFinding, StateStore

_VANILLA_MAX_INDUSTRIAL_STAGE = 3


# NOTE: hashes derived content properties plus the LotConfig's own TGI
# (group/instance), not the raw exemplar bytes. The TGI is embedded in the
# exemplar file itself (read from the DBPF index), so it's stable across a
# folder being renamed/moved/copied -- see
# test_content_hash_stable_across_folder_move, which copies identical
# fixture bytes into two differently-named folders and still expects
# identical hashes. Including it is required, not just defensive: two
# distinct LotConfigs that share one Building (the exact multi-lot-bundle
# shape _evaluate_folder exists to handle, e.g. bonfolk-hosiery's two
# same-stage siblings) can have identical purpose/capacity/growth_stage/
# zone_types/occupant_size -- everything sourced from the shared Building --
# differing only in `tiles`, which is deliberately excluded from this hash
# (see design doc's tiles-vs-content_hash note). Without the TGI, those two
# genuinely different lots would hash identically and collide on
# content_hash's PRIMARY KEY, silently dropping one of the two findings.
def _content_hash(record: LotRecord) -> str:
    payload = json.dumps(
        {
            "purpose": record.purpose,
            "capacity": record.capacity,
            "growth_stage": record.growth_stage,
            "zone_types": sorted(record.zone_types) if record.zone_types else None,
            "occupant_size": record.occupant_size,
            "lot_config_group": record.lot_config_group,
            "lot_config_instance": record.lot_config_instance,
        },
        sort_keys=True,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def _building_key(record: LotRecord) -> tuple:
    return (record.building_file, record.building_group, record.building_instance)


def _is_cam_eligible(record: LotRecord) -> bool:
    return (
        record.purpose in ("I-D", "I-M", "I-HT")
        and record.growth_stage is not None
        and is_growable_industrial_zone(record.zone_types)
        and not record.multi_lot_bundle
    )


def _evaluate_folder(records: list[LotRecord]) -> list[tuple[str, str, dict | None]]:
    """Folder-wide CAM fix decision: find the folder's current-highest growth
    stage among eligible LotConfigs, bump only the ones sitting at that
    stage, leave every other LotConfig untouched -- even one sharing a
    Building with a record that IS being bumped. See the design doc's "Fix
    algorithm" section for the full reasoning, including why grouping by
    Building first (an earlier, incorrect draft) would have wrongly dragged
    a lower-stage sibling up with its bumped group-mate.
    """
    eligible = [r for r in records if _is_cam_eligible(r)]
    top_stage = max((r.growth_stage for r in eligible), default=None)
    can_extend = top_stage is not None and top_stage <= _VANILLA_MAX_INDUSTRIAL_STAGE

    # For each Building that has at least one record being bumped, the
    # largest tiles among only ITS bumped siblings -- the reference used to
    # recompute that Building's one shared Capacity Satisfied value.
    bumped_reference_tiles: dict[tuple, int] = {}
    if can_extend:
        for r in eligible:
            if r.growth_stage == top_stage and r.tiles:
                key = _building_key(r)
                bumped_reference_tiles[key] = max(bumped_reference_tiles.get(key, 0), r.tiles)

    results: list[tuple[str, str, dict | None]] = []
    for record in records:
        irm_status = "not_applicable"
        cam_status = "not_applicable"
        proposed_fix: dict = {}

        if record.purpose in ("I-D", "I-HT") and is_growable_industrial_zone(record.zone_types):
            if irm_violation(record.purpose, record.zone_types):
                irm_status = "violation"
                required = {"I-D": 8, "I-HT": 9}[record.purpose]
                proposed_fix["zone_types"] = [required]
            else:
                irm_status = "ok"

        if _is_cam_eligible(record):
            if can_extend and record.growth_stage == top_stage:
                cam_status = "candidate"
                key = _building_key(record)
                reference_tiles = bumped_reference_tiles.get(key, record.tiles)
                if reference_tiles and record.capacity is not None:
                    stage = natural_stage(record.purpose, reference_tiles, record.capacity)
                    proposed_fix["growth_stage"] = cam_target_stage(stage)
            else:
                cam_status = "ok"

        results.append((irm_status, cam_status, proposed_fix or None))

    return results


def run_scan(plugins_root: Path, store: StateStore, package_index: PackageIndex | None) -> None:
    for folder in sorted(plugins_root.rglob("*.sc4pac")):
        if not folder.is_dir():
            continue
        records = scan_folder(folder)
        if not records:
            continue

        evaluations = _evaluate_folder(records)
        package_name = package_index.package_for_path(str(folder)) if package_index else None

        for record, (irm_status, cam_status, proposed_fix) in zip(records, evaluations):
            content_hash = _content_hash(record)
            zone_types_str = ",".join(map(str, sorted(record.zone_types))) if record.zone_types else None
            already_seen = store.has_seen(content_hash)

            store.upsert(
                LotFinding(
                    content_hash=content_hash,
                    file_path=str(record.folder),
                    package_name=package_name,
                    lot_name=None,
                    purpose_type=record.purpose,
                    tiles=record.tiles,
                    current_stage=record.growth_stage,
                    current_capacity=record.capacity,
                    current_zone_types=zone_types_str,
                    irm_status=None if already_seen else irm_status,
                    cam_status=None if already_seen else cam_status,
                    proposed_fix=None if already_seen else (json.dumps(proposed_fix) if proposed_fix else None),
                    multi_lot_bundle=int(record.multi_lot_bundle),
                    lot_config_file=str(record.lot_config_file),
                    lot_config_group=record.lot_config_group,
                    lot_config_instance=record.lot_config_instance,
                    building_file=str(record.building_file) if record.building_file else None,
                    building_group=record.building_group,
                    building_instance=record.building_instance,
                )
            )
