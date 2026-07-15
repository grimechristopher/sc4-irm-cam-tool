import json
from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, EXEMPLAR_TYPE
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.patch import build_patch
from plugin_scanner.rules import compute_derived_stats
from plugin_scanner.state import LotFinding

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE_LOT = FIXTURES / "astra_zeneca_lot.sc4lot"
FIXTURE_BUILDING = FIXTURES / "astra_zeneca_building.sc4desc"

# Real TGIs of the Astra Zeneca fixtures (confirmed via read_index).
LOT_GROUP, LOT_INSTANCE = 0xA8FBD372, 0x3D5E601C
BUILDING_GROUP, BUILDING_INSTANCE = 0x3EC1DB6A, 0x3D5E6009


def _astra_zeneca_finding(**overrides):
    defaults = dict(
        lot_tgi="abc123", content_fingerprint="fp",
        file_path=str(FIXTURE_LOT.parent),
        package_name="test:pkg", lot_name="Test", purpose_type="I-D",
        tiles=16, current_stage=1, current_capacity=20, current_zone_types="9",
        irm_status="violation", cam_status="not_applicable",
        proposed_fix='{"zone_types": [8]}', decision="approved",
        lot_config_file=str(FIXTURE_LOT), lot_config_group=LOT_GROUP, lot_config_instance=LOT_INSTANCE,
        building_file=str(FIXTURE_BUILDING), building_group=BUILDING_GROUP, building_instance=BUILDING_INSTANCE,
    )
    defaults.update(overrides)
    return LotFinding(**defaults)


def test_build_patch_writes_irm_override_with_corrected_zone_types():
    finding = _astra_zeneca_finding()

    patch_bytes, _skipped = build_patch([finding])

    entries = read_index(patch_bytes)
    assert len(entries) == 1
    exemplar_entry = entries[0]
    assert exemplar_entry.type == EXEMPLAR_TYPE
    assert exemplar_entry.instance == LOT_INSTANCE

    props = read_exemplar(patch_bytes, exemplar_entry)
    assert props[0x88EDC793].values == [8]  # corrected to Medium
    assert props[0x27812837].values == [3]  # Growth Stage unchanged from original


def test_build_patch_preserves_all_properties_except_zone_types():
    original_data = FIXTURE_LOT.read_bytes()
    original_entry = next(e for e in read_index(original_data) if e.type == EXEMPLAR_TYPE)
    original_props = read_exemplar(original_data, original_entry)

    finding = _astra_zeneca_finding()
    patch_bytes, _skipped = build_patch([finding])
    patched_entry = read_index(patch_bytes)[0]
    patched_props = read_exemplar(patch_bytes, patched_entry)

    skip = {0x88EDC793, 0x88EDC795, 0x88EDC796}  # ZoneTypes, WealthTypes, PurposeTypes
    for pid, original_prop in original_props.items():
        if pid in skip:
            continue
        assert pid in patched_props, f"property 0x{pid:08x} was dropped"
        assert patched_props[pid].values == original_prop.values, f"property 0x{pid:08x} changed unexpectedly"


def test_build_patch_skips_findings_without_zone_types_fix():
    finding = _astra_zeneca_finding(
        lot_tgi="xyz", content_fingerprint="fp", purpose_type="I-HT", current_stage=3, current_capacity=292,
        irm_status="ok", cam_status="candidate", proposed_fix=None,
    )
    patch_bytes, skipped = build_patch([finding])
    assert read_index(patch_bytes) == []
    # An approved finding with no proposed_fix at all was attempted and
    # produced nothing -- it must show up as skipped, not silently vanish
    # (a caller like cli.py's manifest builder relies on `skipped` to know
    # which approved findings actually landed in the .dat).
    assert skipped == ["xyz"]


