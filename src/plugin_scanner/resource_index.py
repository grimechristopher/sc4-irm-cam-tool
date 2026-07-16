"""A one-time, whole-Plugins-folder index of every DBPF entry's TGI, keyed
for fast lookup. Needed because many lots' S3D models and FSH textures live
in a different installed package than the lot itself (shared model/prop
packs) -- a per-lot folder search misses the majority of them, confirmed
empirically during design (see the render-tool plan). Building this index
once and reusing it for every lot avoids re-walking the entire Plugins
folder per lookup.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .dbpf.container import IndexEntry, read_index


@dataclass
class ResourceIndex:
    _by_tgi: dict[tuple[int, int, int], tuple[Path, IndexEntry]]

    @staticmethod
    def build(plugins_root: Path) -> "ResourceIndex":
        by_tgi: dict[tuple[int, int, int], tuple[Path, IndexEntry]] = {}
        # Sorted, matching scanner.py's convention (see _collect there): TGI
        # collisions across shared model/prop packs are common, so which
        # path wins must be deterministic rather than whatever order the
        # filesystem's directory walk happens to return.
        for path in sorted(plugins_root.rglob("*")):
            if not path.is_file():
                continue
            try:
                data = path.read_bytes()
                entries = read_index(data)
            except (ValueError, IndexError, OSError):
                continue
            for entry in entries:
                key = (entry.type, entry.group, entry.instance)
                by_tgi.setdefault(key, (path, entry))
        return ResourceIndex(_by_tgi=by_tgi)

    def find(self, type_: int, group: int, instance: int) -> tuple[Path, IndexEntry] | None:
        return self._by_tgi.get((type_, group, instance))
