from pathlib import Path

import pytest

from plugin_scanner.dbpf.fsh import FSHParseError, parse_fsh_header

DXT1_FIXTURE = Path(__file__).parent.parent / "fixtures" / "fsh_lowes_dctr_dxt1.bin"
DXT3_FIXTURE = Path(__file__).parent.parent / "fixtures" / "fsh_dxt3_sample.bin"


def test_parse_fsh_header_dxt1_fixture():
    entries = parse_fsh_header(DXT1_FIXTURE.read_bytes())
    assert len(entries) == 1
    entry = entries[0]
    assert entry.format_code == 0x60
    assert entry.width == 64
    assert entry.height == 32
    assert entry.mip_count == 0


def test_parse_fsh_header_dxt3_fixture():
    entries = parse_fsh_header(DXT3_FIXTURE.read_bytes())
    assert len(entries) == 1
    entry = entries[0]
    assert entry.format_code == 0x61
    assert entry.width == 32
    assert entry.height == 32


def test_parse_fsh_header_truncated_directory_raises_clean_error():
    # Declares 4 entries in the header but the buffer only has room for
    # part of the directory -- would otherwise leak a raw struct.error from
    # the unpack("<I", ...) call reading past the end of the buffer.
    data = b"SHPI" + b"\x00" * 4 + (4).to_bytes(4, "little") + b"\x00" * 4
    with pytest.raises(FSHParseError):
        parse_fsh_header(data)
