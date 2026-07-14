"""Walk a Plugins folder (or one package sub-folder) and extract lot
records combining Building-exemplar and LotConfigurations-exemplar
properties found within it.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .constants import (
    PROP_CAPACITY_SATISFIED,
    PROP_GROWTH_STAGE,
    PROP_LOT_SIZE,
    PROP_OCCUPANT_SIZE,
    PROP_PURPOSE,
    PROP_ZONE_TYPES,
    PURPOSE_VALUE_TO_NAME,
)
from .dbpf.container import read_index
from .dbpf.entry_reader import read_exemplar

_DBPF_EXTENSIONS = {".sc4desc", ".sc4lot", ".sc4model", ".dat"}


@dataclass
class LotRecord:
    folder: Path
    purpose: str | None
    capacity: int | None
    growth_stage: int | None
    zone_types: set[int] | None
    occupant_size: tuple[float, float, float] | None
    tiles: int | None
    multi_lot_bundle: bool


def _tiles_from_lot_size(props: dict) -> int | None:
    """Authoritative lot footprint from LotConfigPropertySize, when present."""
    prop = props.get(PROP_LOT_SIZE)
    if prop is None or len(prop.values) < 2:
        return None
    return int(prop.values[0]) * int(prop.values[1])


def _tiles_from_occupant_size(width: float, depth: float) -> int:
    """Approximate the lot's tile footprint from Occupant Size.

    This is a heuristic, not the real lot footprint/shape data (which this
    tool doesn't parse): it just rounds each dimension to the nearest 16m
    tile and multiplies. It can misestimate irregular or non-square lots.
    """
    return round(width / 16) * round(depth / 16)


def scan_folder(folder: Path) -> list[LotRecord]:
    # NOTE: these accumulators are last-write-wins across every matching
    # file in the whole folder, not per-file or per-lot. This assumes one
    # lot per package folder (see module docstring / design notes); when
    # that assumption doesn't hold, multi_lot_bundle=True below signals that
    # the accumulated values may be an incoherent mix of two different lots,
    # so the report can warn instead of silently guessing.
    purpose_value = None
    capacity = None
    growth_stage = None
    zone_types = None
    occupant_size = None
    lot_config_seen = 0
    building_seen = 0

    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in _DBPF_EXTENSIONS:
            continue
        try:
            data = path.read_bytes()
            entries = read_index(data)
        except (ValueError, IndexError, OSError):
            continue
        for entry in entries:
            try:
                props = read_exemplar(data, entry)
                if not props:
                    continue

                entry_is_building = PROP_PURPOSE in props
                entry_is_lot_config = PROP_ZONE_TYPES in props

                if entry_is_building:
                    new_purpose_value = props[PROP_PURPOSE].values[0]
                    new_capacity = props[PROP_CAPACITY_SATISFIED].values[1]
                    w, h, d = props[PROP_OCCUPANT_SIZE].values
                    new_occupant_size = (w, h, d)

                if entry_is_lot_config:
                    new_zone_types = set(props[PROP_ZONE_TYPES].values)
                    new_growth_stage = (
                        props[PROP_GROWTH_STAGE].values[0] if PROP_GROWTH_STAGE in props else None
                    )

                # Only commit to the shared accumulators after all extraction
                # for this entry succeeded -- a failure above must never
                # partially mutate state that a later, valid entry (or the
                # final LotRecord) relies on.
                if entry_is_building:
                    building_seen += 1
                    purpose_value = new_purpose_value
                    capacity = new_capacity
                    occupant_size = new_occupant_size
                if entry_is_lot_config:
                    lot_config_seen += 1
                    zone_types = new_zone_types
                    if new_growth_stage is not None:
                        growth_stage = new_growth_stage
            except (ValueError, KeyError, IndexError):
                continue

    if purpose_value is None and zone_types is None:
        return []

    tiles = _tiles_from_occupant_size(occupant_size[0], occupant_size[2]) if occupant_size else None

    return [
        LotRecord(
            folder=folder,
            purpose=PURPOSE_VALUE_TO_NAME.get(purpose_value),
            capacity=capacity,
            growth_stage=growth_stage,
            zone_types=zone_types,
            occupant_size=occupant_size,
            tiles=tiles,
            multi_lot_bundle=(building_seen > 1 or lot_config_seen > 1),
        )
    ]
