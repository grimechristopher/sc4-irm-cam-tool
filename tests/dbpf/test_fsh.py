import struct
from pathlib import Path

import numpy as np
import pytest

from plugin_scanner.dbpf.fsh import FSHParseError, decode_dxt1, decode_dxt3, parse_fsh_header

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


def test_decode_dxt1_three_color_mode_midpoint():
    # Same color0/color1 as above (3-color mode), but every pixel uses
    # code 2 (0b10 repeated 16 times = 0xAAAAAAAA) instead of the
    # transparent code 3. Index 2 in 3-color mode is the plain midpoint
    # of color0 and color1, and is opaque.
    # color0 = blue (0, 0, 255), color1 = red (255, 0, 0) ->
    # midpoint = (127, 0, 127), alpha 255.
    block = struct.pack("<HHI", 0x001F, 0xF800, 0xAAAAAAAA)
    rgba = decode_dxt1(block, width=4, height=4)
    assert (rgba[:, :, 0] == 127).all()
    assert (rgba[:, :, 1] == 0).all()
    assert (rgba[:, :, 2] == 127).all()
    assert (rgba[:, :, 3] == 255).all()


def test_decode_dxt1_multi_block_placement():
    # Two blocks side by side (8x4 image, 2 blocks horizontally). Each
    # block is a solid opaque color with distinct colors, to pin down the
    # block-grid -> image-scanline placement math (the riskiest part of
    # the vectorized reshape/transpose).
    left_block = struct.pack("<HHI", 0xF800, 0x0000, 0x00000000)  # solid red
    right_block = struct.pack("<HHI", 0x07E0, 0x0000, 0x00000000)  # solid green
    data = left_block + right_block
    rgba = decode_dxt1(data, width=8, height=4)
    assert rgba.shape == (4, 8, 4)

    left_half = rgba[:, :4]
    right_half = rgba[:, 4:]
    assert (left_half[:, :, 0] == 255).all()
    assert (left_half[:, :, 1] == 0).all()
    assert (left_half[:, :, 2] == 0).all()
    assert (left_half[:, :, 3] == 255).all()

    assert (right_half[:, :, 0] == 0).all()
    assert (right_half[:, :, 1] == 255).all()
    assert (right_half[:, :, 2] == 0).all()
    assert (right_half[:, :, 3] == 255).all()


def test_decode_dxt1_dimensions_not_multiple_of_4_raises():
    block = struct.pack("<HHI", 0xF800, 0x001F, 0x00000000)
    with pytest.raises(FSHParseError):
        decode_dxt1(block, width=5, height=4)


def test_decode_dxt1_truncated_data_raises():
    # Declares a single 4x4 block (needs 8 bytes) but only provides 4.
    with pytest.raises(FSHParseError):
        decode_dxt1(b"\x00\x00\x00\x00", width=4, height=4)


def test_decode_dxt1_real_fixture_shape():
    entries = parse_fsh_header(DXT1_FIXTURE.read_bytes())
    entry = entries[0]
    rgba = decode_dxt1(entry.pixel_data, entry.width, entry.height)
    assert rgba.shape == (entry.height, entry.width, 4)
    assert rgba.dtype == np.uint8


def test_decode_dxt3_single_block_alpha_and_color():
    # All alpha nibbles = 0xF (full opacity, 15*17=255). Color block:
    # color0=0xF800 (red), color1=0x001F (blue), all indices 0 -> pure red.
    alpha_bytes = struct.pack("<Q", 0xFFFFFFFFFFFFFFFF)
    color_bytes = struct.pack("<HHI", 0xF800, 0x001F, 0x00000000)
    block = alpha_bytes + color_bytes
    rgba = decode_dxt3(block, width=4, height=4)
    assert rgba.shape == (4, 4, 4)
    assert (rgba[:, :, 0] == 255).all()
    assert (rgba[:, :, 3] == 255).all()


def test_decode_dxt3_varying_alpha_per_pixel():
    # Two different alpha nibbles: first 8 pixels get nibble 0x0 (alpha=0),
    # next 8 pixels get nibble 0xF (alpha=255). Color block is irrelevant
    # to this test (all same color), so use color0=color1=0xFFFF (white).
    alpha_bytes = struct.pack("<Q", 0xFFFFFFFF00000000)  # low 32 bits (pixels 0-7) = 0x0 nibbles, high 32 bits (pixels 8-15) = 0xF nibbles
    color_bytes = struct.pack("<HHI", 0xFFFF, 0xFFFF, 0x00000000)
    block = alpha_bytes + color_bytes
    rgba = decode_dxt3(block, width=4, height=4)
    flat_alpha = rgba.reshape(-1, 4)[:, 3]  # 16 pixels in raster order
    assert (flat_alpha[:8] == 0).all()
    assert (flat_alpha[8:] == 255).all()


def test_decode_dxt3_real_fixture_shape():
    from plugin_scanner.dbpf.fsh import parse_fsh_header

    entries = parse_fsh_header(DXT3_FIXTURE.read_bytes())
    entry = entries[0]
    rgba = decode_dxt3(entry.pixel_data, entry.width, entry.height)
    assert rgba.shape == (entry.height, entry.width, 4)


def test_decode_dxt3_multi_block_placement():
    # 8x4 image, two blocks side by side, distinct solid colors: red left, green right.
    def make_block(color0, color1, alpha_word=0xFFFFFFFFFFFFFFFF):
        return struct.pack("<Q", alpha_word) + struct.pack("<HHI", color0, color1, 0x00000000)

    left = make_block(0xF800, 0xF800)  # red, both ref colors red -> unambiguous
    right = make_block(0x07E0, 0x07E0)  # green
    data = left + right
    rgba = decode_dxt3(data, width=8, height=4)
    assert (rgba[:, 0:4, 0] == 255).all() and (rgba[:, 0:4, 1] == 0).all()  # left = red
    assert (rgba[:, 4:8, 1] == 255).all() and (rgba[:, 4:8, 0] == 0).all()  # right = green
