# TGI-Based Lot Identity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the state database's content-hash identity with the LotConfig's own TGI, with an automatic migration that safely collapses the real database's duplicate-TGI rows and drops orphaned pre-TGI rows, verified against a copy of the real database before ever touching the real one.

**Architecture:** `state.py`'s primary key becomes `lot_tgi` (derived from `lot_config_group`/`lot_config_instance`, already collected on every record). The old content hash becomes a plain `content_fingerprint` column used only to detect when a known lot's content changed. `scan_run.py` computes both, and resets `decision` to `pending` when a known TGI's fingerprint changes. The collision-disambiguation machinery added for the bonfolk-hosiery bug is no longer needed and is removed — TGI collisions within one folder aren't a realistic case the way content-value collisions were.

**Tech Stack:** Python 3.11+, stdlib only, pytest.

**Reference:** `docs/superpowers/specs/2026-07-15-tgi-based-identity-design.md`

---

### Task 1: `state.py` — TGI identity and migration

**Files:**
- Modify: `src/plugin_scanner/state.py`
- Modify: `tests/test_state.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_state.py` (read the file's current top-of-file imports and
existing `LotFinding(...)` construction pattern first, so new tests match
its conventions):

```python
def test_upsert_and_query_by_lot_tgi():
    store = StateStore(Path(":memory:"))
    store.upsert(LotFinding(
        lot_tgi="a8fbd372:c3982ba3", content_fingerprint="fp1",
        file_path="/a", package_name="test:pkg", lot_name=None,
        purpose_type="I-HT", tiles=25, current_stage=3, current_capacity=468,
        current_zone_types="9", irm_status="ok", cam_status="candidate",
        proposed_fix=None,
        lot_config_file="/a/lot.SC4Lot", lot_config_group=0xA8FBD372, lot_config_instance=0xC3982BA3,
        building_file="/a/b.SC4Desc", building_group=1, building_instance=2,
    ))
    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].lot_tgi == "a8fbd372:c3982ba3"


def test_upsert_same_tgi_with_unchanged_fingerprint_preserves_decision():
    store = StateStore(Path(":memory:"))
    finding = LotFinding(
        lot_tgi="t1", content_fingerprint="fp1", file_path="/a",
        package_name=None, lot_name=None, purpose_type="I-HT", tiles=25,
        current_stage=3, current_capacity=468, current_zone_types="9",
        irm_status="ok", cam_status="candidate", proposed_fix='{"growth_stage": 4}',
        lot_config_file="/a/lot.SC4Lot", lot_config_group=1, lot_config_instance=2,
        building_file="/a/b.SC4Desc", building_group=3, building_instance=4,
    )
    store.upsert(finding)
    store.decide("t1", "approved")

    # Re-scan: same TGI, same fingerprint (nothing about the lot changed),
    # but a different file_path (package reinstalled at a new location).
    # irm_status/cam_status/proposed_fix passed as None here to mirror how
    # scan_run.py calls upsert for an unchanged-fingerprint lot.
    store.upsert(LotFinding(
        lot_tgi="t1", content_fingerprint="fp1", file_path="/b",
        package_name=None, lot_name=None, purpose_type="I-HT", tiles=25,
        current_stage=3, current_capacity=468, current_zone_types="9",
        irm_status=None, cam_status=None, proposed_fix=None,
        lot_config_file="/b/lot.SC4Lot", lot_config_group=1, lot_config_instance=2,
        building_file="/b/b.SC4Desc", building_group=3, building_instance=4,
    ))

    rows = store._query("lot_tgi = 't1'")
    assert len(rows) == 1
    assert rows[0].file_path == "/b"  # location refreshed
    assert rows[0].decision == "approved"  # untouched
    assert rows[0].cam_status == "candidate"  # untouched, not nulled
    assert rows[0].proposed_fix == '{"growth_stage": 4}'  # untouched


def test_upsert_same_tgi_with_changed_fingerprint_resets_to_pending():
    store = StateStore(Path(":memory:"))
    store.upsert(LotFinding(
        lot_tgi="t1", content_fingerprint="fp_old", file_path="/a",
        package_name=None, lot_name=None, purpose_type="I-HT", tiles=25,
        current_stage=3, current_capacity=468, current_zone_types="9",
        irm_status="ok", cam_status="candidate", proposed_fix='{"growth_stage": 4}',
        lot_config_file="/a/lot.SC4Lot", lot_config_group=1, lot_config_instance=2,
        building_file="/a/b.SC4Desc", building_group=3, building_instance=4,
    ))
    store.decide("t1", "approved")

    # Content genuinely changed (e.g. a mod update bumped capacity) -- a
    # NEW fingerprint for the SAME tgi. Caller (scan_run.py) is responsible
    # for recomputing irm_status/cam_status/proposed_fix and passing real
    # values here, matching how it already handles a brand-new lot.
    store.upsert(LotFinding(
        lot_tgi="t1", content_fingerprint="fp_new", file_path="/a",
        package_name=None, lot_name=None, purpose_type="I-HT", tiles=25,
        current_stage=3, current_capacity=999, current_zone_types="9",
        irm_status="ok", cam_status="candidate", proposed_fix='{"growth_stage": 9}',
        lot_config_file="/a/lot.SC4Lot", lot_config_group=1, lot_config_instance=2,
        building_file="/a/b.SC4Desc", building_group=3, building_instance=4,
    ))

    rows = store._query("lot_tgi = 't1'")
    assert len(rows) == 1
    assert rows[0].decision == "pending"  # reset, old approval no longer applies
    assert rows[0].current_capacity == 999
    assert rows[0].proposed_fix == '{"growth_stage": 9}'
    assert rows[0].content_fingerprint == "fp_new"


def test_has_changed_fingerprint_detects_new_and_changed_and_unchanged():
    store = StateStore(Path(":memory:"))
    assert store.has_changed_fingerprint("unseen_tgi", "fp1") is True  # never seen = "changed"

    store.upsert(LotFinding(
        lot_tgi="t1", content_fingerprint="fp1", file_path="/a",
        package_name=None, lot_name=None, purpose_type="I-HT", tiles=25,
        current_stage=3, current_capacity=468, current_zone_types="9",
        irm_status="ok", cam_status="candidate", proposed_fix=None,
        lot_config_file="/a/lot.SC4Lot", lot_config_group=1, lot_config_instance=2,
        building_file=None, building_group=None, building_instance=None,
    ))
    assert store.has_changed_fingerprint("t1", "fp1") is False
    assert store.has_changed_fingerprint("t1", "fp2") is True


def test_migration_collapses_duplicate_tgi_rows_preferring_approved(tmp_path):
    # Mirrors the real database's situation: multiple old content-hash rows
    # ended up pointing at the same physical lot (same lot_config_group/
    # instance) because content-hashing didn't recognize them as the same
    # lot. Migration must collapse them to one row per TGI, and an
    # `approved` row must never be discarded in favor of a `pending` one.
    import sqlite3

    db_path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE lots (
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
        )
    """)
    # Two rows sharing the same TGI: one pending (scanned earlier), one
    # approved (scanned later) -- approved must win regardless of recency.
    conn.execute("""
        INSERT INTO lots (content_hash, file_path, lot_config_group, lot_config_instance,
                           decision, last_scanned_at)
        VALUES ('h_pending', '/a', 111, 222, 'pending', '2026-01-01 00:00:00')
    """)
    conn.execute("""
        INSERT INTO lots (content_hash, file_path, lot_config_group, lot_config_instance,
                           decision, last_scanned_at)
        VALUES ('h_approved', '/a', 111, 222, 'approved', '2026-01-01 00:00:00')
    """)
    # A third, unrelated row with no recorded TGI at all -- must be dropped.
    conn.execute("""
        INSERT INTO lots (content_hash, file_path, lot_config_group, lot_config_instance, decision)
        VALUES ('h_orphan', '/b', NULL, NULL, 'pending')
    """)
    conn.commit()
    conn.close()

    store = StateStore(db_path)  # must not raise
    all_rows = store._query("1=1")
    assert len(all_rows) == 1, "the two colliding rows must collapse to exactly one"
    assert all_rows[0].decision == "approved", "approved must win over pending regardless of recency"
    assert all_rows[0].lot_tgi == "0000006f:000000de"  # 111 = 0x6f, 222 = 0xde
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_state.py -v`
Expected: FAIL — `LotFinding` doesn't accept `lot_tgi`/`content_fingerprint`
yet, `has_changed_fingerprint` doesn't exist, no migration logic exists.

