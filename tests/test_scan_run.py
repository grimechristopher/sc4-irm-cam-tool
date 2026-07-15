import json
from pathlib import Path

from plugin_scanner.scan_run import run_scan
from plugin_scanner.state import StateStore

FIXTURES = Path(__file__).parent / "fixtures"


def _make_plugins_folder(tmp_path):
    plugins = tmp_path / "Plugins" / "400-industrial"
    folder = plugins / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir(parents=True)
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    return plugins.parent


def test_run_scan_never_evaluates_irms_own_packages(tmp_path):
    # memo:industrial-revolution-mod and the t-wrecks IRM addon-set packages
    # ARE IRM's own content, not third-party lots that need preparing for
    # IRM -- they must always come back not_applicable/no fix, regardless
    # of what the normal zone/stage rules would otherwise find. Reuses the
    # astra_zeneca fixture (correctly zoned, I-HT/{9} -- so under normal
    # rules it would be irm_status="ok", cam_status="candidate" since it's
    # still capped at the vanilla stage ceiling) purely as a stand-in lot,
    # labeled as if it lived inside memo:industrial-revolution-mod, to
    # prove the exclusion suppresses even a real CAM candidate. The
    # exclusion check itself is a plain set-membership test performed
    # BEFORE _evaluate_folder is ever called (see run_scan), so it can't
    # distinguish an excluded violation from an excluded candidate --
    # this fixture proves the candidate case; the violation case was
    # independently verified during code review with a synthetic record.
    from plugin_scanner.sc4pac_meta import PackageIndex

    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")
    package_index = PackageIndex({
        "400-industrial/mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac": "memo:industrial-revolution-mod",
    })

    run_scan(plugins_root, store, package_index)

    pending = store.pending()
    assert len(pending) == 1
    finding = pending[0]
    assert finding.package_name == "memo:industrial-revolution-mod"
    assert finding.irm_status == "not_applicable"
    assert finding.cam_status == "not_applicable"
    assert finding.proposed_fix is None


def test_run_scan_populates_pending_findings(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"
    store = StateStore(db_path)

    run_scan(plugins_root, store, package_index=None)

    pending = store.pending()
    assert len(pending) == 1
    finding = pending[0]
    assert finding.purpose_type == "I-HT"
    assert finding.irm_status == "ok"  # zone 9 is correct for I-HT
    assert finding.cam_status == "candidate"  # only stage 3 available so far


def test_run_scan_threads_multi_lot_bundle_true_into_finding(tmp_path):
    # Two Buildings whose names share no relationship with the LotConfig's
    # name -- correlation must refuse to guess, and that unresolved status
    # must propagate into the persisted LotFinding.
    plugins = tmp_path / "Plugins" / "400-industrial"
    folder = plugins / "some-bundle.sc4pac"
    folder.mkdir(parents=True)
    (folder / "building_a.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_8x8_building.sc4desc").read_bytes())
    (folder / "building_b.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_plain_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    plugins_root = plugins.parent
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].multi_lot_bundle == 1


def test_run_scan_threads_multi_lot_bundle_false_into_finding(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].multi_lot_bundle == 0  # single-lot fixture folder


def test_run_scan_is_idempotent_on_unchanged_files(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)
    first_pending = store.pending()

    run_scan(plugins_root, store, package_index=None)
    second_pending = store.pending()

    assert len(first_pending) == len(second_pending) == 1
    assert first_pending[0].content_fingerprint == second_pending[0].content_fingerprint


def test_run_scan_keeps_package_name_fresh_across_rescans(tmp_path):
    from plugin_scanner.sc4pac_meta import PackageIndex

    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    package_index = PackageIndex({
        "400-industrial/mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac": "mattb325:astra-zeneca-laboratory",
    })

    run_scan(plugins_root, store, package_index)
    first_pending = store.pending()
    assert first_pending[0].package_name == "mattb325:astra-zeneca-laboratory"

    run_scan(plugins_root, store, package_index)
    second_pending = store.pending()
    assert second_pending[0].package_name == "mattb325:astra-zeneca-laboratory"  # must not go None