def test_build_patch_applies_cam_growth_stage_fix_to_both_exemplars():
    finding = _astra_zeneca_finding(
        lot_tgi="cam1", content_fingerprint="fp", purpose_type="I-HT", current_stage=3, current_capacity=292,
        irm_status="ok", cam_status="candidate", proposed_fix='{"growth_stage": 4}',
    )

    patch_bytes, _skipped = build_patch([finding])
    entries = read_index(patch_bytes)

    assert len(entries) == 2

    lotconfig_entry = next(e for e in entries if e.instance == LOT_INSTANCE)
    lotconfig_props = read_exemplar(patch_bytes, lotconfig_entry)
    assert lotconfig_props[0x27812837].values == [4]  # Growth Stage

    building_entry = next(e for e in entries if e.instance == BUILDING_INSTANCE)
    building_props = read_exemplar(patch_bytes, building_entry)
    expected_capacity = round(16 * 28.9)  # I-HT stage 4 ratio
    assert building_props[0x27812834].values == [0x4400, expected_capacity]

    stats = compute_derived_stats("I-HT", expected_capacity, 61.2313, 18.7903, 63.129)
    assert building_props[0x27812851].values[0] == stats["pollution_air"]
    assert building_props[0x27812854].values == [stats["power_consumed"]]
    assert building_props[0xC8ED2D84].values == [stats["water_consumed"]]
    assert building_props[0xE91A0B5F].values == [stats["building_value"]]
    assert building_props[0x8A1C3E72].values == [274]  # Worth, unchanged
    assert building_props[0x49BEDA31].values == [4]  # MaxFireStage, unchanged


def test_build_patch_combined_zone_types_and_growth_stage_fix_no_duplicate_tgi():
    finding = _astra_zeneca_finding(
        lot_tgi="combo1", content_fingerprint="fp", current_stage=1, current_capacity=20,
        irm_status="violation", cam_status="candidate",
        proposed_fix='{"zone_types": [8], "growth_stage": 3}',
    )

    patch_bytes, _skipped = build_patch([finding])
    entries = read_index(patch_bytes)

    lotconfig_entries = [e for e in entries if e.instance == LOT_INSTANCE]
    assert len(lotconfig_entries) == 1, "must be exactly one LotConfigurations entry, not two conflicting ones"

    props = read_exemplar(patch_bytes, lotconfig_entries[0])
    assert props[0x88EDC793].values == [8]
    assert props[0x27812837].values == [3]


def test_build_patch_skips_multi_lot_bundle_findings_even_if_approved():
    finding = _astra_zeneca_finding(lot_tgi="bundle1", content_fingerprint="fp", multi_lot_bundle=1)
    patch_bytes, _skipped = build_patch([finding])
    assert read_index(patch_bytes) == [], "must not act on a multi_lot_bundle finding even when approved"


def test_build_patch_growth_stage_fix_is_atomic_across_both_exemplars():
    # No Building exemplar at all (an instance that doesn't exist in the
    # given file) -- the Building half fails, so the LotConfigurations half
    # of the growth_stage fix must not be written either.
    finding = _astra_zeneca_finding(
        lot_tgi="atomic1", content_fingerprint="fp", purpose_type="I-HT", current_stage=3, current_capacity=292,
        irm_status="ok", cam_status="candidate", proposed_fix='{"growth_stage": 4}',
        building_file=str(FIXTURE_LOT),  # points at a file with no Building exemplar in it
        building_group=0xDEAD, building_instance=0xBEEF,
    )

    patch_bytes, _skipped = build_patch([finding])
    entries = read_index(patch_bytes)
    assert entries == [], "growth_stage fix must be all-or-nothing: no Building half means no LotConfig half either"


def test_build_patch_combined_fix_falls_back_to_zone_types_when_building_missing():
    finding = _astra_zeneca_finding(
        lot_tgi="combofallback1", content_fingerprint="fp", current_stage=1, current_capacity=20,
        irm_status="violation", cam_status="candidate",
        proposed_fix='{"zone_types": [8], "growth_stage": 4}',
        building_file=str(FIXTURE_LOT),
        building_group=0xDEAD, building_instance=0xBEEF,
    )

    patch_bytes, _skipped = build_patch([finding])
    entries = read_index(patch_bytes)

    assert len(entries) == 1, "must fall back to the zone_types-only LotConfigurations entry"
    lotconfig_entry = entries[0]
    assert lotconfig_entry.instance == LOT_INSTANCE

    props = read_exemplar(patch_bytes, lotconfig_entry)
    assert props[0x88EDC793].values == [8]
    assert props[0x27812837].values == [3]  # Growth Stage left at original value, not 4


