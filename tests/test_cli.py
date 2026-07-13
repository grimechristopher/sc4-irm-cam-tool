from pathlib import Path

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
