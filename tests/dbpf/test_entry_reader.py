from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, EXEMPLAR_TYPE
from plugin_scanner.dbpf.entry_reader import read_exemplar

FIXTURE_DESC = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_building.sc4desc"
FIXTURE_LOT = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def test_read_exemplar_uncompressed_text():
    data = FIXTURE_DESC.read_bytes()
    entry = read_index(data)[0]
    props = read_exemplar(data, entry)
    assert props[0x27812833].values == [0x08]


def test_read_exemplar_compressed_binary():
    data = FIXTURE_LOT.read_bytes()
    entry = next(e for e in read_index(data) if e.type == EXEMPLAR_TYPE)
    props = read_exemplar(data, entry)
    assert props[0x88EDC793].values == [9]


def test_read_exemplar_returns_none_for_non_exemplar():
    data = FIXTURE_LOT.read_bytes()
    entry = next(e for e in read_index(data) if e.type != EXEMPLAR_TYPE)
    assert read_exemplar(data, entry) is None


def test_read_exemplar_returns_none_when_decompression_fails():
    from plugin_scanner.dbpf.container import IndexEntry
    # Fake entry pointing at bytes that look compressed (0x10 0xFB after a
    # 4-byte prefix) but whose RefPack stream is garbage.
    data = b"\x00\x00\x00\x00\x00\x00\x10\xfb\xff\xff\xff\xff\xff\xff\xff\xff"
    entry = IndexEntry(type=EXEMPLAR_TYPE, group=0, instance=0, offset=0, size=len(data))
    assert read_exemplar(data, entry) is None


def test_read_exemplar_returns_none_when_decoded_content_has_no_recognized_magic():
    from plugin_scanner.dbpf.container import IndexEntry

    # This test needs a RefPack stream that decodes successfully but to
    # content NOT starting with EQZT/CQZT/EQZB/CQZB. Since this project has
    # no QFS encoder (by design, see qfs.py's docstring), the compressed
    # bytes are built by hand: an 8-byte literal run (0xE0-range opcode)
    # covering the first 8 payload bytes, followed by a terminal opcode
    # (0xFC range) carrying the last byte.
    payload = b"NOTAMAGIC"
    size = len(payload)
    header = bytes([0x10, 0xFB, (size >> 16) & 0xFF, (size >> 8) & 0xFF, size & 0xFF])
    first_run_len = 8  # multiple of 4, per the 0xE0-0xFB opcode encoding
    remaining = size - first_run_len
    chunk_opcode = bytes([0xE0 | ((first_run_len - 4) // 4)])
    terminal_opcode = bytes([0xFC | remaining])
    body = chunk_opcode + payload[:first_run_len] + terminal_opcode + payload[first_run_len:]
    compressed = header + body
    data = b"\x00\x00\x00\x00" + compressed  # 4-byte stored-size prefix expected by read_exemplar
    entry = IndexEntry(type=EXEMPLAR_TYPE, group=0, instance=0, offset=0, size=len(data))
    result = read_exemplar(data, entry)
    assert result is None


def test_read_exemplar_propagates_valueerror_for_corrupt_recognized_content():
    from plugin_scanner.dbpf.container import IndexEntry
    import pytest

    data = b"EQZT1###\r\nnot a valid property line at all\r\n"
    entry = IndexEntry(type=EXEMPLAR_TYPE, group=0, instance=0, offset=0, size=len(data))
    with pytest.raises(ValueError):
        read_exemplar(data, entry)