- [ ] **Step 3: Rewrite `state.py`**

Replace `src/plugin_scanner/state.py` entirely:

```python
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
        """
        cols = [r[1] for r in self._conn.execute("PRAGMA table_info(lots)").fetchall()]
        if not cols or "content_hash" not in cols:
            return  # fresh DB, or already migrated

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
        self._conn.commit()

    def upsert(self, finding: LotFinding) -> None:
        placeholders = ", ".join(f":{c}" for c in _COLUMNS)
        columns = ", ".join(_COLUMNS)
        self._conn.execute(
            f"""
            INSERT INTO lots ({columns}) VALUES ({placeholders})
            ON CONFLICT(lot_tgi) DO UPDATE SET
                content_fingerprint = excluded.content_fingerprint,
                file_path = excluded.file_path,
                package_name = excluded.package_name,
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
```

Important behavior change from the old `upsert`: since content-changed
detection is now `scan_run.py`'s job (via `has_changed_fingerprint`, checked
*before* calling `upsert`), `upsert` itself now always writes
`current_stage`/`current_capacity`/`current_zone_types`/`content_fingerprint`
unconditionally on every call (they're no longer "only set on insert" the
way they implicitly were under the old content-hash-as-PK scheme, where a
changed value literally couldn't collide with an old row at all). This is
correct: `scan_run.py` decides whether to reset `decision` to `pending`
*before* building the `LotFinding` it passes to `upsert`, so `upsert` can
safely always trust the fields it's given.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_state.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/state.py tests/test_state.py
git commit -m "feat: replace content-hash identity with TGI-based identity in state.py, with migration"
```

---

### Task 2: `scan_run.py` — compute TGI, detect content changes, drop disambiguation

**Files:**
- Modify: `src/plugin_scanner/scan_run.py`
- Modify: `tests/test_scan_run.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_scan_run.py` (adjust to match the file's current
`_make_plugins_folder`/`FIXTURES` conventions):

```python
def test_run_scan_uses_lot_tgi_not_content_hash(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].lot_tgi == "a8fbd372:3d5e601c"  # Astra Zeneca's real LotConfig TGI


def test_run_scan_resets_approved_decision_when_content_changes(tmp_path):
    # Simulate a mod update: scan once, approve, then scan again after the
    # underlying lot's capacity changed (same TGI, different content) --
    # the old approval must not silently survive.
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")
    run_scan(plugins_root, store, package_index=None)
    tgi = store.pending()[0].lot_tgi
    store.decide(tgi, "approved")

    # Directly mutate the stored row to simulate "this TGI's content used to
    # be different" without needing a second real fixture -- equivalent to
    # what a changed real file would produce on the next scan.
    from plugin_scanner.scanner import scan_folder
    import plugin_scanner.scan_run as scan_run_module
    original_content_fingerprint = scan_run_module._content_fingerprint
    records = scan_folder(next(plugins_root.rglob("*.sc4pac")))
    real_fingerprint = original_content_fingerprint(records[0])

    # Poison the stored fingerprint so the next scan sees it as "changed"
    # (this is the cheapest reliable way to exercise the changed-content
    # path without fabricating a second real fixture file).
    store._conn.execute(
        "UPDATE lots SET content_fingerprint = 'deliberately-stale' WHERE lot_tgi = ?", (tgi,)
    )
    store._conn.commit()

    run_scan(plugins_root, store, package_index=None)

    row = store._query(f"lot_tgi = '{tgi}'")[0]
    assert row.decision == "pending", "changed content must reset an existing approval"
    assert row.content_fingerprint == real_fingerprint
```

(If `_make_plugins_folder`'s exact call signature doesn't match this sketch,
adapt to whatever the file's existing helper actually looks like --
prioritize matching the existing test file's conventions over this sketch's
exact wording.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_scan_run.py -v`
Expected: FAIL — `lot_tgi` doesn't exist on `LotFinding` yet from
`scan_run.py`'s perspective.

- [ ] **Step 3: Rewrite `scan_run.py`**

Replace `src/plugin_scanner/scan_run.py` entirely:

```python
"""Orchestrates one scan pass: walk Plugins, identify each found lot by its
own TGI, and upsert new/changed findings into the state store (lots whose
diagnosed content hasn't changed since last scan are skipped)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .rules import cam_target_stage, irm_violation, is_growable_industrial_zone, natural_stage
from .scanner import LotRecord, scan_folder
from .sc4pac_meta import PackageIndex
from .state import LotFinding, StateStore, lot_tgi_for

_VANILLA_MAX_INDUSTRIAL_STAGE = 3


def _content_fingerprint(record: LotRecord) -> str:
    """Detects when a known TGI's diagnosed content has changed since last
    scan -- no longer the identity itself (see state.py's `lot_tgi`), just a
    change signal. Deliberately excludes `tiles`: a footprint-only variant
    sharing a Building with a sibling shouldn't look like "changed content"
    on its own.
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

        evaluations = _evaluate_folder(records)
        package_name = package_index.package_for_path(str(folder)) if package_index else None

        for record, (irm_status, cam_status, proposed_fix) in zip(records, evaluations):
            lot_tgi = lot_tgi_for(record.lot_config_group, record.lot_config_instance)
            fingerprint = _content_fingerprint(record)
            zone_types_str = ",".join(map(str, sorted(record.zone_types))) if record.zone_types else None
            changed = store.has_changed_fingerprint(lot_tgi, fingerprint)

            store.upsert(
                LotFinding(
                    lot_tgi=lot_tgi,
                    content_fingerprint=fingerprint,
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
                    decision="pending" if changed else None,  # see note below
                    multi_lot_bundle=int(record.multi_lot_bundle),
                    lot_config_file=str(record.lot_config_file),
                    lot_config_group=record.lot_config_group,
                    lot_config_instance=record.lot_config_instance,
                    building_file=str(record.building_file) if record.building_file else None,
                    building_group=record.building_group,
                    building_instance=record.building_instance,
                )
            )
```

Wait -- `decision="pending" if changed else None` is wrong: `LotFinding.decision`
has no `None` case in its type (`str = "pending"`), and `upsert`'s SQL
`INSERT` always writes whatever `decision` value it's given for a brand-new
row (there's no existing row to preserve on first insert), while its
`ON CONFLICT` clause does NOT include `decision` in the `SET` list at all
(check the Task 1 `state.py` rewrite above) -- so for an *existing* TGI,
`upsert` never touches `decision` regardless of what's passed, UNLESS the
row doesn't exist yet, in which case whatever `decision` is given becomes
the initial value. This means: for a genuinely new TGI, pass
`decision="pending"` (the correct initial state). For an existing TGI whose
content changed, you need `decision` to actually become `"pending"` in the
database, which requires either the `ON CONFLICT` clause to also set
`decision` (but only when the caller wants it reset -- SQL can't
conditionally do this per-row from one query) or an explicit call to
`store.decide(lot_tgi, "pending")` after `upsert` when `changed` is true
AND the TGI already existed with a *different* decision.

Simplify by handling this explicitly in `run_scan` instead of trying to push
the logic into one `upsert` call:

```python
        for record, (irm_status, cam_status, proposed_fix) in zip(records, evaluations):
            lot_tgi = lot_tgi_for(record.lot_config_group, record.lot_config_instance)
            fingerprint = _content_fingerprint(record)
            zone_types_str = ",".join(map(str, sorted(record.zone_types))) if record.zone_types else None
            changed = store.has_changed_fingerprint(lot_tgi, fingerprint)

            store.upsert(
                LotFinding(
                    lot_tgi=lot_tgi,
                    content_fingerprint=fingerprint,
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
                    decision="pending",  # only takes effect on first INSERT for a new lot_tgi
                    multi_lot_bundle=int(record.multi_lot_bundle),
                    lot_config_file=str(record.lot_config_file),
                    lot_config_group=record.lot_config_group,
                    lot_config_instance=record.lot_config_instance,
                    building_file=str(record.building_file) if record.building_file else None,
                    building_group=record.building_group,
                    building_instance=record.building_instance,
                )
            )
            if changed:
                store.decide(lot_tgi, "pending")
```

This is correct and simple: `upsert`'s `ON CONFLICT` clause already refreshes
`irm_status`/`cam_status`/`proposed_fix`/`content_fingerprint`/etc.
unconditionally for an existing row (per Task 1's design, these are no
longer withheld the way the old `None if already_seen else ...` pattern
did it -- content-changed detection now happens *before* this call, not by
selectively nulling fields *after*). The one thing `upsert`'s `ON CONFLICT`
deliberately does NOT touch is `decision` (so an approved/rejected lot's
human decision survives an unchanged re-scan) -- so when `changed` is true,
a separate explicit `store.decide(lot_tgi, "pending")` call resets it. For a
brand-new TGI, `changed` is always true (per `has_changed_fingerprint`
returning `True` for an unseen TGI) but the extra `decide` call is a
harmless no-op-equivalent (the row was just inserted with `decision="pending"`
already).

Note: the `_disambiguated_content_hash` function, the `Counter`-based
collision detection in the old `run_scan`, and the `import Counter` are all
gone -- TGI collisions within one folder aren't a realistic case the way
content-value collisions were (see the design doc).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_scan_run.py -v`
Expected: PASS.

- [ ] **Step 5: Run the full test suite**

Run: `pytest -v`
Expected: many failures in `tests/test_patch.py`, `tests/test_cli.py`,
`tests/test_report.py` — these construct `LotFinding(content_hash=...)`
directly and are fixed in Task 3. `tests/test_state.py` and
`tests/test_scan_run.py` should be fully green at this point.

- [ ] **Step 6: Commit**

```bash
git add src/plugin_scanner/scan_run.py tests/test_scan_run.py
git commit -m "feat: compute lot_tgi and detect content changes in scan_run.py; drop content-hash collision machinery"
```

---

### Task 3: Update `patch.py`, `cli.py`, `report.py` and their tests for the rename

**Files:**
- Modify: `src/plugin_scanner/cli.py`
- Modify: `src/plugin_scanner/report.py`
- Modify: `tests/test_patch.py`
- Modify: `tests/test_cli.py`
- Modify: `tests/test_report.py`

`patch.py` itself needs NO changes -- it never referenced `content_hash` for
anything except reading it off a `LotFinding` to append to
`skipped_content_hashes` in its return value. Rename that return value's
*meaning* (not necessarily its Python variable name) to track `lot_tgi`
instead, since that's what `finding.content_hash` doesn't exist as anymore.

- [ ] **Step 1: Update `patch.py`**

In `src/plugin_scanner/patch.py`, `build_patch`'s two
`skipped_content_hashes.append(finding.content_hash)` lines (and its
`skipped_content_hashes: list[str] = []` declaration, and its return type
annotation `tuple[bytes, list[str]]`) each need `finding.content_hash`
changed to `finding.lot_tgi`. The variable name `skipped_content_hashes`
can stay as-is internally (it's a local variable, not part of the public
API) or be renamed to `skipped_lot_tgis` for clarity -- prefer renaming it,
and update its two call sites in `cli.py`'s `_cmd_apply` accordingly (see
Step 2).

- [ ] **Step 2: Update `cli.py`**

- `_cmd_decide`: rename its `content_hash` argparse positional argument to
  `lot_tgi`, and its `store.decide(args.content_hash, args.decision)` call
  to `store.decide(args.lot_tgi, args.decision)`. Update the `add_argument`
  help text ("Content hash of the finding, as shown in `report` output") to
  say "TGI of the finding, as shown in `report` output".
- `_cmd_apply`: every `f.content_hash` reference (in the manifest-building
  dict, in `written_findings`/`skipped` comparisons) becomes `f.lot_tgi`.
  The manifest JSON's `"content_hash"` key becomes `"lot_tgi"`.
- Update the final stderr loop that prints skipped identifiers
  (`for content_hash in skipped: print(f"  {content_hash}", ...)`) --
  variable renamed to `lot_tgi` for clarity, output format unchanged (just
  printing the string).

- [ ] **Step 3: Update `report.py`**

In `render_report`, the line `lines.append(f"  hash: {f.content_hash}")`
becomes `lines.append(f"  tgi: {f.lot_tgi}")`.

- [ ] **Step 4: Update `tests/test_patch.py`**

Every `LotFinding(content_hash="...", ...)` call site becomes
`LotFinding(lot_tgi="...", content_fingerprint="fp", ...)` -- pick any
distinct placeholder string per test for `content_fingerprint` (its value
doesn't matter for `patch.py`'s own tests, which never call
`has_changed_fingerprint`). Every assertion on `skipped == [...]` that
checked a content-hash string now checks the corresponding `lot_tgi` value
instead (the `_astra_zeneca_finding` helper's `content_hash="abc123"`
default becomes `lot_tgi="abc123", content_fingerprint="fp"` -- the exact
string values don't matter, they're opaque test identifiers, just keep them
consistent within each test).

- [ ] **Step 5: Update `tests/test_cli.py`**

The `test_apply_writes_json_manifest_alongside_patch` test's
`LotFinding(content_hash="h1", ...)` becomes
`LotFinding(lot_tgi="h1", content_fingerprint="fp1", ...)`, and its manifest
assertion `entry["content_hash"] == "h1"` becomes `entry["lot_tgi"] == "h1"`.
Its `main(["apply", ...])`/`store.decide("h1", "approved")` calls are
unaffected (they already pass an opaque string, which now means `lot_tgi`
instead of `content_hash` but requires no code change at the call site).

- [ ] **Step 6: Update `tests/test_report.py`**

Every `LotFinding(content_hash=..., ...)` call site becomes
`LotFinding(lot_tgi=..., content_fingerprint=..., ...)`. Any assertion
checking rendered output for `"hash: "` becomes `"tgi: "`.

- [ ] **Step 7: Run the full test suite**

Run: `pytest -v`
Expected: all PASS.

- [ ] **Step 8: Commit**

```bash
git add src/plugin_scanner/patch.py src/plugin_scanner/cli.py src/plugin_scanner/report.py \
        tests/test_patch.py tests/test_cli.py tests/test_report.py
git commit -m "feat: rename content_hash references to lot_tgi across patch.py, cli.py, report.py"
```

---

### Task 4: Migrate the real database — verify on a copy first

**Files:** none (verification + real-world task)

- [ ] **Step 1: Run the full test suite one more time**

Run: `pytest -v`
Expected: all pass, 0 failures.

- [ ] **Step 2: Verify the migration against a COPY of the real database first**

```bash
cd /home/chris/Documents/sc4-irm-cam-tool
cp state.sqlite /tmp/state-migration-check.sqlite
PYTHONPATH=src python3 -c "
from pathlib import Path
from plugin_scanner.state import StateStore

before = __import__('sqlite3').connect('/tmp/state-migration-check.sqlite')
before_approved = before.execute(\"select count(*) from lots where decision='approved'\").fetchone()[0]
before_total = before.execute('select count(*) from lots').fetchone()[0]
before.close()

store = StateStore(Path('/tmp/state-migration-check.sqlite'))
after_approved = len(store.approved())
after_total = len(store._query('1=1'))

print(f'before: {before_total} total rows, {before_approved} approved')
print(f'after:  {after_total} total rows, {after_approved} approved')
assert after_approved == before_approved, 'approved count must be preserved exactly'
print('OK: approved rows preserved exactly')
"
```

Expected: `after_approved == before_approved` (should be 20, per the
verification already done during the design phase), and `after_total`
noticeably smaller than `before_total` (duplicate-TGI collapse + orphaned
NULL-TGI rows dropped).

- [ ] **Step 3: If Step 2 passes, migrate the real database**

```bash
cd /home/chris/Documents/sc4-irm-cam-tool
PYTHONPATH=src python3 -c "
from pathlib import Path
from plugin_scanner.state import StateStore
store = StateStore(Path('state.sqlite'))
print('Migrated. Approved rows:', len(store.approved()))
"
```

- [ ] **Step 4: Verify the real `apply` output is unaffected**

Run `apply` again (should be a no-op relative to what's already live, since
no findings changed decision):

```bash
PYTHONPATH=src python3 -m plugin_scanner.cli apply \
  --db state.sqlite \
  --out "/home/chris/.local/share/Steam/steamapps/compatdata/24780/pfx/drive_c/users/steamuser/Documents/SimCity 4/Plugins/901-auto-cam-irm/irm-cam-compat.dat"
```

Expected: `Wrote ... (20 of 20 approved findings included)` -- same count as
before the migration, confirming no approved decision was lost or altered.

- [ ] **Step 5: Report back to the user**

This is a human-facing summary, not something to act on further
automatically: confirm the real database migrated cleanly (row counts,
approved-count preserved), and that `901-auto-cam-irm/irm-cam-compat.dat`
still contains the same 20 entries as before. Mention that
`spar-distribution-i-ht` findings can now be treated as ordinary candidates
in future review, since the duplicate-install concern no longer applies
under TGI identity.
