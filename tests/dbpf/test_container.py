from pathlib import Path

import pytest

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, write_dbpf, EXEMPLAR_TYPE

FIXTURE_DESC = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_building.sc4desc"
FIXTURE_LOT = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def test_read_index_single_entry_desc_file():
    data = FIXTURE_DESC.read_bytes()
    entries = read_index(data)
    assert len(entries) == 1
    e = entries[0]
    assert e.type == EXEMPLAR_TYPE
    assert e.group == 0x3EC1DB6A
    assert e.instance == 0x3D5E6009
    assert e.offset == 96
    assert e.size == 1437


def test_read_index_four_entries_lot_file():
    data = FIXTURE_LOT.read_bytes()
    entries = read_index(data)
    assert len(entries) == 4
    exemplar_entries = [e for e in entries if e.type == EXEMPLAR_TYPE]
    assert len(exemplar_entries) == 1
    assert exemplar_entries[0].instance == 0x3D5E601C
    assert exemplar_entries[0].offset == 235
    assert exemplar_entries[0].size == 2224


def test_write_dbpf_round_trips_through_read_index():
    payload_a = b"EQZT1###\r\nPropCount=0x00000000\r\n"
    payload_b = b"EQZB1###" + b"\x00" * 16
    data = write_dbpf([
        (EXEMPLAR_TYPE, 0x1111, 0x2222, payload_a),
        (EXEMPLAR_TYPE, 0x3333, 0x4444, payload_b),
    ])
    entries = read_index(data)
    assert len(entries) == 2
    assert entries[0].type == EXEMPLAR_TYPE
    assert entries[0].group == 0x1111
    assert entries[0].instance == 0x2222
    assert read_entry_bytes(data, entries[0]) == payload_a
    assert read_entry_bytes(data, entries[1]) == payload_b


def test_read_index_rejects_bad_magic():
    with pytest.raises(ValueError):
        read_index(b"NOPE" + b"\x00" * 92)


def test_read_index_raises_valueerror_on_truncated_buffer():
    with pytest.raises(ValueError):
        read_index(b"DBPF" + b"\x00" * 10)


def test_write_dbpf_zero_entries():
    data = write_dbpf([])
    assert read_index(data) == []


def test_write_dbpf_empty_payload_entry():
    data = write_dbpf([(EXEMPLAR_TYPE, 0x1, 0x2, b"")])
    entries = read_index(data)
    assert len(entries) == 1
    assert entries[0].size == 0
    assert read_entry_bytes(data, entries[0]) == b""
