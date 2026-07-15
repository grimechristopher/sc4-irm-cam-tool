from pathlib import Path

from plugin_scanner.state import StateStore, LotFinding


def test_multi_lot_bundle_round_trips_through_db(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        lot_tgi="abc123", content_fingerprint="fp1", file_path="/x", package_name=None, lot_name=None,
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
        lot_tgi="def456", content_fingerprint="fp1", file_path="/y", package_name=None, lot_name=None,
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
        lot_tgi="abc123", content_fingerprint="fp1", file_path="/x", package_name=None, lot_name=None,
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


def test_decide_on_unknown_tgi_returns_false(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    result = store.decide("does-not-exist", "approved")
    assert result is False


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
