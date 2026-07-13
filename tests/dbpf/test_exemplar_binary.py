from pathlib import Path

import pytest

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


def test_parse_binary_raises_valueerror_on_truncated_buffer():
    with pytest.raises(ValueError):
        parse_binary(b"EQZB1###" + b"\x00" * 12 + (100).to_bytes(4, "little"))


def test_parse_binary_raises_valueerror_on_unknown_type_code():
    import struct as _struct
    buf = b"EQZB1###" + b"\x00" * 12 + (1).to_bytes(4, "little")
    buf += _struct.pack("<IHH", 0x12345678, 0xDEAD, 0)  # unknown type code
    with pytest.raises(ValueError):
        parse_binary(buf)


def test_parse_binary_raises_valueerror_on_truncated_string():
    import struct as _struct
    buf = b"EQZB1###" + b"\x00" * 12 + (1).to_bytes(4, "little")
    buf += _struct.pack("<IHH", 0x12345678, 3072, 0)  # String type
    buf += bytes([1])  # count byte
    buf += (100).to_bytes(4, "little")  # claims strlen=100 but no data follows
    with pytest.raises(ValueError):
        parse_binary(buf)


def test_parse_binary_multi_element_array_property_values():
    props = _load_real_lotconfig_props()
    # LotConfigPropertySize (0x88EDC790): Uint8 array [width, depth] in tiles.
    # Verified by inspecting the real fixture directly -- this lot is 4x4.
    prop = props[0x88EDC790]
    assert prop.type == "Uint8"
    assert prop.is_array is True
    assert prop.values == [4, 4]
    assert len(prop.values) > 1
