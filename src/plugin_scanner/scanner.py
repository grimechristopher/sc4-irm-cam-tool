"""Walk a Plugins folder (or one package sub-folder) and extract one
LotRecord per LotConfigurations exemplar found within it, each correlated to
its own Building exemplar.

Correlation, in priority order: (1) if the LotConfig's own file also
contains exactly one Building exemplar, pair them immediately and trust it
unconditionally -- this resolves self-contained single-file packages (a
common convention: one DBPF file holding exactly one Building + one
LotConfig together) regardless of how many other, unrelated buildings
exist elsewhere in the folder, and regardless of whether some other
Building elsewhere happens to have a stronger Exemplar Name match (a real,
common pattern: a CAM-suffixed same-file Building name that doesn't
substring-match its own LotConfig, alongside a plainly-named sibling-stage
Building elsewhere that coincidentally does -- confirmed by real-world
testing, see `_correlate_building`'s own comment for the full history).
(2) Otherwise, if the whole folder has zero or one Building exemplar, every
LotConfig correlates to it trivially. (3) Otherwise, each LotConfig is
matched to whichever Building's
Exemplar Name is the longest substring of the LotConfig's own Exemplar Name
(verified against real mattb325 packages, which name lot files after the
building they use). No confident match -- or a tie between equally-long
matches -- means `multi_lot_bundle=True` and no correlated Building, rather
than guessing.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .constants import (
    PROP_CAPACITY_SATISFIED,
    PROP_EXEMPLAR_NAME,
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
    lot_config_file: Path
    lot_config_group: int
    lot_config_instance: int
    building_file: Path | None
    building_group: int | None
    building_instance: int | None


@dataclass
class _BuildingCandidate:
    file: Path
    group: int
    instance: int
    name: str | None
    purpose: str | None
    capacity: int | None
    occupant_size: tuple[float, float, float] | None


@dataclass
class _LotConfigCandidate:
    file: Path
    group: int
    instance: int
    name: str | None
    zone_types: set[int]
    growth_stage: int | None
    tiles: int | None


def _tiles_from_lot_size(props: dict) -> int | None:
    """Authoritative lot footprint from LotConfigPropertySize, when present."""
    prop = props.get(PROP_LOT_SIZE)
    if prop is None or len(prop.values) < 2:
        return None
    return int(prop.values[0]) * int(prop.values[1])


def _tiles_from_occupant_size(width: float, depth: float) -> int:
    """Fallback lot-footprint estimate from a Building's physical dimensions,
    used only when LotConfigPropertySize is absent. Rounds each dimension to
    the nearest 16m tile and multiplies -- a heuristic, not real footprint
    data, and known to misestimate when a LotConfig shares an
    identically-sized Building with a differently-shaped sibling.
    """
    return round(width / 16) * round(depth / 16)


def _collect(folder: Path) -> tuple[list[_BuildingCandidate], list[_LotConfigCandidate]]:
    buildings: list[_BuildingCandidate] = []
    lot_configs: list[_LotConfigCandidate] = []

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

                name_prop = props.get(PROP_EXEMPLAR_NAME)
                name = name_prop.values[0] if name_prop else None

                if PROP_PURPOSE in props:
                    purpose_value = props[PROP_PURPOSE].values[0]
                    capacity = props[PROP_CAPACITY_SATISFIED].values[1]
                    w, h, d = props[PROP_OCCUPANT_SIZE].values
                    buildings.append(_BuildingCandidate(
                        file=path, group=entry.group, instance=entry.instance,
                        name=name, purpose=PURPOSE_VALUE_TO_NAME.get(purpose_value),
                        capacity=capacity, occupant_size=(w, h, d),
                    ))
                if PROP_ZONE_TYPES in props:
                    zone_types = set(props[PROP_ZONE_TYPES].values)
                    growth_stage = (
                        props[PROP_GROWTH_STAGE].values[0] if PROP_GROWTH_STAGE in props else None
                    )
                    lot_configs.append(_LotConfigCandidate(
                        file=path, group=entry.group, instance=entry.instance,
                        name=name, zone_types=zone_types, growth_stage=growth_stage,
                        tiles=_tiles_from_lot_size(props),
                    ))
            except (ValueError, KeyError, IndexError):
                continue

    return buildings, lot_configs


def _correlate_building(
    lot_config: _LotConfigCandidate, buildings: list[_BuildingCandidate]
) -> _BuildingCandidate | None:
    # Checked first, and trusted unconditionally: an unambiguous same-file
    # pairing (the LotConfig's own file has exactly one Building) is the
    # strongest signal available. An earlier version of this function
    # withdrew that trust whenever a "stronger" name match existed
    # elsewhere in the folder, to guard against a file bundling two
    # genuinely unrelated things -- but real-world testing across ~1000
    # packages found that scenario never occurs naturally, while a
    # DIFFERENT, common convention (a CAM-suffixed same-file Building
    # whose name doesn't substring-match its own LotConfig, alongside a
    # plainly-named sibling-stage Building elsewhere that coincidentally
    # does) triggered it repeatedly on legitimate pairs. Same-file
    # co-location wins.
    same_file = [b for b in buildings if b.file == lot_config.file]
    if len(same_file) == 1:
        return same_file[0]

    if len(buildings) <= 1:
        return buildings[0] if buildings else None

    if lot_config.name is None:
        return None
    matches = [b for b in buildings if b.name and b.name in lot_config.name]
    if not matches:
        return None
    best_len = max(len(b.name) for b in matches)
    best = [b for b in matches if len(b.name) == best_len]
    return best[0] if len(best) == 1 else None


def scan_folder(folder: Path) -> list[LotRecord]:
    buildings, lot_configs = _collect(folder)

    records: list[LotRecord] = []
    for lc in lot_configs:
        building = _correlate_building(lc, buildings)
        unresolved = len(buildings) > 1 and building is None

        tiles = lc.tiles
        if tiles is None and building and building.occupant_size:
            tiles = _tiles_from_occupant_size(building.occupant_size[0], building.occupant_size[2])

        records.append(LotRecord(
            folder=folder,
            purpose=building.purpose if building else None,
            capacity=building.capacity if building else None,
            growth_stage=lc.growth_stage,
            zone_types=lc.zone_types,
            occupant_size=building.occupant_size if building else None,
            tiles=tiles,
            multi_lot_bundle=unresolved,
            lot_config_file=lc.file,
            lot_config_group=lc.group,
            lot_config_instance=lc.instance,
            building_file=building.file if building else None,
            building_group=building.group if building else None,
            building_instance=building.instance if building else None,
        ))
    return records
