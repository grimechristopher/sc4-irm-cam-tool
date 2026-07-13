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
