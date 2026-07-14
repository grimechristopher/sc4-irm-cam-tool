import json
from pathlib import Path

import pytest

from plugin_scanner.cli import main

FIXTURES = Path(__file__).parent / "fixtures"


def _make_plugins_folder(tmp_path):
    plugins = tmp_path / "Plugins" / "400-industrial"
    folder = plugins / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir(parents=True)
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    return plugins.parent


def test_scan_then_report_shows_finding(tmp_path, capsys):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"

    main(["scan", "--plugins", str(plugins_root), "--db", str(db_path)])
    main(["report", "--db", str(db_path)])

    captured = capsys.readouterr()
    assert "I-HT" in captured.out
    assert "CAM: candidate" in captured.out


def test_decide_and_apply_writes_patch_file(tmp_path, capsys):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"
    patch_path = tmp_path / "irm-cam-compat.dat"

    main(["scan", "--plugins", str(plugins_root), "--db", str(db_path)])

    from plugin_scanner.state import StateStore
    store = StateStore(db_path)
    content_hash = store.pending()[0].content_hash

    main(["decide", "--db", str(db_path), content_hash, "approved"])
    main(["apply", "--db", str(db_path), "--out", str(patch_path)])

    assert patch_path.exists()


def test_report_on_nonexistent_db_errors_clearly(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main(["report", "--db", str(tmp_path / "does-not-exist.sqlite")])
    captured = capsys.readouterr()
    assert "does not exist" in captured.err


def test_decide_on_nonexistent_db_errors_clearly(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main(["decide", "--db", str(tmp_path / "does-not-exist.sqlite"), "somehash", "approved"])
    captured = capsys.readouterr()
    assert "does not exist" in captured.err


def test_apply_on_nonexistent_db_errors_clearly(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main(["apply", "--db", str(tmp_path / "does-not-exist.sqlite"), "--out", str(tmp_path / "out.dat")])
    captured = capsys.readouterr()
    assert "does not exist" in captured.err


def test_decide_on_unknown_hash_errors_clearly(tmp_path, capsys):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"
    main(["scan", "--plugins", str(plugins_root), "--db", str(db_path)])
    with pytest.raises(SystemExit):
        main(["decide", "--db", str(db_path), "not-a-real-hash", "approved"])
    captured = capsys.readouterr()
    assert "no finding with hash" in captured.err


def test_apply_reports_how_many_approved_findings_were_included(tmp_path, capsys):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"
    patch_path = tmp_path / "irm-cam-compat.dat"

    main(["scan", "--plugins", str(plugins_root), "--db", str(db_path)])

    from plugin_scanner.state import StateStore
    store = StateStore(db_path)
    content_hash = store.pending()[0].content_hash

    main(["decide", "--db", str(db_path), content_hash, "approved"])
    main(["apply", "--db", str(db_path), "--out", str(patch_path)])

    captured = capsys.readouterr()
    assert "(1 of 1 approved findings included)" in captured.out


def test_apply_with_no_approved_findings_warns(tmp_path, capsys):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"
    main(["scan", "--plugins", str(plugins_root), "--db", str(db_path)])
    main(["apply", "--db", str(db_path), "--out", str(tmp_path / "out.dat")])
    captured = capsys.readouterr()
    assert "no approved findings" in captured.err


def test_apply_writes_json_manifest_alongside_patch(tmp_path):
    from plugin_scanner.cli import main
    from plugin_scanner.state import StateStore, LotFinding

    db_path = tmp_path / "state.sqlite"
    store = StateStore(db_path)
    store.upsert(LotFinding(
        content_hash="h1", file_path="/pkg", package_name="test:pkg",
        lot_name=None, purpose_type="I-D", tiles=16, current_stage=1,
        current_capacity=20, current_zone_types="9", irm_status="violation",
        cam_status="not_applicable", proposed_fix='{"zone_types": [8]}',
        lot_config_file=str(Path(__file__).parent / "fixtures" / "astra_zeneca_lot.sc4lot"),
        lot_config_group=0xA8FBD372, lot_config_instance=0x3D5E601C,
        building_file=str(Path(__file__).parent / "fixtures" / "astra_zeneca_building.sc4desc"),
        building_group=0x3EC1DB6A, building_instance=0x3D5E6009,
    ))
    store.decide("h1", "approved")

    out_path = tmp_path / "irm-cam-compat.dat"
    main(["apply", "--db", str(db_path), "--out", str(out_path)])

    manifest_path = tmp_path / "irm-cam-compat.manifest.json"
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text())
    assert len(manifest["entries"]) == 1
    entry = manifest["entries"][0]
    assert entry["content_hash"] == "h1"
    assert entry["package_name"] == "test:pkg"
    assert entry["fix"] == {"zone_types": [8]}
    assert entry["lot_config_group"] == 0xA8FBD372
    assert entry["lot_config_instance"] == 0x3D5E601C
    assert entry["building_group"] == 0x3EC1DB6A
    assert entry["building_instance"] == 0x3D5E6009


def test_scan_on_nonexistent_plugins_path_errors_clearly(tmp_path, capsys):
    with pytest.raises(SystemExit):
        main(["scan", "--plugins", str(tmp_path / "nope"), "--db", str(tmp_path / "state.sqlite")])
    captured = capsys.readouterr()
    assert "does not exist" in captured.err


def test_scan_on_missing_db_parent_dir_errors_clearly(tmp_path, capsys):
    plugins_root = _make_plugins_folder(tmp_path)
    bad_db_path = tmp_path / "nonexistent-dir" / "state.sqlite"
    with pytest.raises(SystemExit):
        main(["scan", "--plugins", str(plugins_root), "--db", str(bad_db_path)])
    captured = capsys.readouterr()
    assert "does not exist" in captured.err.lower() or "parent directory" in captured.err.lower()


def test_apply_on_missing_out_parent_dir_errors_clearly(tmp_path, capsys):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"
    main(["scan", "--plugins", str(plugins_root), "--db", str(db_path)])

    from plugin_scanner.state import StateStore
    store = StateStore(db_path)
    content_hash = store.pending()[0].content_hash
    main(["decide", "--db", str(db_path), content_hash, "approved"])

    bad_out_path = tmp_path / "nonexistent-dir" / "out.dat"
    with pytest.raises(SystemExit):
        main(["apply", "--db", str(db_path), "--out", str(bad_out_path)])
    captured = capsys.readouterr()
    assert "parent directory" in captured.err.lower()
