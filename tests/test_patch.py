from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, EXEMPLAR_TYPE
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.patch import build_patch
from plugin_scanner.rules import compute_derived_stats
from plugin_scanner.state import LotFinding

FIXTURE_LOT = Path(__file__).parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def test_build_patch_writes_irm_override_with_corrected_zone_types():
    finding = LotFinding(
        content_hash="abc123",
        file_path=str(FIXTURE_LOT),
        package_name="test:pkg", lot_name="Test", purpose_type="I-D",
        tiles=16, current_stage=1, current_capacity=20, current_zone_types="9",
        irm_status="violation", cam_status="not_applicable",
        proposed_fix='{"zone_types": [8]}', decision="approved",
    )

    patch_bytes = build_patch([finding])

    entries = read_index(patch_bytes)
    assert len(entries) == 1
    exemplar_entry = entries[0]
    assert exemplar_entry.type == EXEMPLAR_TYPE
    assert exemplar_entry.instance == 0x3D5E601C  # same instance as the original

    props = read_exemplar(patch_bytes, exemplar_entry)
    assert props[0x88EDC793].values == [8]  # corrected to Medium
    assert props[0x27812837].values == [3]  # Growth Stage unchanged from original


def test_build_patch_preserves_all_properties_except_zone_types():
    from plugin_scanner.dbpf.entry_reader import read_exemplar as _read_exemplar_direct

    original_data = FIXTURE_LOT.read_bytes()
    original_entry = next(e for e in read_index(original_data) if e.type == EXEMPLAR_TYPE)
    original_props = _read_exemplar_direct(original_data, original_entry)

    finding = LotFinding(
        content_hash="abc123", file_path=str(FIXTURE_LOT), package_name="test:pkg",
        lot_name="Test", purpose_type="I-D", tiles=16, current_stage=1,
        current_capacity=20, current_zone_types="9", irm_status="violation",
        cam_status="not_applicable", proposed_fix='{"zone_types": [8]}', decision="approved",
    )
    patch_bytes = build_patch([finding])
    patched_entry = read_index(patch_bytes)[0]
    patched_props = read_exemplar(patch_bytes, patched_entry)

    # Every property except Zone Types (and its paired Wealth/Purpose Types
    # arrays, which get resized to match) must be byte-for-byte identical.
    skip = {0x88EDC793, 0x88EDC795, 0x88EDC796}  # ZoneTypes, WealthTypes, PurposeTypes
    for pid, original_prop in original_props.items():
        if pid in skip:
            continue
        assert pid in patched_props, f"property 0x{pid:08x} was dropped"
        assert patched_props[pid].values == original_prop.values, f"property 0x{pid:08x} changed unexpectedly"


def test_build_patch_skips_findings_without_zone_types_fix():
    finding = LotFinding(
        content_hash="xyz", file_path=str(FIXTURE_LOT), package_name=None,
        lot_name=None, purpose_type="I-HT", tiles=16, current_stage=3,
        current_capacity=292, current_zone_types="9", irm_status="ok",
        cam_status="candidate", proposed_fix=None, decision="approved",
    )
    patch_bytes = build_patch([finding])
    assert read_index(patch_bytes) == []


def test_build_patch_applies_cam_growth_stage_fix_to_both_exemplars():
    finding = LotFinding(
        content_hash="cam1",
        file_path=str(FIXTURE_LOT.parent),  # the fixtures folder contains both real files
        package_name="test:pkg", lot_name="Test", purpose_type="I-HT",
        tiles=16, current_stage=3, current_capacity=292, current_zone_types="9",
        irm_status="ok", cam_status="candidate",
        proposed_fix='{"growth_stage": 4}', decision="approved",
    )

    patch_bytes = build_patch([finding])
    entries = read_index(patch_bytes)

    # Expect two entries: the LotConfigurations override (Growth Stage) and
    # the Building override (Capacity Satisfied + derived stats), same
    # instances as the two real fixture files.
    assert len(entries) == 2

    lotconfig_entry = next(e for e in entries if e.instance == 0x3D5E601C)
    lotconfig_props = read_exemplar(patch_bytes, lotconfig_entry)
    assert lotconfig_props[0x27812837].values == [4]  # Growth Stage

    building_entry = next(e for e in entries if e.instance != 0x3D5E601C)
    building_props = read_exemplar(patch_bytes, building_entry)
    expected_capacity = round(16 * 28.9)  # I-HT stage 4 ratio
    assert building_props[0x27812834].values == [0x4400, expected_capacity]

    # Recomputed stats should match rules.compute_derived_stats exactly for
    # the new capacity, using the ORIGINAL Occupant Size (unchanged model).
    stats = compute_derived_stats("I-HT", expected_capacity, 61.2313, 18.7903, 63.129)
    assert building_props[0x27812851].values[0] == stats["pollution_air"]
    assert building_props[0x27812854].values == [stats["power_consumed"]]
    assert building_props[0xC8ED2D84].values == [stats["water_consumed"]]
    assert building_props[0xE91A0B5F].values == [stats["building_value"]]
    # Geometry-only stats must be UNCHANGED (Occupant Size didn't change).
    assert building_props[0x8A1C3E72].values == [274]  # Worth, from the real fixture
    assert building_props[0x49BEDA31].values == [4]  # MaxFireStage, unchanged


