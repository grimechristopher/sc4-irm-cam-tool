"""Cross-reference a file path against sc4pac's plugins lock file to find
the owning package's human-readable name."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class PackageIndex:
    # maps a folder-name fragment (e.g. "400-industrial/mattb325.astra-...")
    # to "group:name"
    _fragment_to_name: dict[str, str]

    @classmethod
    def load(cls, lock_path: Path) -> "PackageIndex":
        data = json.loads(Path(lock_path).read_text())
        fragment_to_name = {}
        for entry in data.get("installed", []):
            full_name = f"{entry['group']}:{entry['name']}"
            for file_fragment in entry.get("files", []):
                fragment_to_name[file_fragment] = full_name
        return cls(fragment_to_name)

    def package_for_path(self, path: str) -> str | None:
        normalized = path.replace("\\", "/")
        for fragment, name in self._fragment_to_name.items():
            if fragment in normalized:
                return name
        return None
