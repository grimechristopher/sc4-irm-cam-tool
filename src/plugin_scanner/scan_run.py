"""Orchestrates one scan pass: walk Plugins, identify each found lot by its
own TGI, and upsert findings into the state store. `StateStore.upsert`
itself decides whether a lot's diagnosis needs updating (its
`content_fingerprint` changed since last scan) or should be left alone
(unchanged) -- this module always computes and passes the current, real
diagnosis, and trusts state.py to apply it correctly either way.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .rules import cam_target_stage, irm_violation, is_growable_industrial_zone, natural_stage
from .scanner import LotRecord, scan_folder
from .sc4pac_meta import PackageIndex
from .state import LotFinding, StateStore, lot_tgi_for

_VANILLA_MAX_INDUSTRIAL_STAGE = 3

# Packages that ARE the IRM mod's own content, not third-party lots that
# need preparing for IRM -- never evaluated for IRM/CAM fixes, regardless
# of what the normal rules would otherwise find. Confirmed by hand as IRM's
# own packages (memo:industrial-revolution-mod's core .dat and both
# t-wrecks addon-set packages), not an assumption.
_IRM_OWN_PACKAGES = {
    "memo:industrial-revolution-mod",
    "t-wrecks:industrial-revolution-mod-addon-set-i-d",
    "t-wrecks:industrial-revolution-mod-addon-set-i-m",
}


def _content_fingerprint(record: LotRecord) -> str:
    """Detects when a known TGI's diagnosed content has changed since last
    scan (see state.py's `upsert`, which compares this against what's
    stored to decide whether to reset a lot's decision/diagnosis). No
    longer the identity itself -- that's `lot_tgi` now.

    Deliberately excludes `tiles`. Known limitation: `_evaluate_folder`'s
    CAM fix for a record can depend on a same-Building sibling's `tiles`
    (`bumped_reference_tiles`), so a footprint-only change -- this record's
    own, or a sibling's -- won't register as "changed" here and won't reset
    an existing decision, even though it could change the correct target
    stage. `tiles` itself is still refreshed unconditionally on every scan
    (state.py's `upsert` always writes it), so the *displayed* value stays
    current; only the decision-reset trigger is unaffected by a
    tiles-only change.
    """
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
    Building with a record that IS being bumped.
    """
    eligible = [r for r in records if _is_cam_eligible(r)]
    top_stage = max((r.growth_stage for r in eligible), default=None)
    can_extend = top_stage is not None and top_stage <= _VANILLA_MAX_INDUSTRIAL_STAGE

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

        package_name = package_index.package_for_path(str(folder)) if package_index else None
        if package_name in _IRM_OWN_PACKAGES:
            evaluations = [("not_applicable", "not_applicable", None) for _ in records]
        else:
            evaluations = _evaluate_folder(records)

        for record, (irm_status, cam_status, proposed_fix) in zip(records, evaluations):
            lot_tgi = lot_tgi_for(record.lot_config_group, record.lot_config_instance)
            zone_types_str = ",".join(map(str, sorted(record.zone_types))) if record.zone_types else None

            store.upsert(
                LotFinding(
                    lot_tgi=lot_tgi,
                    content_fingerprint=_content_fingerprint(record),
                    file_path=str(record.folder),
                    package_name=package_name,
                    lot_name=None,
                    purpose_type=record.purpose,
                    tiles=record.tiles,
                    current_stage=record.growth_stage,
                    current_capacity=record.capacity,
                    current_zone_types=zone_types_str,
                    irm_status=irm_status,
                    cam_status=cam_status,
                    proposed_fix=json.dumps(proposed_fix) if proposed_fix else None,
                    decision="pending",  # only takes effect on a genuinely new lot_tgi (fresh INSERT); state.py's ON CONFLICT ignores this and decides the real decision itself based on whether content_fingerprint changed
                    multi_lot_bundle=int(record.multi_lot_bundle),
                    lot_config_file=str(record.lot_config_file),
                    lot_config_group=record.lot_config_group,
                    lot_config_instance=record.lot_config_instance,
                    building_file=str(record.building_file) if record.building_file else None,
                    building_group=record.building_group,
                    building_instance=record.building_instance,
                )
            )