def test_content_fingerprint_stable_across_folder_move(tmp_path):
    from plugin_scanner.scan_run import _content_fingerprint
    from plugin_scanner.scanner import scan_folder

    folder_a = tmp_path / "path-a" / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder_a.mkdir(parents=True)
    (folder_a / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder_a / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())

    folder_b = tmp_path / "path-b-different-name" / "mattb325.astra-zeneca-laboratory.standard.2.0.0.sc4pac"
    folder_b.mkdir(parents=True)
    (folder_b / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder_b / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())

    fingerprint_a = _content_fingerprint(scan_folder(folder_a)[0])
    fingerprint_b = _content_fingerprint(scan_folder(folder_b)[0])
    assert fingerprint_a == fingerprint_b


def test_run_scan_populates_growth_stage_fix_for_cam_candidate(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)

    finding = store.pending()[0]
    assert finding.cam_status == "candidate"
    fix = json.loads(finding.proposed_fix)
    assert fix["growth_stage"] == 4  # natural stage 3 (16 tiles, I-HT, 292) + 1


def test_run_scan_end_to_end_with_real_bundle_fixtures_bumps_both_siblings(tmp_path):
    # bonfolk-hosiery-shaped real fixtures: one Building, two same-stage
    # LotConfig footprint variants. Exercises run_scan's zip(records,
    # evaluations) pairing and per-record location-field persistence through
    # the actual DB layer, not just _evaluate_folder in isolation.
    plugins = tmp_path / "Plugins" / "400-industrial"
    folder = plugins / "mattb325.bonfolk-hosiery.sc4pac"
    folder.mkdir(parents=True)
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "bundle_bonfolk_building.sc4desc").read_bytes())
    (folder / "lot_3x4.SC4Lot").write_bytes((FIXTURES / "bundle_bonfolk_3x4_lot.sc4lot").read_bytes())
    (folder / "lot_5x5.SC4Lot").write_bytes((FIXTURES / "bundle_bonfolk_5x5_lot.sc4lot").read_bytes())
    plugins_root = plugins.parent
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)

    pending = store.pending()
    assert len(pending) == 2
    for finding in pending:
        assert finding.cam_status == "candidate"
        assert finding.multi_lot_bundle == 0
        fix = json.loads(finding.proposed_fix)
        assert "growth_stage" in fix
        # Location fields must be populated correctly per-record, not
        # cross-wired between the two siblings.
        assert finding.lot_config_file is not None
        assert finding.building_file is not None

    # Both siblings share one Building but must have DIFFERENT LotConfig
    # instances (they're two distinct lots), and the SAME target stage.
    instances = {f.lot_config_instance for f in pending}
    assert len(instances) == 2
    stages = {json.loads(f.proposed_fix)["growth_stage"] for f in pending}
    assert len(stages) == 1

    # The two siblings are genuinely distinct LotConfig exemplars (different
    # lot_config_instance each), so their identity (lot_tgi) is naturally
    # distinct -- no content-hash-collision disambiguation is needed anymore
    # under TGI-based identity.
    tgis = {f.lot_tgi for f in pending}
    assert len(tgis) == 2


def test_content_fingerprint_matches_the_real_already_stored_value_for_astra_zeneca(tmp_path):
    # This exact fingerprint is already live in the user's real state.sqlite
    # (as content_fingerprint, post-migration from the old content_hash
    # column) under decision='approved', with a fix already written to their
    # Plugins folder. _content_fingerprint's payload must NEVER change for
    # this record, or the already-approved/applied finding in the real
    # database would silently look "changed" and reset to pending on next
    # scan.
    from plugin_scanner.scan_run import _content_fingerprint
    from plugin_scanner.scanner import scan_folder

    plugins_root = _make_plugins_folder(tmp_path)
    folder = plugins_root / "400-industrial" / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"

    assert _content_fingerprint(scan_folder(folder)[0]) == (
        "a0785e10401d115a795fea7a2fe08c4e12306122f1e60633c1f2d13cbd60a705"
    )


