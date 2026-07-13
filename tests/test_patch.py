from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, EXEMPLAR_TYPE
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.patch import build_patch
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
