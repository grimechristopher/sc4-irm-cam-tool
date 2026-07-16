import struct
from pathlib import Path

import numpy as np
import pytest

from plugin_scanner.dbpf.fsh import FSHParseError, decode_dxt1, parse_fsh_header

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


def test_decode_dxt1_single_solid_block():
    # color0 = 0xF800 (pure red, 565), color1 = 0x001F (pure blue, 565).
    # color0 > color1, so 4-color interpolated mode. All 16 pixel indices
    # are 0 -> every pixel should be pure red (255, 0, 0), alpha 255.
    block = struct.pack("<HHI", 0xF800, 0x001F, 0x00000000)
    rgba = decode_dxt1(block, width=4, height=4)
    assert rgba.shape == (4, 4, 4)
    assert (rgba[:, :, 0] == 255).all()
    assert (rgba[:, :, 1] == 0).all()
    assert (rgba[:, :, 2] == 0).all()
    assert (rgba[:, :, 3] == 255).all()


def test_decode_dxt1_three_color_mode_transparent():
    # color0 = 0x001F (blue), color1 = 0xF800 (red). color0 < color1, so
    # 3-color + transparent mode. Index 3 on any pixel -> alpha 0.
    # indices: all pixels use code 3 (0b11 repeated 16 times = 0xFFFFFFFF).
    block = struct.pack("<HHI", 0x001F, 0xF800, 0xFFFFFFFF)
    rgba = decode_dxt1(block, width=4, height=4)
    assert (rgba[:, :, 3] == 0).all()


def test_decode_dxt1_real_fixture_shape():
    from plugin_scanner.dbpf.fsh import parse_fsh_header

    entries = parse_fsh_header(DXT1_FIXTURE.read_bytes())
    entry = entries[0]
    rgba = decode_dxt1(entry.pixel_data, entry.width, entry.height)
    assert rgba.shape == (entry.height, entry.width, 4)
    assert rgba.dtype == np.uint8
