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


# NOTE: hashes derived content properties, not the raw exemplar TGI + bytes.
# This is a known trade-off: two genuinely different lots with identical
# stats in different folders would collide. A full fix would need
# scanner.py's LotRecord to carry TGI/raw exemplar bytes; deferred for now.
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


def _evaluate(record: LotRecord) -> tuple[str, str, dict | None]:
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

    if (
        record.purpose in ("I-D", "I-M", "I-HT")
        and record.growth_stage is not None
        and is_growable_industrial_zone(record.zone_types)
    ):
        if record.growth_stage <= _VANILLA_MAX_INDUSTRIAL_STAGE:
            cam_status = "candidate"
            if record.tiles and record.capacity is not None:
                stage = natural_stage(record.purpose, record.tiles, record.capacity)
                proposed_fix["growth_stage"] = cam_target_stage(stage)
        else:
            cam_status = "ok"

    return irm_status, cam_status, (proposed_fix or None)


def run_scan(plugins_root: Path, store: StateStore, package_index: PackageIndex | None) -> None:
    for folder in sorted(plugins_root.rglob("*.sc4pac")):
        if not folder.is_dir():
            continue
        for record in scan_folder(folder):
            content_hash = _content_hash(record)
            package_name = package_index.package_for_path(str(record.folder)) if package_index else None
            zone_types_str = ",".join(map(str, sorted(record.zone_types))) if record.zone_types else None

            if store.has_seen(content_hash):
                store.upsert(  # touches last_scanned_at/file_path/package_name only, per StateStore.upsert's ON CONFLICT
                    LotFinding(
                        content_hash=content_hash, file_path=str(record.folder),
                        package_name=package_name, lot_name=None, purpose_type=record.purpose,
                        tiles=record.tiles, current_stage=record.growth_stage,
                        current_capacity=record.capacity,
                        current_zone_types=zone_types_str,
                        irm_status=None, cam_status=None, proposed_fix=None,
                        multi_lot_bundle=int(record.multi_lot_bundle),
                    )
                )
                continue

            irm_status, cam_status, proposed_fix = _evaluate(record)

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
                    irm_status=irm_status,
                    cam_status=cam_status,
                    proposed_fix=json.dumps(proposed_fix) if proposed_fix else None,
                    multi_lot_bundle=int(record.multi_lot_bundle),
                )
            )
