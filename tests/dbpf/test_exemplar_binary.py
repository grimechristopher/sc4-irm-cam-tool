from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, EXEMPLAR_TYPE
from plugin_scanner.dbpf.qfs import decode
from plugin_scanner.dbpf.exemplar import parse_binary

FIXTURE = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def _load_real_lotconfig_props():
    data = FIXTURE.read_bytes()
    entries = read_index(data)
    entry = next(e for e in entries if e.type == EXEMPLAR_TYPE)
    raw = read_entry_bytes(data, entry)
    decompressed = decode(raw[4:])  # skip the 4-byte stored-size prefix
    return parse_binary(decompressed)


def test_parse_binary_real_lotconfig_zone_types_and_stage():
    props = _load_real_lotconfig_props()
    assert props[0x88EDC793].values == [9]  # LotConfigPropertyZoneTypes: I-High
    assert props[0x27812837].values == [3]  # Growth Stage


def test_parse_binary_rejects_bad_magic():
    from plugin_scanner.dbpf.exemplar import parse_binary
    import pytest
    with pytest.raises(ValueError):
        parse_binary(b"NOPE0000")
