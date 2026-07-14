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
    assert first_pending[0].content_hash == second_pending[0].content_hash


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


def test_content_hash_stable_across_folder_move(tmp_path):
    from plugin_scanner.scan_run import _content_hash
    from plugin_scanner.scanner import scan_folder

    folder_a = tmp_path / "path-a" / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder_a.mkdir(parents=True)
    (folder_a / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder_a / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())

    folder_b = tmp_path / "path-b-different-name" / "mattb325.astra-zeneca-laboratory.standard.2.0.0.sc4pac"
    folder_b.mkdir(parents=True)
    (folder_b / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder_b / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())

    hash_a = _content_hash(scan_folder(folder_a)[0])
    hash_b = _content_hash(scan_folder(folder_b)[0])
    assert hash_a == hash_b


def test_run_scan_populates_growth_stage_fix_for_cam_candidate(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)

    finding = store.pending()[0]
    assert finding.cam_status == "candidate"
    fix = json.loads(finding.proposed_fix)
    assert fix["growth_stage"] == 4  # natural stage 3 (16 tiles, I-HT, 292) + 1


def test_evaluate_marks_ploppable_lot_not_applicable_for_irm_and_cam():
    from plugin_scanner.scan_run import _evaluate
    from plugin_scanner.scanner import LotRecord
    from pathlib import Path

    record = LotRecord(
        folder=Path("/fake"), purpose="I-HT", capacity=100,
        growth_stage=255, zone_types={15}, occupant_size=(10.0, 10.0, 10.0),
        tiles=1, multi_lot_bundle=False,
        lot_config_file=Path("/fake/lot.SC4Lot"), lot_config_group=0, lot_config_instance=0,
        building_file=Path("/fake/building.SC4Desc"), building_group=0, building_instance=0,
    )
    irm_status, cam_status, proposed_fix = _evaluate(record)
    assert irm_status == "not_applicable"
    assert cam_status == "not_applicable"
    assert proposed_fix is None


def test_evaluate_marks_im_ploppable_lot_not_applicable_for_cam():
    # I-M has no IRM check at all (irm_violation never flags it), so before
    # e8ecbf6 this was the most acute form of the bug: an I-M lot with
    # ploppable zone_types={15} had zero guard anywhere and could still be
    # evaluated for CAM candidacy purely from growth_stage. This locks in
    # the fix for that specific path.
    from plugin_scanner.scan_run import _evaluate
    from plugin_scanner.scanner import LotRecord
    from pathlib import Path

    record = LotRecord(
        folder=Path("/fake"), purpose="I-M", capacity=100,
        growth_stage=1, zone_types={15}, occupant_size=(10.0, 10.0, 10.0),
        tiles=1, multi_lot_bundle=False,
        lot_config_file=Path("/fake/lot.SC4Lot"), lot_config_group=0, lot_config_instance=0,
        building_file=Path("/fake/building.SC4Desc"), building_group=0, building_instance=0,
    )
    irm_status, cam_status, proposed_fix = _evaluate(record)
    assert cam_status == "not_applicable"
    assert proposed_fix is None
