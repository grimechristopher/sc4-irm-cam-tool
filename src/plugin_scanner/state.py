"""SQLite-backed persistence for scan findings, keyed by the LotConfig
exemplar's own TGI (Type/Group/Instance) -- the actual, stable identifier
the game itself uses to address one specific exemplar. A plain
`content_fingerprint` column (a hash of diagnosed content) detects when a
known TGI's content has changed since last scan, without being the identity
itself.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, fields
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS lots (
    lot_tgi TEXT PRIMARY KEY,
    content_fingerprint TEXT NOT NULL,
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


def lot_tgi_for(group: int, instance: int) -> str:
    return f"{group:08x}:{instance:08x}"


@dataclass
class LotFinding:
    lot_tgi: str
    content_fingerprint: str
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

_DECISION_RANK = {"approved": 2, "rejected": 1, "pending": 0}


class StateStore:
    def __init__(self, db_path: Path):
        self._conn = sqlite3.connect(db_path)
        self._migrate_from_content_hash_schema_if_needed()
        self._conn.execute(_SCHEMA)
        self._conn.commit()

    def _migrate_from_content_hash_schema_if_needed(self) -> None:
        """One-time, idempotent migration from the old content-hash-keyed
        schema to TGI-keyed identity. Detected by the old table's primary
        key column (`content_hash`) still being present. Collapses rows
        that share a TGI (duplicate content-hash entries for what is,
        physically, one lot) to a single row, preferring `approved` over
        `rejected` over `pending`, tie-broken by most recent scan. Drops
        rows with no recorded TGI at all (predate location tracking).

        The rename -> recreate -> re-insert -> drop sequence below must be
        atomic. Without an explicit transaction, a crash between the RENAME
        and the rest would leave `lots` renamed away with nothing to
        replace it: the *next* run's `PRAGMA table_info(lots)` would find no
        `lots` table at all, misread that as a fresh database, and silently
        create an empty one -- stranding all the real data (including
        approved decisions) under the renamed table forever, with no error.
        So the whole sequence runs under one explicit BEGIN/COMMIT, with a
        ROLLBACK on any failure, using fully manual transaction control
        (`isolation_level = None`) so sqlite3's own implicit-transaction
        handling doesn't interfere with -- or silently auto-commit -- any
        statement in the middle of it.
        """
        cols = [r[1] for r in self._conn.execute("PRAGMA table_info(lots)").fetchall()]
        if not cols or "content_hash" not in cols:
            return  # fresh DB, or already migrated

        original_isolation_level = self._conn.isolation_level
        self._conn.isolation_level = None  # full manual transaction control
        try:
            self._conn.execute("BEGIN")

            old_rows = self._conn.execute(f"SELECT {', '.join(cols)} FROM lots").fetchall()
            by_tgi: dict[str, dict] = {}
            for row in old_rows:
                row_dict = dict(zip(cols, row))
                group, instance = row_dict.get("lot_config_group"), row_dict.get("lot_config_instance")
                if group is None or instance is None:
                    continue  # no recorded TGI -- orphaned pre-migration row, drop it
                tgi = lot_tgi_for(group, instance)
                existing = by_tgi.get(tgi)
                if existing is None:
                    by_tgi[tgi] = row_dict
                    continue
                existing_rank = _DECISION_RANK.get(existing.get("decision"), 0)
                new_rank = _DECISION_RANK.get(row_dict.get("decision"), 0)
                if new_rank > existing_rank:
                    by_tgi[tgi] = row_dict
                elif new_rank == existing_rank and row_dict.get("last_scanned_at", "") > existing.get("last_scanned_at", ""):
                    by_tgi[tgi] = row_dict

            self._conn.execute("ALTER TABLE lots RENAME TO lots_old_content_hash_schema")
            self._conn.execute(_SCHEMA)
            for tgi, row_dict in by_tgi.items():
                payload = {c: row_dict.get(c) for c in _COLUMNS if c not in ("lot_tgi", "content_fingerprint")}
                payload["lot_tgi"] = tgi
                payload["content_fingerprint"] = row_dict.get("content_hash", "")
                placeholders = ", ".join(f":{c}" for c in _COLUMNS)
                columns = ", ".join(_COLUMNS)
                self._conn.execute(f"INSERT INTO lots ({columns}) VALUES ({placeholders})", payload)
            self._conn.execute("DROP TABLE lots_old_content_hash_schema")

            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        finally:
            self._conn.isolation_level = original_isolation_level

    def upsert(self, finding: LotFinding) -> None:
        """Insert a new TGI, or refresh an existing one's location/physical
        fields. Reasoning fields (irm_status/cam_status/proposed_fix) and
        `decision` are only replaced when `content_fingerprint` differs from
        what's on record -- this lets a caller always pass its current, real
        diagnosis on every scan (it doesn't need its own "did this change"
        branching) and trust this method to apply it only when the
        fingerprint actually changed, preserving a prior decision/diagnosis
        otherwise. `decision` is reset to 'pending' exactly when the
        fingerprint changes (old approval/rejection no longer applies to
        content that's since changed).
        """
        placeholders = ", ".join(f":{c}" for c in _COLUMNS)
        columns = ", ".join(_COLUMNS)
        self._conn.execute(
            f"""
            INSERT INTO lots ({columns}) VALUES ({placeholders})
            ON CONFLICT(lot_tgi) DO UPDATE SET
                content_fingerprint = excluded.content_fingerprint,
                file_path = excluded.file_path,
                package_name = excluded.package_name,
                lot_name = excluded.lot_name,
                purpose_type = excluded.purpose_type,
                tiles = excluded.tiles,
                current_stage = excluded.current_stage,
                current_capacity = excluded.current_capacity,
                current_zone_types = excluded.current_zone_types,
                multi_lot_bundle = excluded.multi_lot_bundle,
                lot_config_file = excluded.lot_config_file,
                lot_config_group = excluded.lot_config_group,
                lot_config_instance = excluded.lot_config_instance,
                building_file = excluded.building_file,
                building_group = excluded.building_group,
                building_instance = excluded.building_instance,
                -- irm_status/cam_status/proposed_fix/decision are only
                -- replaced when the content_fingerprint actually changed.
                -- The caller always passes its real, current diagnosis
                -- (never None) on every scan -- this CASE is what decides
                -- whether to apply it or keep the existing row's values,
                -- so an unchanged-fingerprint re-scan can't clobber a
                -- prior decision/diagnosis even though the caller didn't
                -- special-case anything on its end.
                irm_status = CASE WHEN lots.content_fingerprint != excluded.content_fingerprint
                    THEN excluded.irm_status ELSE lots.irm_status END,
                cam_status = CASE WHEN lots.content_fingerprint != excluded.content_fingerprint
                    THEN excluded.cam_status ELSE lots.cam_status END,
                proposed_fix = CASE WHEN lots.content_fingerprint != excluded.content_fingerprint
                    THEN excluded.proposed_fix ELSE lots.proposed_fix END,
                decision = CASE WHEN lots.content_fingerprint != excluded.content_fingerprint
                    THEN 'pending' ELSE lots.decision END,
                last_scanned_at = datetime('now')
            """,
            {c: getattr(finding, c) for c in _COLUMNS},
        )
        self._conn.commit()

    def has_changed_fingerprint(self, lot_tgi: str, content_fingerprint: str) -> bool:
        """True if this TGI hasn't been seen before, or was seen with a
        different fingerprint (its diagnosed content has changed).
        """
        row = self._conn.execute(
            "SELECT content_fingerprint FROM lots WHERE lot_tgi = ?", (lot_tgi,)
        ).fetchone()
        return row is None or row[0] != content_fingerprint

    def _query(self, where: str) -> list[LotFinding]:
        cursor = self._conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM lots WHERE {where}")
        return [LotFinding(**dict(zip(_COLUMNS, row))) for row in cursor.fetchall()]

    def pending(self) -> list[LotFinding]:
        return self._query("decision = 'pending'")

    def approved(self) -> list[LotFinding]:
        return self._query("decision = 'approved'")

    def decide(self, lot_tgi: str, decision: str) -> bool:
        cursor = self._conn.execute(
            "UPDATE lots SET decision = ? WHERE lot_tgi = ?", (decision, lot_tgi)
        )
        self._conn.commit()
        return cursor.rowcount > 0
