from pathlib import Path

from plugin_scanner.dbpf.qfs import decode

FIXTURE = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def test_decode_rejects_bad_magic():
    assert decode(b"\x00\x00\x00\x00\x00") is None


def test_decode_truncated_short_copy_token_returns_none():
    assert decode(bytes([0x10, 0xFB, 0, 0, 0, 0x00])) is None


def test_decode_truncated_medium_copy_token_returns_none():
    assert decode(bytes([0x10, 0xFB, 0, 0, 0, 0x80])) is None


def test_decode_truncated_long_copy_token_returns_none():
    assert decode(bytes([0x10, 0xFB, 0, 0, 0, 0xC0])) is None


def test_decode_empty_input_returns_none():
    assert decode(b"") is None


def test_decode_real_compressed_lotconfig_exemplar():
    data = FIXTURE.read_bytes()
    # This is the LotConfigurations exemplar entry's byte range inside the
    # real fixture file: DBPF index entry (type=0x6534284a, offset=235,
    # size=2224), verified by hand during design.
    entry = data[235 : 235 + 2224]
    # First 4 bytes are a DBPF-level stored-size prefix (== entry size,
    # not the uncompressed size); the actual RefPack stream follows.
    compressed = entry[4:]
    result = decode(compressed)
    assert result is not None
    assert len(result) == 5842
    assert result[:4] == b"EQZB"
