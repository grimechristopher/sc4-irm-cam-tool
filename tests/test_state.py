from pathlib import Path

from plugin_scanner.state import StateStore, LotFinding


def test_upsert_and_query_pending(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="abc123",
        file_path="/plugins/foo.sc4pac",
        package_name="mattb325:foo",
        lot_name="Foo",
        purpose_type="I-HT",
        tiles=16,
        current_stage=3,
        current_capacity=292,
        current_zone_types="9",
        irm_status="ok",
        cam_status="candidate",
        proposed_fix='{"target_stage": 5}',
    )
    store.upsert(finding)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].content_hash == "abc123"
    assert pending[0].decision == "pending"


def test_upsert_same_hash_is_idempotent_and_skips_reasoning(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="abc123", file_path="/x", package_name=None, lot_name=None,
        purpose_type="I-D", tiles=1, current_stage=1, current_capacity=5,
        current_zone_types="8", irm_status="ok", cam_status="not_applicable",
        proposed_fix=None,
    )
    store.upsert(finding)
    assert store.has_seen("abc123") is True
    assert store.has_seen("unknown") is False


def test_upsert_same_hash_updates_package_name_and_file_path(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="abc123", file_path="/old/path", package_name="old:name",
        lot_name=None, purpose_type="I-D", tiles=1, current_stage=1,
        current_capacity=5, current_zone_types="8", irm_status="ok",
        cam_status="not_applicable", proposed_fix=None,
    )
    store.upsert(finding)

    updated = LotFinding(
        content_hash="abc123", file_path="/new/path", package_name="new:name",
        lot_name=None, purpose_type="I-D", tiles=1, current_stage=1,
        current_capacity=5, current_zone_types="8", irm_status="ok",
        cam_status="not_applicable", proposed_fix=None,
    )
    store.upsert(updated)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].file_path == "/new/path"
    assert pending[0].package_name == "new:name"


def test_upsert_same_hash_does_not_overwrite_reasoning_fields(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="abc123", file_path="/x", package_name=None, lot_name=None,
        purpose_type="I-D", tiles=1, current_stage=1, current_capacity=5,
        current_zone_types="8", irm_status="ok", cam_status="not_applicable",
        proposed_fix=None,
    )
    store.upsert(finding)

    conflicting = LotFinding(
        content_hash="abc123", file_path="/x", package_name=None, lot_name=None,
        purpose_type="I-D", tiles=1, current_stage=1, current_capacity=5,
        current_zone_types="8", irm_status="violation", cam_status="candidate",
        proposed_fix='{"should": "not appear"}',
    )
    store.upsert(conflicting)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].irm_status == "ok"
    assert pending[0].cam_status == "not_applicable"
    assert pending[0].proposed_fix is None


def test_multi_lot_bundle_round_trips_through_db(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="abc123", file_path="/x", package_name=None, lot_name=None,
        purpose_type="I-HT", tiles=16, current_stage=3, current_capacity=292,
        current_zone_types="9", irm_status="ok", cam_status="candidate",
        proposed_fix=None, multi_lot_bundle=1,
    )
    store.upsert(finding)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].multi_lot_bundle == 1


def test_multi_lot_bundle_defaults_to_zero(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="def456", file_path="/y", package_name=None, lot_name=None,
        purpose_type="I-D", tiles=1, current_stage=1, current_capacity=5,
        current_zone_types="8", irm_status="ok", cam_status="not_applicable",
        proposed_fix=None,
    )
    store.upsert(finding)

    pending = store.pending()
    assert pending[0].multi_lot_bundle == 0


def test_decide_updates_decision(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="abc123", file_path="/x", package_name=None, lot_name=None,
        purpose_type="I-D", tiles=1, current_stage=1, current_capacity=5,
        current_zone_types="7", irm_status="violation", cam_status="not_applicable",
        proposed_fix='{"zone_types": [8]}',
    )
    store.upsert(finding)
    result = store.decide("abc123", "approved")
    approved = store.approved()
    assert len(approved) == 1
    assert approved[0].decision == "approved"
    assert result is True


def test_decide_on_unknown_hash_returns_false(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    result = store.decide("does-not-exist", "approved")
    assert result is False


def test_migration_adds_new_columns_to_pre_existing_db(tmp_path):
    # A database created by the TRUE genesis version of this tool (commit
    # 3da4d78 -- before even multi_lot_bundle existed, let alone the
    # location columns) must not break when opened by the new code -- every
    # missing column gets added in place, existing rows keep their data.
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
            decision TEXT NOT NULL DEFAULT 'pending',
            first_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
            last_scanned_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    conn.execute(
        "INSERT INTO lots (content_hash, file_path, decision) VALUES ('old1', '/some/path', 'approved')"
    )
    conn.commit()
    conn.close()

    store = StateStore(db_path)  # must not raise
    approved = store.approved()
    assert len(approved) == 1
    assert approved[0].content_hash == "old1"
    assert approved[0].lot_config_file is None  # new column, no data yet, but present
    assert approved[0].multi_lot_bundle == 0  # migrated column defaults sensibly

    # A subsequent upsert (e.g. a re-scan) must also succeed against the
    # migrated schema -- this is what actually raised OperationalError
    # before multi_lot_bundle was added to _MIGRATION_COLUMNS.
    finding = LotFinding(
        content_hash="old1", file_path="/some/path", package_name=None, lot_name=None,
        purpose_type="I-D", tiles=1, current_stage=1, current_capacity=5,
        current_zone_types="8", irm_status=None, cam_status=None, proposed_fix=None,
    )
    store.upsert(finding)
    approved = store.approved()
    assert len(approved) == 1
    assert approved[0].decision == "approved"  # untouched by the re-scan


def test_upsert_refreshes_location_fields_on_rescan_without_touching_decision():
    store = StateStore(Path(":memory:"))
    finding_v1 = LotFinding(
        content_hash="h1", file_path="/a", package_name=None, lot_name=None,
        purpose_type="I-HT", tiles=16, current_stage=3, current_capacity=292,
        current_zone_types="9", irm_status="ok", cam_status="candidate",
        proposed_fix='{"growth_stage": 4}',
        lot_config_file="/a/lot.SC4Lot", lot_config_group=1, lot_config_instance=2,
        building_file="/a/building.SC4Desc", building_group=3, building_instance=4,
    )
    store.upsert(finding_v1)
    store.decide("h1", "approved")

    # Re-scan: same hash, but the package got reinstalled at a new path, so
    # every location field is different this time. irm/cam/proposed_fix are
    # passed as None, matching how scan_run.py calls upsert for an
    # already-seen hash (never re-reasons about an already-decided finding).
    finding_v2 = LotFinding(
        content_hash="h1", file_path="/b", package_name=None, lot_name=None,
        purpose_type="I-HT", tiles=16, current_stage=3, current_capacity=292,
        current_zone_types="9", irm_status=None, cam_status=None, proposed_fix=None,
        lot_config_file="/b/lot.SC4Lot", lot_config_group=1, lot_config_instance=2,
        building_file="/b/building.SC4Desc", building_group=3, building_instance=4,
    )
    store.upsert(finding_v2)

    rows = store._query("content_hash = 'h1'")
    assert len(rows) == 1
    row = rows[0]
    assert row.lot_config_file == "/b/lot.SC4Lot"  # refreshed
    assert row.decision == "approved"  # untouched
    assert row.cam_status == "candidate"  # untouched, NOT nulled out by the None passed above
    assert row.proposed_fix == '{"growth_stage": 4}'  # untouched
