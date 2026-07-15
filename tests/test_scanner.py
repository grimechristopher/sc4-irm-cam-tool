from pathlib import Path

import pytest

from plugin_scanner.constants import (
    PROP_CAPACITY_SATISFIED,
    PROP_EXEMPLAR_NAME,
    PROP_OCCUPANT_SIZE,
    PROP_PURPOSE,
    PROP_ZONE_TYPES,
)
from plugin_scanner.dbpf.container import EXEMPLAR_TYPE, read_index, write_dbpf
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.dbpf.exemplar import Property, serialize_text
from plugin_scanner.scanner import scan_folder

FIXTURES = Path(__file__).parent / "fixtures"


def test_tiles_from_lot_size_property_preferred_over_occupant_size_heuristic():
    from plugin_scanner.scanner import _tiles_from_lot_size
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


def test_scan_folder_single_building_multiple_lotconfigs_all_resolved(tmp_path):
    # bonfolk-hosiery: one Building, two LotConfig footprint variants at the
    # same stage. No ambiguity possible -- there's only one Building.
    folder = tmp_path / "mattb325.bonfolk-hosiery.sc4pac"
    folder.mkdir()
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "bundle_bonfolk_building.sc4desc").read_bytes())
    (folder / "lot_3x4.SC4Lot").write_bytes((FIXTURES / "bundle_bonfolk_3x4_lot.sc4lot").read_bytes())
    (folder / "lot_5x5.SC4Lot").write_bytes((FIXTURES / "bundle_bonfolk_5x5_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 2
    for r in records:
        assert r.multi_lot_bundle is False, "single Building means correlation is never ambiguous"
        assert r.purpose == "I-M"
        assert r.building_file is not None

    tiles = sorted(r.tiles for r in records)
    assert tiles == [12, 25]  # 3x4 and 5x5


def test_scan_folder_correlates_two_buildings_by_exemplar_name(tmp_path):
    # havoc-bioenhancements: two Buildings, each with its own dedicated
    # LotConfig. Must correlate the "(8x8)" pair together and the plain pair
    # together, not cross-wire them.
    folder = tmp_path / "mattb325.havoc-bioenhancements.sc4pac"
    folder.mkdir()
    (folder / "building_8x8.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_8x8_building.sc4desc").read_bytes())
    (folder / "building_plain.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_plain_building.sc4desc").read_bytes())
    (folder / "lot_8x8.SC4Lot").write_bytes((FIXTURES / "bundle_havoc_bio_8x8_lot.sc4lot").read_bytes())
    (folder / "lot_5x5.SC4Lot").write_bytes((FIXTURES / "bundle_havoc_bio_5x5_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 2
    by_tiles = {r.tiles: r for r in records}
    assert set(by_tiles) == {64, 25}  # 8x8 and 5x5

    eight_by_eight = by_tiles[64]
    assert eight_by_eight.growth_stage == 2
    assert eight_by_eight.capacity == 1120  # the (8x8) building's own capacity
    assert eight_by_eight.multi_lot_bundle is False

    five_by_five = by_tiles[25]
    assert five_by_five.growth_stage == 3
    assert five_by_five.capacity == 468  # the plain building's own capacity, NOT 1120
    assert five_by_five.multi_lot_bundle is False


def test_scan_folder_orphan_building_never_emitted(tmp_path):
    # old-timber-warehouses: two Buildings, but only "Baldersons" has any
    # LotConfig referencing it in this folder. "Metalsmiths_sterling" must
    # never appear in the output at all -- nothing points at it.
    folder = tmp_path / "mattb325.old-timber-warehouses.sc4pac"
    folder.mkdir()
    (folder / "baldersons.SC4Desc").write_bytes((FIXTURES / "bundle_baldersons_building.sc4desc").read_bytes())
    (folder / "metalsmiths.SC4Desc").write_bytes((FIXTURES / "bundle_metalsmiths_orphan_building.sc4desc").read_bytes())
    (folder / "lot_3x3.SC4Lot").write_bytes((FIXTURES / "bundle_baldersons_3x3_lot.sc4lot").read_bytes())
    (folder / "lot_4x4.SC4Lot").write_bytes((FIXTURES / "bundle_baldersons_4x4_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 2
    assert all(r.purpose is not None for r in records), "both lots correlate to Baldersons, not the orphan"
    tiles = sorted(r.tiles for r in records)
    assert tiles == [9, 16]  # 3x3 and 4x4


def test_scan_folder_unresolved_correlation_flagged_bundle(tmp_path):
    # Two Buildings whose names share no substring relationship with either
    # LotConfig's name -- correlation must refuse to guess.
    folder = tmp_path / "ambiguous.sc4pac"
    folder.mkdir()
    (folder / "building_a.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_8x8_building.sc4desc").read_bytes())
    (folder / "building_b.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_plain_building.sc4desc").read_bytes())
    # Neither building's exemplar name ("Mattb325_HavocBio(8x8)" / "Mattb325_HavocBio")
    # appears in this unrelated LotConfig's name.
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 1
    assert records[0].multi_lot_bundle is True
    assert records[0].purpose is None
    assert records[0].building_file is None


def test_scan_folder_correlates_self_contained_files_immediately(tmp_path):
    # gascooker:industrial-compilation-shaped scenario: many unrelated
    # buildings pooled in one folder (simulated here by copying two
    # unrelated self-contained files into the same folder, each already
    # pairing its own Building with its own LotConfig inside one file).
    # Neither building's name is a substring of the other lot's name, so
    # the OLD folder-wide name-matching fallback would correctly refuse to
    # guess -- the same-file check must resolve both without ever needing
    # that fallback.
    folder = tmp_path / "gascooker.industrial-compilation.sc4pac"
    folder.mkdir()
    (folder / "flour_power_baker.SC4Lot").write_bytes(
        (FIXTURES / "gascooker_flour_power_baker.sc4lot").read_bytes()
    )
    (folder / "crankys_shaft_factory.SC4Lot").write_bytes(
        (FIXTURES / "gascooker_crankys_shaft_factory.sc4lot").read_bytes()
    )

    records = scan_folder(folder)
    assert len(records) == 2
    for r in records:
        assert r.multi_lot_bundle is False, "same-file pairing must never be ambiguous"
        assert r.purpose is not None
        assert r.building_file == r.lot_config_file, "each record's building must come from its own file"

    purposes = {r.purpose for r in records}
    assert purposes == {"I-M"}  # both real fixtures resolve to I-M industrial lots


def _building_exemplar_payload(name: str, capacity: int) -> bytes:
    props = {
        PROP_EXEMPLAR_NAME: Property(
            id=PROP_EXEMPLAR_NAME, name="Exemplar Name", type="String", values=[name], is_array=False,
        ),
        PROP_PURPOSE: Property(id=PROP_PURPOSE, name="Purpose", type="Uint8", values=[8], is_array=False),
        PROP_CAPACITY_SATISFIED: Property(
            id=PROP_CAPACITY_SATISFIED, name="Capacity Satisfied", type="Uint32",
            values=[0x00004400, capacity], is_array=True,
        ),
        PROP_OCCUPANT_SIZE: Property(
            id=PROP_OCCUPANT_SIZE, name="OccupantSize", type="Float32",
            values=[16.0, 16.0, 16.0], is_array=True,
        ),
    }
    return serialize_text(props)


def _lotconfig_exemplar_payload(name: str) -> bytes:
    props = {
        PROP_EXEMPLAR_NAME: Property(
            id=PROP_EXEMPLAR_NAME, name="Exemplar Name", type="String", values=[name], is_array=False,
        ),
        PROP_ZONE_TYPES: Property(
            id=PROP_ZONE_TYPES, name="LotConfigPropertyZoneTypes", type="Uint8",
            values=[8], is_array=True,
        ),
    }
    return serialize_text(props)


def test_scan_folder_same_file_trust_wins_over_conflicting_name_match(tmp_path):
    # Real pattern found across multiple packages (e.g. tag-one's "Tage
    # Brickworks"): a CAM-folder file self-contains a Building+LotConfig
    # pair where the Building has a "_CAM" suffix its own LotConfig's name
    # doesn't ("Tage Brickworks_CAM" is not a substring of
    # "ID$$7_6x6_Tage Brickworks") -- while a DIFFERENT file elsewhere (a
    # sibling stage/variant, e.g. the BSC-folder version) happens to have a
    # plainly-named Building that DOES substring-match. An earlier version
    # of this code treated that as a conflict and refused to guess -- but
    # in every real occurrence found (11 in one package alone), the
    # self-contained pairing was the correct one and the "stronger" cross-
    # file match was coincidental. Same-file pairing, when the file has
    # exactly one Building, is trusted unconditionally.
    folder = tmp_path / "cam_bsc_naming.sc4pac"
    folder.mkdir()

    cam_file = write_dbpf([
        (EXEMPLAR_TYPE, 0, 1, _building_exemplar_payload("Tage Brickworks_CAM", capacity=999)),
        (EXEMPLAR_TYPE, 0, 2, _lotconfig_exemplar_payload("ID$$7_6x6_Tage Brickworks")),
    ])
    (folder / "cam.SC4Lot").write_bytes(cam_file)

    bsc_file = write_dbpf([
        (EXEMPLAR_TYPE, 0, 3, _building_exemplar_payload("Tage Brickworks", capacity=100)),
        (EXEMPLAR_TYPE, 0, 4, _lotconfig_exemplar_payload("ID$$3_6x6_Tage Brickworks")),
    ])
    (folder / "bsc.SC4Lot").write_bytes(bsc_file)

    records = scan_folder(folder)
    assert len(records) == 2
    cam_record = next(r for r in records if r.lot_config_instance == 2)
    assert cam_record.multi_lot_bundle is False, "same-file pairing must win despite a coincidental cross-file name match"
    assert cam_record.capacity == 999, "must use its OWN file's Building, not the cross-file coincidental match"
    bsc_record = next(r for r in records if r.lot_config_instance == 4)
    assert bsc_record.multi_lot_bundle is False
    assert bsc_record.capacity == 100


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
