"""SQLite-backed persistence for scan findings, keyed by content hash so
re-scans only reason about new/changed lots."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, fields
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS lots (
    content_hash TEXT PRIMARY KEY,
    file_path TEXT NOT NULL,
    package_name TEXT,
    lot_name TEXT,
    purpose_type TEXT,
    tiles INTEGER,
    current_stage INTEGER,
    current_capacity INTEGER,
    current_zone_types TEXT,
    irm_status TEXT,
    cam_status TEXT,
    proposed_fix TEXT,
    multi_lot_bundle INTEGER NOT NULL DEFAULT 0,
    lot_config_file TEXT,
    lot_config_group INTEGER,
    lot_config_instance INTEGER,
    building_file TEXT,
    building_group INTEGER,
    building_instance INTEGER,
    decision TEXT NOT NULL DEFAULT 'pending',
    first_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_scanned_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

_MIGRATION_COLUMNS = [
    ("multi_lot_bundle", "INTEGER NOT NULL DEFAULT 0"),
    ("lot_config_file", "TEXT"),
    ("lot_config_group", "INTEGER"),
    ("lot_config_instance", "INTEGER"),
    ("building_file", "TEXT"),
    ("building_group", "INTEGER"),
    ("building_instance", "INTEGER"),
]


@dataclass
class LotFinding:
    content_hash: str
    file_path: str
    package_name: str | None
    lot_name: str | None
    purpose_type: str | None
    tiles: int | None
    current_stage: int | None
    current_capacity: int | None
    current_zone_types: str | None
    irm_status: str | None
    cam_status: str | None
    proposed_fix: str | None
    decision: str = "pending"
    multi_lot_bundle: int = 0
    lot_config_file: str | None = None
    lot_config_group: int | None = None
    lot_config_instance: int | None = None
    building_file: str | None = None
    building_group: int | None = None
    building_instance: int | None = None


_COLUMNS = [f.name for f in fields(LotFinding)]


class StateStore:
    def __init__(self, db_path: Path):
        self._conn = sqlite3.connect(db_path)
        self._conn.execute(_SCHEMA)
        for name, col_type in _MIGRATION_COLUMNS:
            try:
                self._conn.execute(f"ALTER TABLE lots ADD COLUMN {name} {col_type}")
            except sqlite3.OperationalError:
                pass  # column already exists -- fine on a fresh or already-migrated DB
        self._conn.commit()

    def upsert(self, finding: LotFinding) -> None:
        placeholders = ", ".join(f":{c}" for c in _COLUMNS)
        columns = ", ".join(_COLUMNS)
        self._conn.execute(
            f"""
            INSERT INTO lots ({columns}) VALUES ({placeholders})
            ON CONFLICT(content_hash) DO UPDATE SET
                file_path = excluded.file_path,
                package_name = excluded.package_name,
                tiles = excluded.tiles,
                multi_lot_bundle = excluded.multi_lot_bundle,
                lot_config_file = excluded.lot_config_file,
                lot_config_group = excluded.lot_config_group,
                lot_config_instance = excluded.lot_config_instance,
                building_file = excluded.building_file,
                building_group = excluded.building_group,
                building_instance = excluded.building_instance,
                last_scanned_at = datetime('now')
            """,
            {c: getattr(finding, c) for c in _COLUMNS},
        )
        self._conn.commit()

    def has_seen(self, content_hash: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM lots WHERE content_hash = ?", (content_hash,)
        ).fetchone()
        return row is not None

    def _query(self, where: str) -> list[LotFinding]:
        cursor = self._conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM lots WHERE {where}")
        return [LotFinding(**dict(zip(_COLUMNS, row))) for row in cursor.fetchall()]

    def pending(self) -> list[LotFinding]:
        return self._query("decision = 'pending'")

    def approved(self) -> list[LotFinding]:
        return self._query("decision = 'approved'")

    def decide(self, content_hash: str, decision: str) -> bool:
        cursor = self._conn.execute(
            "UPDATE lots SET decision = ? WHERE content_hash = ?", (decision, content_hash)
        )
        self._conn.commit()
        return cursor.rowcount > 0