def test_evaluate_folder_marks_ploppable_lot_not_applicable_for_irm_and_cam():
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    record = LotRecord(
        folder=Path("/fake"), purpose="I-HT", capacity=100,
        growth_stage=255, zone_types={15}, occupant_size=(10.0, 10.0, 10.0),
        tiles=1, multi_lot_bundle=False,
        lot_config_file=Path("/fake/l.SC4Lot"), lot_config_group=0x1, lot_config_instance=0x2,
        building_file=Path("/fake/b.SC4Desc"), building_group=0x3, building_instance=0x4,
    )
    irm_status, cam_status, proposed_fix = _evaluate_folder([record])[0]
    assert irm_status == "not_applicable"
    assert cam_status == "not_applicable"
    assert proposed_fix is None


def test_evaluate_folder_marks_im_ploppable_lot_not_applicable_for_cam():
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    record = LotRecord(
        folder=Path("/fake"), purpose="I-M", capacity=100,
        growth_stage=1, zone_types={15}, occupant_size=(10.0, 10.0, 10.0),
        tiles=1, multi_lot_bundle=False,
        lot_config_file=Path("/fake/l.SC4Lot"), lot_config_group=0x1, lot_config_instance=0x2,
        building_file=Path("/fake/b.SC4Desc"), building_group=0x3, building_instance=0x4,
    )
    irm_status, cam_status, proposed_fix = _evaluate_folder([record])[0]
    assert cam_status == "not_applicable"
    assert proposed_fix is None


def test_evaluate_folder_bumps_same_stage_siblings_together():
    # bonfolk-hosiery-shaped scenario: one Building, two LotConfigs at the
    # same current stage (3) with different footprints (12 and 25 tiles).
    # Both must be bumped together; capacity comes from the LARGER sibling.
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    building = ("/pkg/building.SC4Desc", 0x1, 0x2)
    small = LotRecord(
        folder=Path("/pkg"), purpose="I-M", capacity=400, growth_stage=3,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=12,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/small.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=Path(building[0]), building_group=building[1], building_instance=building[2],
    )
    large = LotRecord(
        folder=Path("/pkg"), purpose="I-M", capacity=400, growth_stage=3,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=25,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/large.SC4Lot"), lot_config_group=0x20, lot_config_instance=0x21,
        building_file=Path(building[0]), building_group=building[1], building_instance=building[2],
    )

    results = _evaluate_folder([small, large])
    assert len(results) == 2
    for (irm_status, cam_status, proposed_fix) in results:
        assert cam_status == "candidate"
        assert proposed_fix["growth_stage"] == 4  # natural_stage from 25 tiles + 1

    # Both siblings get the SAME target stage, computed from the larger one.
    from plugin_scanner.rules import natural_stage, cam_target_stage
    expected_stage = cam_target_stage(natural_stage("I-M", 25, 400))
    assert results[0][2]["growth_stage"] == expected_stage
    assert results[1][2]["growth_stage"] == expected_stage


def test_evaluate_folder_leaves_lower_stage_sibling_untouched():
    # maxs-microchips-shaped scenario: one Building shared by a stage-2
    # LotConfig and a stage-3 LotConfig. Only the stage-3 one should be
    # touched; the stage-2 one must come back with cam_status "ok" and no
    # proposed_fix, even though it shares a Building with the one that IS
    # being bumped.
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    building = ("/pkg/building.SC4Desc", 0x1, 0x2)
    stage2 = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=780, growth_stage=2,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=64,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/s2.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=Path(building[0]), building_group=building[1], building_instance=building[2],
    )
    stage3 = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=780, growth_stage=3,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=36,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/s3.SC4Lot"), lot_config_group=0x20, lot_config_instance=0x21,
        building_file=Path(building[0]), building_group=building[1], building_instance=building[2],
    )

    results = _evaluate_folder([stage2, stage3])
    stage2_result, stage3_result = results

    assert stage2_result[1] == "ok"
    assert stage2_result[2] is None

    assert stage3_result[1] == "candidate"
    assert stage3_result[2]["growth_stage"] is not None


