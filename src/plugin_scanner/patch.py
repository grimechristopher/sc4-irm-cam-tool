"""Build the single override .dat from approved findings.

Only IRM zone-type fixes are handled in this iteration: a same-instance
override exemplar with every property copied from the original except Zone
Types (and, if present, the paired Wealth/Purpose Types arrays, kept the
same length as Zone Types for consistency). CAM sibling-lot generation is
follow-up work; findings whose proposed_fix has no "zone_types" key are
skipped rather than guessed at.
"""
from __future__ import annotations

import json
from pathlib import Path

from .constants import PROP_PURPOSE_TYPES, PROP_WEALTH_TYPES, PROP_ZONE_TYPES
from .dbpf.container import EXEMPLAR_TYPE, read_index
from .dbpf.container import write_dbpf
from .dbpf.entry_reader import read_exemplar
from .dbpf.exemplar import Property, serialize_text
from .state import LotFinding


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


def build_patch(findings: list[LotFinding]) -> bytes:
    entries: list[tuple[int, int, int, bytes]] = []

    for finding in findings:
        if finding.decision != "approved" or not finding.proposed_fix:
            continue
        fix = json.loads(finding.proposed_fix)
        if "zone_types" not in fix:
            continue

        _data, entry, props = _find_lotconfig_exemplar(Path(finding.file_path))
        if entry is None:
            continue

        new_zone_types = fix["zone_types"]
        props[PROP_ZONE_TYPES] = Property(
            id=PROP_ZONE_TYPES, name="LotConfigPropertyZoneTypes",
            type="Uint8", values=new_zone_types, is_array=True,
        )
        if PROP_WEALTH_TYPES in props:
            props[PROP_WEALTH_TYPES].values = [props[PROP_WEALTH_TYPES].values[0]] * len(new_zone_types)
        if PROP_PURPOSE_TYPES in props:
            props[PROP_PURPOSE_TYPES].values = [props[PROP_PURPOSE_TYPES].values[0]] * len(new_zone_types)

        for pid, prop in props.items():
            if prop.name is None:
                prop.name = f"Property_0x{pid:08x}"

        payload = serialize_text(props)
        entries.append((entry.type, entry.group, entry.instance, payload))

    return write_dbpf(entries)
