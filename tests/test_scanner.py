from pathlib import Path

from plugin_scanner.scanner import scan_folder

FIXTURES = Path(__file__).parent / "fixtures"


def test_scan_folder_finds_astra_zeneca_lot(tmp_path):
    # Lay out fixtures like a real sc4pac package folder.
    folder = tmp_path / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir()
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 1
    r = records[0]
    assert r.purpose == "I-HT"
    assert r.capacity == 292
    assert r.growth_stage == 3
    assert r.zone_types == {9}
    assert r.tiles == 16  # 4x4 lot — see Task 11 for where tiles comes from
    assert r.occupant_size == (61.2313, 18.7903, 63.129)
    assert r.multi_lot_bundle is False


def test_scan_folder_skips_non_dbpf_files(tmp_path):
    folder = tmp_path / "some.sc4pac"
    folder.mkdir()
    (folder / "readme.txt").write_text("not a dbpf file")
    assert scan_folder(folder) == []