def test_evaluate_folder_two_building_family_only_touches_top():
    # havoc-bioenhancements-shaped scenario: two DIFFERENT Buildings, one per
    # stage. Only the top-stage pair gets touched.
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    stage2 = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=1120, growth_stage=2,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=64,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/s2.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=Path("/pkg/b1.SC4Desc"), building_group=0x30, building_instance=0x31,
    )
    stage3 = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=468, growth_stage=3,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=25,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/s3.SC4Lot"), lot_config_group=0x20, lot_config_instance=0x21,
        building_file=Path("/pkg/b2.SC4Desc"), building_group=0x40, building_instance=0x41,
    )

    results = _evaluate_folder([stage2, stage3])
    stage2_result, stage3_result = results

    assert stage2_result[1] == "ok"
    assert stage2_result[2] is None
    assert stage3_result[1] == "candidate"
    assert stage3_result[2]["growth_stage"] is not None


def test_evaluate_folder_unresolved_record_is_not_applicable():
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    unresolved = LotRecord(
        folder=Path("/pkg"), purpose=None, capacity=None, growth_stage=3,
        zone_types={9}, occupant_size=None, tiles=None, multi_lot_bundle=True,
        lot_config_file=Path("/pkg/l.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=None, building_group=None, building_instance=None,
    )
    irm_status, cam_status, proposed_fix = _evaluate_folder([unresolved])[0]
    assert cam_status == "not_applicable"
    assert proposed_fix is None


def test_evaluate_folder_already_camified_family_stays_ok():
    # A family whose top stage is already above the vanilla cap (>3) must not
    # get bumped again on a re-scan -- no ping-ponging.
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    already_fixed = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=1500, growth_stage=4,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=64,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/l.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=Path("/pkg/b.SC4Desc"), building_group=0x30, building_instance=0x31,
    )
    irm_status, cam_status, proposed_fix = _evaluate_folder([already_fixed])[0]
    assert cam_status == "ok"
    assert proposed_fix is None


def test_run_scan_uses_lot_tgi_not_content_hash(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].lot_tgi == "a8fbd372:3d5e601c"  # Astra Zeneca's real LotConfig TGI


def test_run_scan_resets_approved_decision_when_content_changes(tmp_path):
    # Simulate a mod update: scan once, approve, then simulate "this TGI's
    # content used to be different" by directly poisoning the stored
    # fingerprint (cheaper and more reliable than fabricating a second real
    # fixture file with genuinely different stats) -- equivalent to what a
    # real changed file would produce on the next scan, since run_scan
    # always recomputes the real fingerprint fresh from the actual file.
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")
    run_scan(plugins_root, store, package_index=None)
    tgi = store.pending()[0].lot_tgi
    store.decide(tgi, "approved")

    store._conn.execute(
        "UPDATE lots SET content_fingerprint = 'deliberately-stale' WHERE lot_tgi = ?", (tgi,)
    )
    store._conn.commit()

    run_scan(plugins_root, store, package_index=None)

    row = store._query(f"lot_tgi = '{tgi}'")[0]
    assert row.decision == "pending", "changed content must reset an existing approval"
    assert row.content_fingerprint != "deliberately-stale"


def test_run_scan_preserves_approved_decision_when_content_unchanged(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")
    run_scan(plugins_root, store, package_index=None)
    tgi = store.pending()[0].lot_tgi
    store.decide(tgi, "approved")

    run_scan(plugins_root, store, package_index=None)  # re-scan, nothing changed

    row = store._query(f"lot_tgi = '{tgi}'")[0]
    assert row.decision == "approved", "an unchanged re-scan must not disturb an existing approval"
