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
