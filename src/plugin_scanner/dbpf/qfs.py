"""QFS / EA RefPack decompression for SimCity 4 DBPF entries.

Independently implemented from the well-documented RefPack control-byte
scheme (a variant of LZ77 used across EA/Maxis titles). Verified against a
real compressed exemplar from an installed SC4 lot during design — see
docs/superpowers/specs/2026-07-13-irm-cam-compat-tool-design.md.

Only decoding is implemented. This tool never writes compressed output (all
generated exemplars use the plain-text DBPF format), so an encoder is out of
scope.
"""
from __future__ import annotations


def decode(data: bytes) -> bytes | None:
    """Decompress a RefPack stream. Returns None on malformed input."""
    if len(data) < 5 or data[0] not in (0x10, 0x11) or data[1] != 0xFB:
        return None

    pos = 2
    size = (data[pos] << 16) | (data[pos + 1] << 8) | data[pos + 2]
    pos += 3
    if data[0] & 0x01:
        # Large-header variant: an extra size byte we don't need (the
        # 3-byte field above already gives us the full uncompressed size
        # for every stream this tool encounters).
        pos += 1

    out = bytearray()
    n = len(data)

    while pos < n:
        c0 = data[pos]
        pos += 1

        if c0 >= 0xFC:
            # 0xFC-0xFF: trailing literal-only token, no copy. Low 2 bits
            # give the final 0-3 literal bytes; stream ends after this.
            num_literal = c0 & 0x03
            out.extend(data[pos : pos + num_literal])
            pos += num_literal
            break

        if c0 <= 0x7F:
            # 0x00-0x7F: 1-byte offset form, length 3-10, offset 1-1024.
            if pos + 1 > n:
                return None
            c1 = data[pos]
            pos += 1
            num_literal = c0 & 0x03
            copy_len = ((c0 & 0x1C) >> 2) + 3
            copy_offset = ((c0 & 0x60) << 3) + c1 + 1
        elif c0 <= 0xBF:
            # 0x80-0xBF: 2-byte offset form, length 4-67, offset 1-16384.
            if pos + 2 > n:
                return None
            c1, c2 = data[pos], data[pos + 1]
            pos += 2
            num_literal = (c1 >> 6) & 0x03
            copy_len = (c0 & 0x3F) + 4
            copy_offset = ((c1 & 0x3F) << 8) + c2 + 1
        elif c0 <= 0xDF:
            # 0xC0-0xDF: 3-byte offset form, length 5-1028, offset 1-131072.
            if pos + 3 > n:
                return None
            c1, c2, c3 = data[pos], data[pos + 1], data[pos + 2]
            pos += 3
            num_literal = c0 & 0x03
            copy_len = ((c0 & 0x0C) << 6) + c3 + 5
            copy_offset = ((c0 & 0x10) << 12) + (c1 << 8) + c2 + 1
        else:
            # 0xE0-0xFB: literal-only run, no copy. Length is a multiple
            # of 4 (4-128 bytes), encoded in the low 5 bits.
            num_literal = (c0 & 0x1F) * 4 + 4
            out.extend(data[pos : pos + num_literal])
            pos += num_literal
            continue

        out.extend(data[pos : pos + num_literal])
        pos += num_literal

        src = len(out) - copy_offset
        if src < 0:
            return None
        for i in range(copy_len):
            out.append(out[src + i])

    if len(out) != size:
        return None
    return bytes(out)
