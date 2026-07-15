from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes
from plugin_scanner.dbpf.exemplar import parse_text, serialize_text, Property

FIXTURE = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_building.sc4desc"


def _load_real_props():
    data = FIXTURE.read_bytes()
    entries = read_index(data)
    buf = read_entry_bytes(data, entries[0])
    return parse_text(buf)


def test_parse_text_real_fixture_known_properties():
    props = _load_real_props()
    assert props[0x27812833].values == [0x08]  # Purpose = I-HT
    assert props[0x27812834].values == [0x4400, 0x124]  # Capacity Satisfied: I-HT, 292
    assert props[0x27812810].values == [61.2313, 18.7903, 63.129]  # Occupant Size
    assert props[0x00000020].values == ["Mattb325 Astra Zeneca"]  # Exemplar Name
    assert props[0x49BEDA31].values == [0x04]  # MaxFireStage


def test_serialize_text_round_trips():
    props = _load_real_props()
    buf = serialize_text(props)
    reparsed = parse_text(buf)
    assert reparsed[0x27812834].values == props[0x27812834].values
    assert reparsed[0x27812810].values == props[0x27812810].values
    assert reparsed[0x00000020].values == props[0x00000020].values


def test_float32_round_trips_exactly_even_with_many_significant_digits():
    # Real value from a real installed lot (Mattb325 Mail Distribution
    # Centre's Occupant Size) that exposed a genuine bug: formatting with a
    # fixed 8-decimal-place precision (`f"{v:.8f}"`) silently rounds this
    # value to 40.65399933, which no longer parses back to the exact same
    # float -- tripping patch.py's "did an untouched property change"
    # safety check on an otherwise-untouched property, and silently
    # dropping an approved fix that never should have been affected.
    value = 40.65399932861328
    props = {
        0x27812810: Property(id=0x27812810, name="Occupant Size", type="Float32",
                              values=[value, 19.763999938964844, 31.361000061035156], is_array=True),
    }
    buf = serialize_text(props)
    reparsed = parse_text(buf)
    assert reparsed[0x27812810].values == props[0x27812810].values


def test_single_property_construction_and_serialization():
    props = {
        0x27812837: Property(id=0x27812837, name="Growth Stage", type="Uint8", values=[5], is_array=False),
    }
    buf = serialize_text(props)
    reparsed = parse_text(buf)
    assert reparsed[0x27812837].values == [5]
    assert reparsed[0x27812837].is_array is False


def test_parse_text_negative_sint32_round_trips_correctly():
    buf = (
        b'EQZT1###\r\n'
        b'ParentCohort=Key:{0x00000000,0x00000000,0x00000000}\r\n'
        b'PropCount=0x00000001\r\n'
        b'0x12345678:{"Test"}=Sint32:0:{0xffffffff}\r\n'
    )
    props = parse_text(buf)
    assert props[0x12345678].values == [-1]


def test_sint16_property_round_trips_with_correct_width():
    props = {
        0x1: Property(id=0x1, name="Test", type="Sint16", values=[-1], is_array=False),
    }
    buf = serialize_text(props)
    assert b"Sint16:0:{0xffff}" in buf  # 4 hex digits, not 8
    reparsed = parse_text(buf)
    assert reparsed[0x1].values == [-1]
