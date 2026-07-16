"""FSH (Maxis texture) parser.

Container/header layout understood by directly parsing real FSH content
extracted from this project's own installed Plugins folder during design
(see docs/superpowers/plans/2026-07-15-im-lot-renderer.md). DXT1/DXT3 pixel
decoding (added in later tasks) implements the public, standard S3TC
block-compression algorithm -- not something specific to or copied from any
SC4 tool.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np


class FSHParseError(ValueError):
    pass


FORMAT_DXT1 = 0x60
FORMAT_DXT3 = 0x61


@dataclass
class FSHEntry:
    format_code: int
    width: int
    height: int
    mip_count: int
    pixel_data: bytes  # base (mip 0) level only -- this feature never needs mips


def parse_fsh_header(data: bytes) -> list[FSHEntry]:
    if data[:4] != b"SHPI":
        raise FSHParseError(f"expected SHPI magic, got {data[:4]!r}")

    try:
        num_entries = struct.unpack("<I", data[8:12])[0]
        buf = data[16:]
        directory: list[int] = []
        for _ in range(num_entries):
            offset = struct.unpack("<I", buf[4:8])[0]
            directory.append(offset)
            buf = buf[8:]

        entries = []
        for i, offset in enumerate(directory):
            next_offset = directory[i + 1] if i + 1 < len(directory) else len(data)
            header = data[offset : offset + 16]
            record_byte = header[0]
            format_code = record_byte & 0x7F
            width, height = struct.unpack("<HH", header[4:8])
            y_offset = struct.unpack("<H", header[14:16])[0]
            mip_count = (y_offset >> 12) & 0x0F
            pixel_data = data[offset + 16 : next_offset]
            entries.append(
                FSHEntry(
                    format_code=format_code,
                    width=width,
                    height=height,
                    mip_count=mip_count,
                    pixel_data=pixel_data,
                )
            )
    except FSHParseError:
        # Already a clean domain error -- let it through as-is rather than
        # wrapping it a second time.
        raise
    except (struct.error, IndexError, KeyError, ValueError) as e:
        # This parser runs over untrusted files pulled from a Plugins
        # folder, so callers should always get a clean FSHParseError on
        # malformed/truncated input rather than a raw stdlib exception.
        raise FSHParseError(f"malformed or truncated FSH data: {e}") from e

    return entries


def _unpack_565(v: np.ndarray) -> np.ndarray:
    """v: (...,) uint32 array of raw RGB565 values -> (..., 3) uint8 RGB."""
    r5 = (v >> 11) & 0x1F
    g6 = (v >> 5) & 0x3F
    b5 = v & 0x1F
    r8 = (r5 << 3) | (r5 >> 2)
    g8 = (g6 << 2) | (g6 >> 4)
    b8 = (b5 << 3) | (b5 >> 2)
    return np.stack([r8, g8, b8], axis=-1).astype(np.uint8)


def decode_dxt1(data: bytes, width: int, height: int) -> np.ndarray:
    """Decode a DXT1 (BC1) block stream to an (height, width, 4) uint8 RGBA array.

    DXT1 is the public, standard S3TC block-compression format: each 4x4
    pixel block is 8 bytes -- two RGB565 reference colors followed by 4
    bytes of 2-bit-per-pixel indices. When color0 > color1 (as raw uint16)
    the block is 4-color interpolated mode; otherwise it's 3-color mode
    with index 3 meaning fully transparent.
    """
    if width % 4 != 0 or height % 4 != 0:
        raise FSHParseError(
            f"DXT1 width/height must be multiples of 4, got {width}x{height}"
        )

    blocks_x = width // 4
    blocks_y = height // 4
    num_blocks = blocks_x * blocks_y
    needed = num_blocks * 8
    if len(data) < needed:
        raise FSHParseError(
            f"DXT1 pixel data too short: need {needed} bytes for a "
            f"{width}x{height} image, got {len(data)}"
        )

    raw = np.frombuffer(data[:needed], dtype=np.uint8).reshape(num_blocks, 8)

    color0 = raw[:, 0].astype(np.uint32) | (raw[:, 1].astype(np.uint32) << 8)
    color1 = raw[:, 2].astype(np.uint32) | (raw[:, 3].astype(np.uint32) << 8)
    indices = (
        raw[:, 4].astype(np.uint32)
        | (raw[:, 5].astype(np.uint32) << 8)
        | (raw[:, 6].astype(np.uint32) << 16)
        | (raw[:, 7].astype(np.uint32) << 24)
    )

    c0 = _unpack_565(color0).astype(np.int32)  # (num_blocks, 3)
    c1 = _unpack_565(color1).astype(np.int32)
    four_color = color0 > color1  # (num_blocks,)

    # Weights per the BC1/S3TC spec: in 4-color mode color2/color3 sit 1/3
    # and 2/3 of the way from color0 to color1; in 3-color mode color2 is
    # the plain midpoint and color3 is unused (transparent instead).
    c2_4c = (2 * c0 + c1) // 3
    c3_4c = (c0 + 2 * c1) // 3
    c2_3c = (c0 + c1) // 2
    c2 = np.where(four_color[:, None], c2_4c, c2_3c)
    c3 = np.where(four_color[:, None], c3_4c, 0)  # transparent-mode color3 is unused (alpha=0)

    palette = np.stack([c0, c1, c2, c3], axis=1)  # (num_blocks, 4, 3)
    # Colors 0-2 are always opaque; index 3 is transparent only in 3-color mode.
    alpha_table = np.full((num_blocks, 4), 255, dtype=np.uint8)
    alpha_table[~four_color, 3] = 0

    # Each block's 16 pixel indices are packed 2 bits per pixel, pixel 0 (the
    # block's top-left texel) in the lowest bits, in raster order.
    shifts = (2 * np.arange(16)).astype(np.uint32)
    codes = (indices[:, None] >> shifts) & 0x3  # (num_blocks, 16)
    block_ids = np.arange(num_blocks)[:, None]
    rgb = palette[block_ids, codes]  # (num_blocks, 16, 3)
    alpha = alpha_table[block_ids, codes]  # (num_blocks, 16)
    blocks = np.concatenate([rgb, alpha[..., None]], axis=-1).astype(np.uint8)
    out = (
        blocks.reshape(blocks_y, blocks_x, 4, 4, 4)
        # (block-row, block-col, pixel-row, pixel-col, channel) -> swap
        # block-col and pixel-row so reshape below lays out full image
        # scanlines: each block-row becomes 4 real rows, each spanning all
        # block-cols left to right.
        .transpose(0, 2, 1, 3, 4)
        .reshape(height, width, 4)
    )
    return out


def decode_dxt3(data: bytes, width: int, height: int) -> np.ndarray:
    """Decode a DXT3 (BC2) block stream to an (height, width, 4) uint8 RGBA array.

    Unlike DXT1, alpha is stored explicitly (4 bits/pixel, no interpolation)
    and the color block always uses 4-color interpolation -- there is no
    punch-through-alpha variant, since alpha is already handled separately.
    """
    if width % 4 != 0 or height % 4 != 0:
        raise FSHParseError(
            f"DXT3 width/height must be multiples of 4, got {width}x{height}"
        )
    blocks_x = width // 4
    blocks_y = height // 4
    num_blocks = blocks_x * blocks_y
    if len(data) < num_blocks * 16:
        raise FSHParseError(
            f"DXT3 pixel data too short: need {num_blocks * 16} bytes for a "
            f"{width}x{height} image, got {len(data)}"
        )

    raw = np.frombuffer(data[: num_blocks * 16], dtype=np.uint8).reshape(num_blocks, 16)
    alpha_bytes = raw[:, 0:8]  # 8 bytes = 16 nibbles per block, one per pixel
    color0 = raw[:, 8].astype(np.uint32) | (raw[:, 9].astype(np.uint32) << 8)
    color1 = raw[:, 10].astype(np.uint32) | (raw[:, 11].astype(np.uint32) << 8)
    indices = (
        raw[:, 12].astype(np.uint32)
        | (raw[:, 13].astype(np.uint32) << 8)
        | (raw[:, 14].astype(np.uint32) << 16)
        | (raw[:, 15].astype(np.uint32) << 24)
    )

    c0 = _unpack_565(color0).astype(np.int32)
    c1 = _unpack_565(color1).astype(np.int32)
    c2 = (2 * c0 + c1) // 3  # DXT3 always 4-color mode, no punch-through variant
    c3 = (c0 + 2 * c1) // 3
    palette = np.stack([c0, c1, c2, c3], axis=1)  # (num_blocks, 4, 3)

    shifts = (2 * np.arange(16)).astype(np.uint32)  # 2 bits per pixel, pixel i at bit 2*i
    codes = (indices[:, None] >> shifts) & 0x3  # (num_blocks, 16)
    block_ids = np.arange(num_blocks)[:, None]
    rgb = palette[block_ids, codes]  # (num_blocks, 16, 3)

    # Alpha: nibble i is in byte i//2, low nibble if i even else high nibble.
    nibble_bytes = alpha_bytes[:, np.arange(16) // 2]  # (num_blocks, 16)
    is_high_nibble = np.arange(16) % 2 == 1
    nibble = np.where(is_high_nibble, nibble_bytes >> 4, nibble_bytes & 0x0F)
    alpha = (nibble.astype(np.uint32) * 17).astype(np.uint8)  # 4-bit (0-15) -> 8-bit (0-255)

    blocks = np.concatenate([rgb, alpha[..., None]], axis=-1).astype(np.uint8)  # (num_blocks, 16, 4)
    # Reshape (num_blocks, 16, 4) -> (blocks_y, blocks_x, 4, 4, 4) -> transpose
    # block-row/pixel-row so scanlines read correctly -> (height, width, 4).
    out = (
        blocks.reshape(blocks_y, blocks_x, 4, 4, 4)
        .transpose(0, 2, 1, 3, 4)
        .reshape(height, width, 4)
    )
    return out
