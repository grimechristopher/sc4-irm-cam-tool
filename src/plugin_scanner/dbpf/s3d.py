"""S3D (SimCity 4 3D model) mesh parser.

Format understood by directly parsing real S3D content extracted from this
project's own installed Plugins folder during design (see
docs/superpowers/plans/2026-07-15-im-lot-renderer.md for the exact byte
layout this implements) -- an SC4PIM-X reference copy was consulted only to
know where to look in the file, never copied from. Scope is deliberately
narrow: single LOD, single static frame (the ANIM chunk is skipped
entirely -- these are static industrial buildings, and every real lot
surveyed uses the base VERT positions with no meaningful animation).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np


class S3DParseError(ValueError):
    pass


@dataclass
class S3DModel:
    minor_revision: int
    positions: np.ndarray  # (N, 3) float32
    uvs: np.ndarray  # (N, 2) float32
    faces: np.ndarray  # (T, 3) uint16 -- vertex indices per triangle
    material_texture_ids: list[int]  # one per material, in MATS order


def _read_head(buf: bytes) -> tuple[int, bytes]:
    if buf[:4] != b"HEAD":
        raise S3DParseError(f"expected HEAD chunk, got {buf[:4]!r}")
    minor_revision = struct.unpack("<H", buf[10:12])[0]
    return minor_revision, buf[12:]


def _read_vert(buf: bytes, minor_revision: int) -> tuple[np.ndarray, np.ndarray, bytes]:
    if buf[:4] != b"VERT":
        raise S3DParseError(f"expected VERT chunk, got {buf[:4]!r}")
    nbr_blocks = struct.unpack("<I", buf[8:12])[0]
    buf = buf[12:]

    all_positions = []
    all_uvs = []
    for _ in range(nbr_blocks):
        count = struct.unpack("<H", buf[2:4])[0]
        if minor_revision >= 4:
            fmt = struct.unpack("<I", buf[4:8])[0]
        else:
            fmt = struct.unpack("<H", buf[4:6])[0]
        buf = buf[8:]

        if fmt & 0x80000000:
            # Modern (minor_revision >= 4) bitmask fmt: high bit is the
            # "extended format" flag; bits 0-1 = nbr coord sets, bits 8-9 =
            # nbr color sets, bits 14-15 = nbr texture-coord sets.
            coords_n = fmt & 3
            colors_n = (fmt >> 8) & 3
            texs_n = (fmt >> 14) & 3
        else:
            # Legacy fixed-enum fmt codes (pre-revision-4): each maps to a
            # fixed (coords, colors, texcoords) set count.
            coords_n, colors_n, texs_n = {
                1: (1, 1, 0), 2: (1, 0, 1), 3: (1, 0, 2), 10: (1, 1, 1), 11: (1, 1, 2),
            }[fmt]

        vertex_size = 12 * coords_n + 4 * colors_n + 8 * texs_n
        block_bytes = buf[: count * vertex_size]
        buf = buf[count * vertex_size :]

        arr = np.frombuffer(block_bytes, dtype=np.uint8).reshape(count, vertex_size)
        positions = arr[:, 0:12].copy().view("<f4").reshape(count, 3)
        offset = 12 * coords_n + 4 * colors_n
        if texs_n:
            uvs = arr[:, offset : offset + 8].copy().view("<f4").reshape(count, 2)
        else:
            uvs = np.zeros((count, 2), dtype=np.float32)

        all_positions.append(positions)
        all_uvs.append(uvs)

    positions = np.concatenate(all_positions, axis=0) if all_positions else np.zeros((0, 3), dtype=np.float32)
    uvs = np.concatenate(all_uvs, axis=0) if all_uvs else np.zeros((0, 2), dtype=np.float32)
    return positions, uvs, buf


def _read_indx(buf: bytes) -> tuple[np.ndarray, bytes]:
    if buf[:4] != b"INDX":
        raise S3DParseError(f"expected INDX chunk, got {buf[:4]!r}")
    nbr_blocks = struct.unpack("<I", buf[8:12])[0]
    buf = buf[12:]

    all_indices = []
    for _ in range(nbr_blocks):
        count = struct.unpack("<H", buf[4:6])[0]
        buf = buf[6:]
        indices = np.frombuffer(buf[: count * 2], dtype="<u2")
        all_indices.append(indices)
        buf = buf[count * 2 :]

    indices = np.concatenate(all_indices) if all_indices else np.zeros((0,), dtype=np.uint16)
    return indices, buf


def _read_prim(buf: bytes) -> tuple[list[tuple[int, int]], bytes]:
    """Returns a list of (first, length) triangle-list ranges into the flat
    INDX array (read separately) -- caller builds the actual face array.
    """
    if buf[:4] != b"PRIM":
        raise S3DParseError(f"expected PRIM chunk, got {buf[:4]!r}")
    nbr_blocks = struct.unpack("<I", buf[8:12])[0]
    buf = buf[12:]

    ranges = []
    for _ in range(nbr_blocks):
        nbr_prims = struct.unpack("<H", buf[0:2])[0]
        buf = buf[2:]
        for _ in range(nbr_prims):
            _typ, first, length = struct.unpack("<III", buf[0:12])
            buf = buf[12:]
            ranges.append((first, length))

    return ranges, buf


def _read_mats(buf: bytes, minor_revision: int) -> list[int]:
    if buf[:4] != b"MATS":
        raise S3DParseError(f"expected MATS chunk, got {buf[:4]!r}")
    nbr_blocks = struct.unpack("<I", buf[8:12])[0]
    buf = buf[12:]

    texture_ids = []
    for _ in range(nbr_blocks):
        texture_count = buf[15]
        buf = buf[16:]
        for _ in range(texture_count):
            texture_id = struct.unpack("<I", buf[0:4])[0]
            buf = buf[6:]  # textureID(4) + wrapS/wrapT(2)
            if minor_revision == 5:
                buf = buf[2:]  # magFilter/minFilter
            buf = buf[4:]  # two unused uint16s
            anim_name_len = buf[0]
            buf = buf[1 + anim_name_len :]
            texture_ids.append(texture_id)

    return texture_ids


def parse_s3d(data: bytes) -> S3DModel:
    if data[:4] != b"3DMD":
        raise S3DParseError(f"expected 3DMD magic, got {data[:4]!r}")

    try:
        buf = data[8:]
        minor_revision, buf = _read_head(buf)
        positions, uvs, buf = _read_vert(buf, minor_revision)
        flat_indices, buf = _read_indx(buf)
        prim_ranges, buf = _read_prim(buf)
        material_texture_ids = _read_mats(buf, minor_revision)

        triangles = []
        for first, length in prim_ranges:
            block = flat_indices[first : first + length]
            triangles.append(block.reshape(-1, 3))
        faces = np.concatenate(triangles, axis=0) if triangles else np.zeros((0, 3), dtype=np.uint16)
    except S3DParseError:
        # Already a clean domain error (e.g. an unexpected chunk magic) --
        # let it through as-is rather than wrapping it a second time.
        raise
    except (struct.error, IndexError, KeyError, ValueError) as e:
        # Any other failure here means the bytes ran out, or a field held a
        # value this parser doesn't recognize (e.g. an unknown legacy VERT
        # format code, or a chunk truncated mid-block causing a numpy
        # reshape mismatch). This parser runs over untrusted files pulled
        # from a Plugins folder, so callers should always get a clean
        # S3DParseError on malformed input rather than a raw stdlib/numpy
        # exception.
        raise S3DParseError(f"malformed or truncated S3D data: {e}") from e

    return S3DModel(
        minor_revision=minor_revision,
        positions=positions,
        uvs=uvs,
        faces=faces,
        material_texture_ids=material_texture_ids,
    )