def test_build_patch_reports_skipped_findings_that_produced_no_entries():
    finding = _astra_zeneca_finding(lot_tgi="skip1", content_fingerprint="fp", multi_lot_bundle=1)
    patch_bytes, skipped = build_patch([finding])
    assert read_index(patch_bytes) == []
    assert skipped == ["skip1"]


def test_build_patch_does_not_report_unapproved_findings_as_skipped():
    finding = _astra_zeneca_finding(lot_tgi="notattempted1", content_fingerprint="fp", decision="pending", package_name=None, lot_name=None)
    patch_bytes, skipped = build_patch([finding])
    assert skipped == []


def test_build_patch_successful_finding_not_in_skipped_list():
    finding = _astra_zeneca_finding(lot_tgi="success1", content_fingerprint="fp")
    patch_bytes, skipped = build_patch([finding])
    assert len(read_index(patch_bytes)) == 1
    assert skipped == []


def test_build_patch_two_siblings_sharing_one_building_get_exactly_one_building_override(tmp_path):
    # bonfolk-hosiery-shaped scenario: two LotFindings, different
    # LotConfig TGIs, but the SAME Building TGI, both needing a growth_stage
    # fix. Must produce exactly 3 entries (2 LotConfigs + 1 Building), not 4
    # -- writing the Building override twice would be duplicate-TGI
    # corruption.
    import shutil
    fixtures_dir = Path(__file__).parent / "fixtures"
    folder = tmp_path / "bonfolk"
    folder.mkdir()
    shutil.copy(fixtures_dir / "bundle_bonfolk_building.sc4desc", folder / "building.SC4Desc")
    shutil.copy(fixtures_dir / "bundle_bonfolk_3x4_lot.sc4lot", folder / "lot_3x4.SC4Lot")
    shutil.copy(fixtures_dir / "bundle_bonfolk_5x5_lot.sc4lot", folder / "lot_5x5.SC4Lot")

    from plugin_scanner.scanner import scan_folder
    records = scan_folder(folder)
    assert len(records) == 2
    small = next(r for r in records if r.tiles == 12)
    large = next(r for r in records if r.tiles == 25)

    from plugin_scanner.rules import natural_stage, cam_target_stage
    target_stage = cam_target_stage(natural_stage("I-M", 25, small.capacity))

    def _finding_for(record, lot_tgi):
        return LotFinding(
            lot_tgi=lot_tgi, content_fingerprint="fp", file_path=str(folder), package_name="test:pkg",
            lot_name=None, purpose_type=record.purpose, tiles=record.tiles,
            current_stage=record.growth_stage, current_capacity=record.capacity,
            current_zone_types="9", irm_status="ok", cam_status="candidate",
            proposed_fix=json.dumps({"growth_stage": target_stage}), decision="approved",
            lot_config_file=str(record.lot_config_file), lot_config_group=record.lot_config_group,
            lot_config_instance=record.lot_config_instance,
            building_file=str(record.building_file), building_group=record.building_group,
            building_instance=record.building_instance,
        )

    findings = [_finding_for(small, "small1"), _finding_for(large, "large1")]
    patch_bytes, skipped = build_patch(findings)
    entries = read_index(patch_bytes)

    assert skipped == []
    assert len(entries) == 3, "2 LotConfig overrides + exactly 1 shared Building override"
    lotconfig_entries = [e for e in entries if e.instance in (small.lot_config_instance, large.lot_config_instance)]
    assert len(lotconfig_entries) == 2
    building_entries = [e for e in entries if e.instance == small.building_instance]
    assert len(building_entries) == 1

    # Capacity must be computed from the LARGER sibling (25 tiles), not the
    # smaller one.
    from plugin_scanner.rules import STAGE_VS_DENSITY
    building_props = read_exemplar(patch_bytes, building_entries[0])
    expected_capacity = round(25 * STAGE_VS_DENSITY["I-M"][target_stage - 1])
    assert building_props[0x27812834].values[1] == expected_capacity