def test_build_patch_combined_zone_types_and_growth_stage_fix_no_duplicate_tgi():
    # A finding needing BOTH an IRM zone fix and a CAM stage fix must produce
    # exactly ONE LotConfigurations entry with BOTH changes applied, not two
    # conflicting entries for the same instance.
    finding = LotFinding(
        content_hash="combo1",
        file_path=str(FIXTURE_LOT.parent),
        package_name="test:pkg", lot_name="Test", purpose_type="I-D",
        tiles=16, current_stage=1, current_capacity=20, current_zone_types="9",
        irm_status="violation", cam_status="candidate",
        proposed_fix='{"zone_types": [8], "growth_stage": 3}', decision="approved",
    )

    patch_bytes = build_patch([finding])
    entries = read_index(patch_bytes)

    lotconfig_entries = [e for e in entries if e.instance == 0x3D5E601C]
    assert len(lotconfig_entries) == 1, "must be exactly one LotConfigurations entry, not two conflicting ones"

    props = read_exemplar(patch_bytes, lotconfig_entries[0])
    assert props[0x88EDC793].values == [8]  # Zone Types corrected
    assert props[0x27812837].values == [3]  # Growth Stage also updated, same entry


def test_build_patch_growth_stage_fix_is_atomic_across_both_exemplars(tmp_path, monkeypatch):
    # If the Building exemplar can't be found/patched, the LotConfigurations
    # half of a growth_stage fix must NOT be written either -- no partial fix.
    # Simulate this by pointing file_path at a location that has the
    # LotConfigurations file but not a matching Building (.sc4desc) file.
    lot_only_dir = tmp_path / "lot_only"
    lot_only_dir.mkdir()
    (lot_only_dir / "lot.SC4Lot").write_bytes(FIXTURE_LOT.read_bytes())
    # deliberately no .sc4desc copied in

    finding = LotFinding(
        content_hash="atomic1",
        file_path=str(lot_only_dir),
        package_name="test:pkg", lot_name="Test", purpose_type="I-HT",
        tiles=16, current_stage=3, current_capacity=292, current_zone_types="9",
        irm_status="ok", cam_status="candidate",
        proposed_fix='{"growth_stage": 4}', decision="approved",
    )

    patch_bytes = build_patch([finding])
    entries = read_index(patch_bytes)
    assert entries == [], "growth_stage fix must be all-or-nothing: no Building half means no LotConfig half either"


def test_build_patch_combined_fix_falls_back_to_zone_types_when_building_missing(tmp_path):
    # A finding needing BOTH an IRM zone fix and a CAM stage fix, where the
    # growth_stage fix's Building half can't be applied (no matching
    # .sc4desc found), must fall back to writing the zone_types fix alone --
    # not drop everything, and not write growth_stage without its atomic
    # Building-side counterpart.
    lot_only_dir = tmp_path / "lot_only"
    lot_only_dir.mkdir()
    (lot_only_dir / "lot.SC4Lot").write_bytes(FIXTURE_LOT.read_bytes())
    # deliberately no .sc4desc copied in

    finding = LotFinding(
        content_hash="combofallback1",
        file_path=str(lot_only_dir),
        package_name="test:pkg", lot_name="Test", purpose_type="I-D",
        tiles=16, current_stage=1, current_capacity=20, current_zone_types="9",
        irm_status="violation", cam_status="candidate",
        proposed_fix='{"zone_types": [8], "growth_stage": 4}', decision="approved",
    )

    patch_bytes = build_patch([finding])
    entries = read_index(patch_bytes)

    assert len(entries) == 1, "must fall back to the zone_types-only LotConfigurations entry"
    lotconfig_entry = entries[0]
    assert lotconfig_entry.instance == 0x3D5E601C

    props = read_exemplar(patch_bytes, lotconfig_entry)
    assert props[0x88EDC793].values == [8]  # Zone Types corrected
    assert props[0x27812837].values == [3]  # Growth Stage left at original value, not 4
