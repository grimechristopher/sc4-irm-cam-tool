from pathlib import Path

import pytest

from plugin_scanner.constants import PROP_CAPACITY_SATISFIED, PROP_PURPOSE
from plugin_scanner.dbpf.container import EXEMPLAR_TYPE, read_index, write_dbpf
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.dbpf.exemplar import Property, serialize_text
from plugin_scanner.scanner import scan_folder

FIXTURES = Path(__file__).parent / "fixtures"


def test_tiles_from_lot_size_property_preferred_over_occupant_size_heuristic():
    from plugin_scanner.scanner import _tiles_from_lot_size

    folder_props = {}
    # Simulate a LotConfigurations exemplar's parsed properties directly --
    # this is a pure function test, no DBPF file needed.
    from plugin_scanner.dbpf.exemplar import Property
    from plugin_scanner.constants import PROP_LOT_SIZE

    props = {
        PROP_LOT_SIZE: Property(id=PROP_LOT_SIZE, name="LotConfigPropertySize", type="Uint8", values=[8, 8], is_array=True),
    }
    assert _tiles_from_lot_size(props) == 64


def test_tiles_from_lot_size_property_missing_returns_none():
    from plugin_scanner.scanner import _tiles_from_lot_size

    assert _tiles_from_lot_size({}) is None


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


def test_scan_folder_finds_bare_dat_file(tmp_path):
    # .dat is historically the single most common SC4 plugin file extension
    # (many mods ship as one bare .dat DBPF file) -- the scanner must not
    # skip it just because it lacks a more "descriptive" extension.
    folder = tmp_path / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir()
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.dat").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 1
    r = records[0]
    assert r.purpose == "I-HT"
    assert r.capacity == 292
    assert r.growth_stage == 3
    assert r.zone_types == {9}
    assert r.tiles == 16
    assert r.occupant_size == (61.2313, 18.7903, 63.129)
    assert r.multi_lot_bundle is False


def test_scan_folder_skips_non_dbpf_files(tmp_path):
    folder = tmp_path / "some.sc4pac"
    folder.mkdir()
    (folder / "readme.txt").write_text("not a dbpf file")
    assert scan_folder(folder) == []


def test_scan_folder_skips_unreadable_file_and_keeps_valid_record(tmp_path):
    # A locked/permission-denied file (a real risk running against a
    # Proton/Windows game install) must not crash the whole scan -- it
    # should be skipped like any other per-file parse failure, and the
    # valid sibling record should still come back.
    folder = tmp_path / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir()
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    unreadable = folder / "locked.dat"
    unreadable.write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    unreadable.chmod(0o000)

    try:
        records = scan_folder(folder)
    finally:
        unreadable.chmod(0o644)

    assert len(records) == 1
    r = records[0]
    assert r.purpose == "I-HT"
    assert r.capacity == 292
    assert r.growth_stage == 3
    assert r.zone_types == {9}


def _malformed_recognized_exemplar_dbpf() -> bytes:
    # Payload starts with a recognized text-exemplar magic (so read_exemplar
    # commits to parse_text) but contains a garbage property line with no
    # "=", which parse_text can't split -- a "malformed-but-recognized"
    # exemplar per entry_reader.py's docstring.
    payload = b"EQZT1###\r\nnot a valid property line at all\r\n"
    return write_dbpf([(EXEMPLAR_TYPE, 0, 0, payload)])


def test_malformed_recognized_exemplar_raises_valueerror_directly():
    # Confirms the fixture built above is actually malformed-but-recognized,
    # i.e. it reaches parse_text and blows up there, rather than being
    # silently skipped earlier (e.g. as a non-exemplar or undecodable entry).
    data = _malformed_recognized_exemplar_dbpf()
    entry = read_index(data)[0]
    with pytest.raises(ValueError):
        read_exemplar(data, entry)


def test_scan_folder_skips_one_corrupt_exemplar_and_keeps_valid_record(tmp_path):
    # One bad exemplar anywhere in the scanned tree must not take down the
    # whole scan_folder call -- a valid sibling file's record should still
    # come back.
    folder = tmp_path / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir()
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    (folder / "corrupt.SC4Desc").write_bytes(_malformed_recognized_exemplar_dbpf())

    records = scan_folder(folder)

    assert len(records) == 1
    r = records[0]
    assert r.purpose == "I-HT"
    assert r.capacity == 292
    assert r.growth_stage == 3
    assert r.zone_types == {9}


def _malformed_building_missing_occupant_size_dbpf() -> bytes:
    # A Building exemplar that has Purpose and Capacity Satisfied (so
    # scan_folder recognizes it as a building and starts extracting building
    # fields) but is missing Occupant Size entirely -- the
    # `w, h, d = props[PROP_OCCUPANT_SIZE].values` line in scan_folder must
    # raise KeyError partway through the per-entry extraction.
    props = {
        PROP_PURPOSE: Property(id=PROP_PURPOSE, name="Purpose", type="Uint8", values=[8], is_array=False),
        PROP_CAPACITY_SATISFIED: Property(
            id=PROP_CAPACITY_SATISFIED, name="Capacity Satisfied", type="Uint32",
            values=[0x00004400, 291], is_array=True,
        ),
    }
    payload = serialize_text(props)
    return write_dbpf([(EXEMPLAR_TYPE, 0, 0, payload)])


def test_scan_folder_ignores_malformed_building_missing_occupant_size(tmp_path):
    # Reviewer-reported bug: a corrupt entry that has Purpose/Capacity
    # Satisfied but fails partway through (here, on Occupant Size) must not
    # partially commit those earlier fields to the shared accumulators.
    # Before the fix this produced capacity=291 (leaked from the corrupt
    # entry) and multi_lot_bundle=True (building_seen incremented twice)
    # instead of the real fixture's capacity=292 and multi_lot_bundle=False.
    folder = tmp_path / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir()
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    (folder / "corrupt_building.SC4Desc").write_bytes(_malformed_building_missing_occupant_size_dbpf())

    records = scan_folder(folder)

    assert len(records) == 1
    r = records[0]
    assert r.purpose == "I-HT"
    assert r.capacity == 292
    assert r.growth_stage == 3
    assert r.zone_types == {9}
    assert r.occupant_size == (61.2313, 18.7903, 63.129)
    assert r.multi_lot_bundle is False
