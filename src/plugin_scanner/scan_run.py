"""Orchestrates one scan pass: walk Plugins, hash each found lot, and upsert
new/changed findings into the state store (unchanged hashes are skipped)."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from .rules import cam_target_stage, irm_violation, is_growable_industrial_zone, natural_stage
from .scanner import LotRecord, scan_folder
from .sc4pac_meta import PackageIndex
from .state import LotFinding, StateStore

_VANILLA_MAX_INDUSTRIAL_STAGE = 3


# NOTE: hashes derived content properties, not the raw exemplar TGI + bytes.
# This is a known trade-off: two genuinely different lots with identical
# stats in different folders would collide. A full fix would need
# scanner.py's LotRecord to carry TGI/raw exemplar bytes; deferred for now.
#
# This exact formula (and no other field) MUST stay stable for any record
# that doesn't collide with a sibling in the same scan pass: it's already
# live in every user's real state.sqlite, including rows with
# decision='approved' whose fix has already been written to their Plugins
# folder. Changing it here would silently orphan those rows on next scan --
# see test_content_hash_matches_the_real_already_stored_value_for_astra_zeneca,
# which locks in the exact hash already stored for a real approved finding.
# The disambiguation needed for genuine same-Building siblings (identical
# purpose/capacity/growth_stage/zone_types/occupant_size, differing only in
# `tiles`, which is deliberately excluded here) lives in
# _disambiguated_content_hash below, applied only when run_scan detects an
# actual collision within one folder's own records -- never unconditionally.
def _content_hash(record: LotRecord) -> str:
    payload = json.dumps(
        {
            "purpose": record.purpose,
            "capacity": record.capacity,
            "growth_stage": record.growth_stage,
            "zone_types": sorted(record.zone_types) if record.zone_types else None,
            "occupant_size": record.occupant_size,
        },
        sort_keys=True,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def _disambiguated_content_hash(record: LotRecord) -> str:
    """Only used when _content_hash collides with a sibling within the same
    scan pass (e.g. two LotConfigs sharing one Building, differing only in
    tiles, which _content_hash deliberately excludes). Folds in the
    LotConfig's own TGI -- stable across folder moves since it's embedded in
    the exemplar file's own bytes, not derived from the path -- to break the
    tie. Never used for a record that doesn't collide, so it can't disturb
    any already-stored hash for a lot that was never ambiguous.
    """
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

        base_hashes = [_content_hash(r) for r in records]
        collision_counts = Counter(base_hashes)
        content_hashes = [
            base_hash if collision_counts[base_hash] == 1 else _disambiguated_content_hash(record)
            for record, base_hash in zip(records, base_hashes)
        ]

        for record, content_hash, (irm_status, cam_status, proposed_fix) in zip(records, content_hashes, evaluations):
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
