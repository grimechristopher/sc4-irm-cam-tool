# I-M Lot Renderer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Render a real, textured 200x200 PNG for each of the 143 (of 145) no-thumbnail I-M lots that have a resolvable S3D model + FSH texture(s) somewhere in the installed Plugins folder, and merge those images into the review tool's `data.json` exactly like the existing embedded thumbnails.

**Architecture:** Two clean-room binary-format parsers (`dbpf/s3d.py`, `dbpf/fsh.py`) alongside the existing DBPF/QFS/exemplar modules, a new cross-package TGI resolver (`resource_index.py` — nothing in this codebase currently searches beyond a single package's own folder), and a NumPy software rasterizer (`render.py`, no GPU dependency). A final pipeline script ties these together and regenerates the review tool.

**Tech Stack:** Python, NumPy (rasterizer + pixel-format math only — no new third-party dependency), the project's existing `dbpf/container.py` (DBPF index) and `dbpf/qfs.py` (RefPack decompression, reused unchanged for both S3D and FSH entries).

---

## Background this plan builds on (already verified against real files, not assumed)

Every fact below was confirmed by directly reading and parsing real files from this project's own installed Plugins folder during design — not taken from the SC4PIM-X reference source, which was consulted only to understand *where to look*, never copied. Concrete numbers:

- **S3D container:** magic `3DMD` (4 bytes) + 4-byte unused length, then chunks in fixed order, each starting with a 4-byte tag + 4-byte declared length (declared length is not used for navigation — chunks are walked by their own internal structure, matching the real file's actual layout): `HEAD` (12 bytes: tag+len+`<HH` majorRev/minorRev), `VERT`, `INDX`, `PRIM`, `MATS`, `ANIM` (not needed — these are static buildings, we only ever render the base `VERT` positions).
- **VERT** block: tag+len+`<I` nbrBlock, then per block: 2 unused bytes + `<H` count, then (if minorRev >= 4) a `<I` format bitmask, else a legacy `<HH` format/stride pair. Format bitmask (when bit 0x80000000 is set): `coordsNb = fmt & 3`, `colorsNb = (fmt >> 8) & 3`, `texsNb = (fmt >> 14) & 3`. Vertex size = `12*coordsNb + 4*colorsNb + 8*texsNb` bytes; layout per vertex is position (3x float32) then packed colors (uint32 each) then UVs (2x float32 each). All 143 real lots use `minorRev == 5` and format `0x8000_0021` (`coordsNb=1, colorsNb=0, texsNb=1` — position + one UV set, no vertex colors).
- **INDX** block: tag+len+`<I` nbrBlock, then per block: 4 unused bytes + `<H` count, then `count` x `<H` vertex indices (triangle list, grouped by `PRIM`).
- **PRIM** block: tag+len+`<I` nbrBlock, then per block: `<H` nbrPrims, then per prim: `<III` (type, first index, index count). Every real lot uses a single triangle-list primitive per block.
- **MATS** block: tag+len+`<I` nbrBlock, then per material: `<I` flags, 4 unused bytes (alphaFunc/depthFunc/srcBlend/dstBlend), `<H` alphaThreshold, 4 unused bytes, 1 unused byte, 1 byte textureCount (byte 15 of the 16-byte material header) — then per texture: `<I` textureID, 2 unused bytes (wrapS/wrapT), **if minorRev == 5** 2 more unused bytes (mag/min filter), then 4 unused bytes, then 1 byte animNameLen + that many bytes of an (unused) animation name.
- **Model resolution:** a Building exemplar's model is found via property `0x27812821` ("Resource Key Type 1", 3 uint32 values = type/group/instance) with `0x27812820` ("Type 0") as fallback if absent — confirmed on all 145 lots, both shaped identically (a single TGI, never an array). The resolved type is always `0x5AD0E817`.
- **Cross-package resolution is required, not optional:** the S3D model is very often *not* in the same DBPF file as the Building exemplar, and often not even in the same installed package — many lots depend on shared "BSC" model/prop packs installed separately. A per-lot, per-package search misses 141 of 145; searching the *entire* Plugins install resolves 143 of 145 (confirmed empirically). The 2 that never resolve are missing data, not a parsing gap (one lot's model TGI isn't present anywhere in the install; one lot's resource-key property is literally all zeros) — these are accepted exceptions, not bugs to chase.
- **FSH container:** magic `SHPI` (4 bytes) + `<I` size + `<I` num_entries + `<I` dir_id, then `num_entries` directory entries of (4-byte name, `<I` absolute file offset). Each entry's bitmap header (at its offset): 1 byte record_byte + 3-byte little-endian block_size + `<HH` width/height + 4x `<H` (x_center, y_center, x_offset, y_offset — only y_offset matters: `mip_count = (y_offset >> 12) & 0x0F`). `format_code = record_byte & 0x7F`. Pixel data for the base mip (mip 0) starts immediately after this 16-byte bitmap header.
- **FSH texture resolution:** a material's `textureID` (from MATS, above) is *not* a full TGI — the real FSH entry's TGI is `(0x7AB50E44, <same group as the resolved S3D model>, textureID)`. Confirmed exactly on multiple real lots.
- **Pixel formats actually used across all 143 resolvable lots: only two.** `0x60` (DXT1, 83 uses) and `0x61` (DXT3, 60 uses). No 32-bit, 24-bit, RGB565, ARGB1555, ARGB4444, or DXT5 appears anywhere in this dataset — the decoder only needs to support these two, both public/standard S3TC block-compression formats (not SC4-proprietary), independent of any PIM-X reference.
- **Both S3D and FSH DBPF entries are RefPack/QFS-compressed with one quirk:** the entry's raw bytes have a 4-byte prefix (a redundant copy of the entry's own on-disk size) *before* the actual RefPack stream (which itself starts with the `0x10 0xFB` or `0x11 0xFB` signature this project's existing `dbpf/qfs.py:decode` already expects at offset 0). So both must be decompressed as `qfs.decode(entry_bytes[4:])`, not `qfs.decode(entry_bytes)`.

Two real fixture files (extracted directly from the current installed Plugins folder, containing exactly the bytes described above) already exist at:
- `tests/fixtures/s3d_lowes_dctr.bin` — 440 bytes, decompressed S3D content (`3DMD`), 7 vertices, 18 indices (6 triangles), 1 material referencing textureID `0x30000`.
- `tests/fixtures/fsh_lowes_dctr_dxt1.bin` — 1088 bytes, decompressed FSH content (`SHPI`), 1 entry, format `0x60` (DXT1), 64x32, mip_count 0.
- `tests/fixtures/fsh_dxt3_sample.bin` — 1088 bytes, decompressed FSH content (`SHPI`), 1 entry, format `0x61` (DXT3), 32x32, mip_count 0.

---

## Task 1: S3D chunk parser

**Files:**
- Create: `src/plugin_scanner/dbpf/s3d.py`
- Test: `tests/dbpf/test_s3d.py`

- [ ] **Step 1: Write the failing test against the real fixture**

```python
# tests/dbpf/test_s3d.py
from pathlib import Path

from plugin_scanner.dbpf.s3d import S3DModel, parse_s3d

FIXTURE = Path(__file__).parent.parent / "fixtures" / "s3d_lowes_dctr.bin"


def test_parse_s3d_real_fixture():
    data = FIXTURE.read_bytes()
    model = parse_s3d(data)

    assert isinstance(model, S3DModel)
    assert model.minor_revision == 5
    assert model.positions.shape == (7, 3)
    assert model.uvs.shape == (7, 2)
    assert model.faces.shape == (6, 3)  # 18 indices / 3 per triangle
    assert model.material_texture_ids == [0x30000]


def test_parse_s3d_rejects_bad_magic():
    import pytest

    with pytest.raises(ValueError, match="3DMD"):
        parse_s3d(b"NOTS3DDATA")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/dbpf/test_s3d.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'plugin_scanner.dbpf.s3d'`

- [ ] **Step 3: Write the parser**

```python
# src/plugin_scanner/dbpf/s3d.py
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
            coords_n = fmt & 3
            colors_n = (fmt >> 8) & 3
            texs_n = (fmt >> 14) & 3
        else:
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


def _read_prim(buf: bytes) -> tuple[np.ndarray, bytes]:
    """Returns an (T, 3) uint16 face array built from the PRIM block's
    (first, length) triangle-list ranges applied to the flat INDX array --
    caller passes the flat indices in separately via _build_faces.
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

    return S3DModel(
        minor_revision=minor_revision,
        positions=positions,
        uvs=uvs,
        faces=faces,
        material_texture_ids=material_texture_ids,
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/dbpf/test_s3d.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/dbpf/s3d.py tests/dbpf/test_s3d.py tests/fixtures/s3d_lowes_dctr.bin
git commit -m "feat: add clean-room S3D mesh parser, verified against a real installed lot"
```

---

## Task 2: FSH header/directory parser (no pixel decode yet)

**Files:**
- Create: `src/plugin_scanner/dbpf/fsh.py`
- Test: `tests/dbpf/test_fsh.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/dbpf/test_fsh.py
from pathlib import Path

from plugin_scanner.dbpf.fsh import parse_fsh_header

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/dbpf/test_fsh.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'plugin_scanner.dbpf.fsh'`

- [ ] **Step 3: Write the header/directory parser**

```python
# src/plugin_scanner/dbpf/fsh.py
"""FSH (Maxis texture) parser.

Container/header layout understood by directly parsing real FSH content
extracted from this project's own installed Plugins folder during design
(see docs/superpowers/plans/2026-07-15-im-lot-renderer.md). DXT1/DXT3 pixel
decoding (added in Task 3/4) implements the public, standard S3TC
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
            FSHEntry(format_code=format_code, width=width, height=height, mip_count=mip_count, pixel_data=pixel_data)
        )

    return entries
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/dbpf/test_fsh.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/dbpf/fsh.py tests/dbpf/test_fsh.py tests/fixtures/fsh_lowes_dctr_dxt1.bin tests/fixtures/fsh_dxt3_sample.bin
git commit -m "feat: add FSH header/directory parser, verified against real fixtures"
```

---

## Task 3: DXT1 pixel decode

**Files:**
- Modify: `src/plugin_scanner/dbpf/fsh.py`
- Modify: `tests/dbpf/test_fsh.py`

- [ ] **Step 1: Write the failing test**

DXT1 blocks are 8 bytes per 4x4 pixel block: two RGB565 reference colors
(2 bytes each) followed by 4 bytes of 2-bit-per-pixel indices. Colors are
interpolated in 4-color mode when `color0 > color1` (as raw uint16), else
3-color + transparent mode. This is the standard, publicly documented S3TC
algorithm.

```python
# add to tests/dbpf/test_fsh.py
import numpy as np

from plugin_scanner.dbpf.fsh import decode_dxt1


def test_decode_dxt1_single_solid_block():
    # color0 = 0xF800 (pure red, 565), color1 = 0x001F (pure blue, 565).
    # color0 > color1, so 4-color interpolated mode. All 16 pixel indices
    # are 0 -> every pixel should be pure red (255, 0, 0), alpha 255.
    block = struct_pack_dxt1_block(color0=0xF800, color1=0x001F, indices=0x00000000)
    rgba = decode_dxt1(block, width=4, height=4)
    assert rgba.shape == (4, 4, 4)
    assert (rgba[:, :, 0] == 255).all()
    assert (rgba[:, :, 1] == 0).all()
    assert (rgba[:, :, 2] == 0).all()
    assert (rgba[:, :, 3] == 255).all()


def test_decode_dxt1_real_fixture_shape():
    from plugin_scanner.dbpf.fsh import parse_fsh_header

    entries = parse_fsh_header(DXT1_FIXTURE.read_bytes())
    entry = entries[0]
    rgba = decode_dxt1(entry.pixel_data, entry.width, entry.height)
    assert rgba.shape == (entry.height, entry.width, 4)
    assert rgba.dtype == np.uint8


def struct_pack_dxt1_block(color0: int, color1: int, indices: int) -> bytes:
    import struct as _struct

    return _struct.pack("<HHI", color0, color1, indices)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/dbpf/test_fsh.py -v`
Expected: FAIL with `ImportError: cannot import name 'decode_dxt1'`

- [ ] **Step 3: Implement DXT1 decoding**

```python
# add to src/plugin_scanner/dbpf/fsh.py
import numpy as np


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
    """Decode a DXT1 (BC1) block stream to an (height, width, 4) uint8 RGBA array."""
    blocks_x = width // 4
    blocks_y = height // 4
    num_blocks = blocks_x * blocks_y
    raw = np.frombuffer(data[: num_blocks * 8], dtype=np.uint8).reshape(num_blocks, 8)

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

    c2_4c = (2 * c0 + c1) // 3
    c3_4c = (c0 + 2 * c1) // 3
    c2_3c = (c0 + c1) // 2
    c2 = np.where(four_color[:, None], c2_4c, c2_3c)
    c3 = np.where(four_color[:, None], c3_4c, 0)  # transparent-mode color3 is unused (alpha=0)

    palette = np.stack([c0, c1, c2, c3], axis=1)  # (num_blocks, 4, 3)
    # Colors 0-2 are always opaque; index 3 is transparent only in 3-color mode.
    alpha_table = np.full((num_blocks, 4), 255, dtype=np.uint8)
    alpha_table[~four_color, 3] = 0

    out = np.zeros((height, width, 4), dtype=np.uint8)
    for by in range(blocks_y):
        for bx in range(blocks_x):
            b = by * blocks_x + bx
            idx_bits = indices[b]
            for py in range(4):
                for px in range(4):
                    pixel_i = py * 4 + px
                    code = (idx_bits >> (2 * pixel_i)) & 0x3
                    out[by * 4 + py, bx * 4 + px, 0:3] = palette[b, code]
                    out[by * 4 + py, bx * 4 + px, 3] = alpha_table[b, code]

    return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/dbpf/test_fsh.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/dbpf/fsh.py tests/dbpf/test_fsh.py
git commit -m "feat: add DXT1 (BC1) pixel decoding to the FSH parser"
```

---

## Task 4: DXT3 pixel decode

**Files:**
- Modify: `src/plugin_scanner/dbpf/fsh.py`
- Modify: `tests/dbpf/test_fsh.py`

- [ ] **Step 1: Write the failing test**

DXT3 blocks are 16 bytes per 4x4 pixel block: 8 bytes of explicit 4-bit
alpha (16 pixels, one nibble each) followed by 8 bytes in the *same* layout
as a DXT1 color block, except DXT3 always uses 4-color interpolation
(alpha is stored separately, so there's no punch-through-alpha variant).

```python
# add to tests/dbpf/test_fsh.py
from plugin_scanner.dbpf.fsh import decode_dxt3


def test_decode_dxt3_single_block_alpha_and_color():
    import struct as _struct

    # All alpha nibbles = 0xF (full opacity, 15*17=255). Color block:
    # color0=0xF800 (red), color1=0x001F (blue), all indices 0 -> pure red.
    alpha_bytes = _struct.pack("<Q", 0xFFFFFFFFFFFFFFFF)
    color_bytes = _struct.pack("<HHI", 0xF800, 0x001F, 0x00000000)
    block = alpha_bytes + color_bytes
    rgba = decode_dxt3(block, width=4, height=4)
    assert rgba.shape == (4, 4, 4)
    assert (rgba[:, :, 0] == 255).all()
    assert (rgba[:, :, 3] == 255).all()


def test_decode_dxt3_real_fixture_shape():
    from plugin_scanner.dbpf.fsh import parse_fsh_header

    entries = parse_fsh_header(DXT3_FIXTURE.read_bytes())
    entry = entries[0]
    rgba = decode_dxt3(entry.pixel_data, entry.width, entry.height)
    assert rgba.shape == (entry.height, entry.width, 4)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/dbpf/test_fsh.py -v`
Expected: FAIL with `ImportError: cannot import name 'decode_dxt3'`

- [ ] **Step 3: Implement DXT3 decoding**

```python
# add to src/plugin_scanner/dbpf/fsh.py
def decode_dxt3(data: bytes, width: int, height: int) -> np.ndarray:
    """Decode a DXT3 (BC2) block stream to an (height, width, 4) uint8 RGBA array."""
    blocks_x = width // 4
    blocks_y = height // 4
    num_blocks = blocks_x * blocks_y
    raw = np.frombuffer(data[: num_blocks * 16], dtype=np.uint8).reshape(num_blocks, 16)

    alpha_bytes = raw[:, 0:8]  # 8 bytes = 16 nibbles per block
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

    out = np.zeros((height, width, 4), dtype=np.uint8)
    for by in range(blocks_y):
        for bx in range(blocks_x):
            b = by * blocks_x + bx
            idx_bits = indices[b]
            block_alpha_bytes = alpha_bytes[b]
            for py in range(4):
                for px in range(4):
                    pixel_i = py * 4 + px
                    nibble_byte = block_alpha_bytes[pixel_i // 2]
                    nibble = (nibble_byte >> 4) if (pixel_i % 2) else (nibble_byte & 0x0F)
                    alpha = int(nibble) * 17  # 4-bit (0-15) -> 8-bit (0-255)
                    code = (idx_bits >> (2 * pixel_i)) & 0x3
                    out[by * 4 + py, bx * 4 + px, 0:3] = palette[b, code]
                    out[by * 4 + py, bx * 4 + px, 3] = alpha

    return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/dbpf/test_fsh.py -v`
Expected: PASS (6 tests)

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/dbpf/fsh.py tests/dbpf/test_fsh.py
git commit -m "feat: add DXT3 (BC2) pixel decoding to the FSH parser"
```

---

## Task 5: Cross-package resource index

**Files:**
- Create: `src/plugin_scanner/resource_index.py`
- Test: `tests/test_resource_index.py`

**Context:** nothing in this codebase searches beyond a single package's own
folder today (`scanner.py`'s correlation logic is intentionally
folder-scoped). This feature needs the opposite: many S3D models and their
FSH textures live in a *different* installed package than the lot that
references them (confirmed empirically — resolving all 143 lots requires
searching the entire Plugins install, not just each lot's own package). This
module builds one flat index of every `(type, group, instance) -> file path`
across a Plugins root, built once and reused for every lookup (a fresh
per-lookup folder walk would be far too slow across ~8,700 real files).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_resource_index.py
from pathlib import Path

from plugin_scanner.dbpf.container import write_dbpf
from plugin_scanner.resource_index import ResourceIndex

EXEMPLAR_TYPE = 0x6534284A
S3D_TYPE = 0x5AD0E817


def test_index_finds_entry_across_multiple_files(tmp_path: Path):
    file_a = tmp_path / "package_a" / "building.sc4desc"
    file_a.parent.mkdir()
    file_a.write_bytes(write_dbpf([(EXEMPLAR_TYPE, 0x1111, 0x2222, b"exemplar payload")]))

    file_b = tmp_path / "package_b" / "shared_models.dat"
    file_b.parent.mkdir()
    file_b.write_bytes(write_dbpf([(S3D_TYPE, 0x3333, 0x4444, b"model payload")]))

    index = ResourceIndex.build(tmp_path)

    found = index.find(S3D_TYPE, 0x3333, 0x4444)
    assert found is not None
    path, entry = found
    assert path == file_b
    assert entry.type == S3D_TYPE

    assert index.find(S3D_TYPE, 0x9999, 0x9999) is None


def test_index_ignores_non_dbpf_files(tmp_path: Path):
    (tmp_path / "readme.txt").write_bytes(b"not a dbpf file")
    index = ResourceIndex.build(tmp_path)
    assert index.find(EXEMPLAR_TYPE, 0x1, 0x1) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_resource_index.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'plugin_scanner.resource_index'`

- [ ] **Step 3: Implement the index**

```python
# src/plugin_scanner/resource_index.py
"""A one-time, whole-Plugins-folder index of every DBPF entry's TGI, keyed
for fast lookup. Needed because many lots' S3D models and FSH textures live
in a different installed package than the lot itself (shared model/prop
packs) -- a per-lot folder search misses the majority of them, confirmed
empirically during design (see the render-tool plan). Building this index
once and reusing it for every lot avoids re-walking the entire Plugins
folder per lookup.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .dbpf.container import IndexEntry, read_index


@dataclass
class ResourceIndex:
    _by_tgi: dict[tuple[int, int, int], Path]

    @staticmethod
    def build(plugins_root: Path) -> "ResourceIndex":
        by_tgi: dict[tuple[int, int, int], Path] = {}
        for path in plugins_root.rglob("*"):
            if not path.is_file():
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if data[:4] != b"DBPF":
                continue
            try:
                entries = read_index(data)
            except Exception:
                continue
            for entry in entries:
                key = (entry.type, entry.group, entry.instance)
                by_tgi.setdefault(key, path)
        return ResourceIndex(_by_tgi=by_tgi)

    def find(self, type_: int, group: int, instance: int) -> tuple[Path, IndexEntry] | None:
        path = self._by_tgi.get((type_, group, instance))
        if path is None:
            return None
        data = path.read_bytes()
        entries = read_index(data)
        entry = next((e for e in entries if (e.type, e.group, e.instance) == (type_, group, instance)), None)
        if entry is None:
            return None
        return path, entry
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_resource_index.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/resource_index.py tests/test_resource_index.py
git commit -m "feat: add whole-Plugins-folder resource index for cross-package model/texture lookup"
```

---

## Task 6: NumPy software rasterizer

**Files:**
- Create: `src/plugin_scanner/render.py`
- Test: `tests/test_render.py`

**Scope:** project a textured triangle mesh into a fixed camera view,
z-buffer, sample the texture, flat-shade from one fixed light direction, and
write a PNG. No anti-aliasing, no smooth shading — this only needs to be
good enough to tell old-brick from modern at a glance.

- [ ] **Step 1: Write the failing test — a single flat quad**

```python
# tests/test_render.py
import numpy as np

from plugin_scanner.render import render_to_rgba, write_png


def test_render_flat_quad_facing_camera():
    # Two triangles forming a quad in the XY plane, facing +Z (toward a
    # camera looking down -Z), spanning the full [-1, 1] view volume after
    # projection (render_to_rgba uses an orthographic projection for this
    # unit test's simplicity -- the real camera setup is added in Task 7).
    positions = np.array(
        [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], dtype=np.float32
    )
    uvs = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    faces = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint16)

    # A 2x2 texture: solid red in the bottom-left, solid blue elsewhere.
    texture = np.zeros((2, 2, 4), dtype=np.uint8)
    texture[:, :, 3] = 255
    texture[1, 0] = [255, 0, 0, 255]  # row 1 (bottom, v=0) col 0 (u=0) -> red
    texture[0, 1] = [0, 0, 255, 255]

    image = render_to_rgba(positions, uvs, faces, texture, width=64, height=64)
    assert image.shape == (64, 64, 4)
    # Bottom-left corner of the quad should sample the red texel.
    assert image[60, 4, 0] > 200
    assert image[60, 4, 2] < 50


def test_write_png_produces_valid_png_signature(tmp_path):
    image = np.zeros((4, 4, 4), dtype=np.uint8)
    image[:, :, 3] = 255
    path = tmp_path / "out.png"
    write_png(image, path)
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_render.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'plugin_scanner.render'`

- [ ] **Step 3: Implement the rasterizer and PNG writer**

```python
# src/plugin_scanner/render.py
"""A deliberately simple NumPy software rasterizer -- no GPU, no new
third-party rendering dependency. Enough to judge a building's silhouette,
roofline, and texture at a glance; not a beauty renderer (no
anti-aliasing, no smooth shading).
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np


def _edge_function(ax, ay, bx, by, px, py):
    return (px - ax) * (by - ay) - (py - ay) * (bx - ax)


def render_to_rgba(
    positions: np.ndarray,
    uvs: np.ndarray,
    faces: np.ndarray,
    texture: np.ndarray,
    width: int,
    height: int,
) -> np.ndarray:
    """Orthographic projection (X, Y screen-mapped directly, Z used only for
    the depth buffer), single fixed light direction, nearest-neighbor
    texture sampling. `positions` are expected already in the [-1, 1] view
    volume on X/Y (camera setup and model-to-view transform are the
    pipeline script's job in Task 8, not this function's).
    """
    image = np.zeros((height, width, 4), dtype=np.uint8)
    depth = np.full((height, width), np.inf, dtype=np.float32)
    tex_h, tex_w = texture.shape[0], texture.shape[1]

    light_dir = np.array([0.4, 0.6, 0.7], dtype=np.float32)
    light_dir /= np.linalg.norm(light_dir)

    for face in faces:
        p0, p1, p2 = positions[face[0]], positions[face[1]], positions[face[2]]
        uv0, uv1, uv2 = uvs[face[0]], uvs[face[1]], uvs[face[2]]

        normal = np.cross(p1 - p0, p2 - p0)
        norm_len = np.linalg.norm(normal)
        if norm_len == 0:
            continue
        normal = normal / norm_len
        shade = max(0.25, float(np.dot(normal, light_dir)))  # 0.25 ambient floor

        sx0, sy0 = (p0[0] + 1) * 0.5 * width, (1 - (p0[1] + 1) * 0.5) * height
        sx1, sy1 = (p1[0] + 1) * 0.5 * width, (1 - (p1[1] + 1) * 0.5) * height
        sx2, sy2 = (p2[0] + 1) * 0.5 * width, (1 - (p2[1] + 1) * 0.5) * height

        min_x = max(0, int(np.floor(min(sx0, sx1, sx2))))
        max_x = min(width - 1, int(np.ceil(max(sx0, sx1, sx2))))
        min_y = max(0, int(np.floor(min(sy0, sy1, sy2))))
        max_y = min(height - 1, int(np.ceil(max(sy0, sy1, sy2))))
        if min_x > max_x or min_y > max_y:
            continue

        area = _edge_function(sx0, sy0, sx1, sy1, sx2, sy2)
        if area == 0:
            continue

        for py in range(min_y, max_y + 1):
            for px in range(min_x, max_x + 1):
                cx, cy = px + 0.5, py + 0.5
                w0 = _edge_function(sx1, sy1, sx2, sy2, cx, cy) / area
                w1 = _edge_function(sx2, sy2, sx0, sy0, cx, cy) / area
                w2 = _edge_function(sx0, sy0, sx1, sy1, cx, cy) / area
                if w0 < 0 or w1 < 0 or w2 < 0:
                    continue

                z = w0 * p0[2] + w1 * p1[2] + w2 * p2[2]
                if z >= depth[py, px]:
                    continue

                u = w0 * uv0[0] + w1 * uv1[0] + w2 * uv2[0]
                v = w0 * uv0[1] + w1 * uv1[1] + w2 * uv2[1]
                tx = min(tex_w - 1, max(0, int(u * tex_w)))
                ty = min(tex_h - 1, max(0, int((1 - v) * tex_h)))
                texel = texture[ty, tx]
                if texel[3] == 0:
                    continue

                depth[py, px] = z
                image[py, px, 0:3] = (texel[0:3].astype(np.float32) * shade).astype(np.uint8)
                image[py, px, 3] = texel[3]

    return image


def write_png(image: np.ndarray, path: Path) -> None:
    """Minimal PNG encoder (stdlib zlib only, no Pillow dependency) --
    8-bit RGBA, no interlacing, one zlib-compressed IDAT.
    """
    height, width = image.shape[0], image.shape[1]

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload))

    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))

    raw = bytearray()
    for row in range(height):
        raw.append(0)  # no filter
        raw.extend(image[row].tobytes())
    idat = chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    iend = chunk(b"IEND", b"")

    path.write_bytes(signature + ihdr + idat + iend)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_render.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/render.py tests/test_render.py
git commit -m "feat: add NumPy software rasterizer and minimal PNG writer"
```

---

## Task 7: Camera setup for a real building's bounding box

**Files:**
- Modify: `src/plugin_scanner/render.py`
- Modify: `tests/test_render.py`

**Context:** Task 6's `render_to_rgba` expects positions already inside the
`[-1, 1]` view volume. Real S3D positions are in arbitrary model-space
meters with no such normalization. This step adds the model-to-view
transform: an elevated three-quarter camera angle (chosen because that's
the angle that actually shows roofline, wall massing, and texture -- the
cues that distinguish old-brick from modern, per this feature's whole
purpose), fit to each model's own bounding box so buildings of any size
render at a consistent scale.

- [ ] **Step 1: Write the failing test**

```python
# add to tests/test_render.py
from plugin_scanner.render import fit_to_view


def test_fit_to_view_centers_and_scales_a_cube():
    # An axis-aligned cube from (0,0,0) to (10,10,10) in model space.
    positions = np.array(
        [[x, y, z] for x in (0, 10) for y in (0, 10) for z in (0, 10)],
        dtype=np.float32,
    )
    viewed = fit_to_view(positions)
    # Every coordinate must land inside the [-1, 1] cube after the
    # three-quarter elevated rotation + bounding-box-fit scale.
    assert viewed.shape == positions.shape
    assert np.all(viewed >= -1.0001)
    assert np.all(viewed <= 1.0001)
    # Some point must actually reach close to the view volume's edge --
    # otherwise the model isn't using the available space (fit is too
    # conservative).
    assert np.abs(viewed).max() > 0.9
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_render.py -v`
Expected: FAIL with `ImportError: cannot import name 'fit_to_view'`

- [ ] **Step 3: Implement the camera transform**

```python
# add to src/plugin_scanner/render.py
def fit_to_view(positions: np.ndarray) -> np.ndarray:
    """Center a model on its own bounding box, rotate to a fixed elevated
    three-quarter angle (yaw 35 deg, pitch 25 deg -- chosen to show
    roofline + two walls + texture, the cues this feature needs), then
    scale uniformly so the model fills the [-1, 1] view volume with a
    small margin.
    """
    center = (positions.min(axis=0) + positions.max(axis=0)) / 2.0
    centered = positions - center

    yaw = np.radians(35.0)
    pitch = np.radians(25.0)

    cos_y, sin_y = np.cos(yaw), np.sin(yaw)
    rot_yaw = np.array(
        [[cos_y, 0, sin_y], [0, 1, 0], [-sin_y, 0, cos_y]], dtype=np.float32
    )
    cos_p, sin_p = np.cos(pitch), np.sin(pitch)
    rot_pitch = np.array(
        [[1, 0, 0], [0, cos_p, -sin_p], [0, sin_p, cos_p]], dtype=np.float32
    )

    rotated = centered @ rot_yaw.T @ rot_pitch.T

    extent = np.abs(rotated).max()
    if extent == 0:
        return rotated
    scale = 0.9 / extent  # 0.9 leaves a small margin inside [-1, 1]
    return rotated * scale
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_render.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/render.py tests/test_render.py
git commit -m "feat: add bounding-box-fit three-quarter camera transform"
```

---

## Task 8: Pipeline script — render all 145, verify 143 succeed, merge into the review tool

**Files:**
- Create: `scripts/render_im_lots.py` (not part of the tested `src/plugin_scanner` package — this is a one-off data-generation script, matching how the review tool's `data.json` has been produced throughout this project)

**Context:** this ties every prior task together against the real
database and real Plugins folder, and is verified against the real,
already-known acceptance bar: 143 of 145 succeed; `a8fbd372:14de61ae` and
`a8fbd372:10f12b2b` are accepted, understood exceptions (missing
dependency; all-zero resource-key data), not bugs — the script must not
silently swallow *other* failures, only these two specific, already-
diagnosed TGIs.

- [ ] **Step 1: Write the pipeline script**

```python
# scripts/render_im_lots.py
"""Render real textured images for the I-M lots with no embedded PNG
thumbnail, and merge them into the review tool's data.json. One-off data
generation script, not part of the tested plugin_scanner package -- see
docs/superpowers/plans/2026-07-15-im-lot-renderer.md.
"""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from plugin_scanner.dbpf.container import read_index
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.dbpf.fsh import FORMAT_DXT1, FORMAT_DXT3, decode_dxt1, decode_dxt3, parse_fsh_header
from plugin_scanner.dbpf.qfs import decode as qfs_decode
from plugin_scanner.dbpf.s3d import parse_s3d
from plugin_scanner.render import fit_to_view, render_to_rgba, write_png
from plugin_scanner.resource_index import ResourceIndex

PLUGINS_ROOT = Path(
    "/home/chris/.local/share/Steam/steamapps/compatdata/24780/pfx/drive_c/users/steamuser/Documents/SimCity 4/Plugins"
)
STATE_DB = Path("/home/chris/Documents/sc4-irm-cam-tool/state.sqlite")
DATA_JSON = Path(
    "/tmp/claude-1000/-home-chris--local-share-Steam-steamapps-compatdata-24780-pfx-drive-c-users-steamuser-Documents-SimCity-4"
    "/4d41079c-cc81-441b-ab1e-c9a7c74a212c/scratchpad/im_review/data.json"
)

RESOURCE_KEY_TYPE_1 = 0x27812821
RESOURCE_KEY_TYPE_0 = 0x27812820
FSH_TYPE = 0x7AB50E44

# Known, already-diagnosed exceptions (see plan background) -- accepted as
# "no preview," not treated as a script bug if they still fail here.
KNOWN_UNRESOLVABLE = {"a8fbd372:14de61ae", "a8fbd372:10f12b2b"}


def decompress_entry(data: bytes, entry) -> bytes:
    from plugin_scanner.dbpf.container import read_entry_bytes

    content = read_entry_bytes(data, entry)
    if content[:4] in (b"3DMD", b"SHPI"):
        return content
    decoded = qfs_decode(content[4:])
    if decoded is not None:
        return decoded
    decoded = qfs_decode(content)
    if decoded is not None:
        return decoded
    return content


def render_lot(index: ResourceIndex, conn: sqlite3.Connection, lot_tgi: str) -> bytes | None:
    row = conn.execute(
        "SELECT building_file, building_group, building_instance FROM lots WHERE lot_tgi=?", (lot_tgi,)
    ).fetchone()
    if not row or not row[0]:
        return None
    building_file, group, instance = row

    with open(building_file, "rb") as f:
        bdata = f.read()
    bindex = read_index(bdata)
    bmatch = next((e for e in bindex if e.group == group and e.instance == instance), None)
    if bmatch is None:
        return None
    props = read_exemplar(bdata, bmatch)
    key_prop = props.get(RESOURCE_KEY_TYPE_1) or props.get(RESOURCE_KEY_TYPE_0)
    if key_prop is None or len(key_prop.values) != 3:
        return None
    s3d_tgi = tuple(key_prop.values)
    if s3d_tgi == (0, 0, 0):
        return None

    found = index.find(*s3d_tgi)
    if found is None:
        return None
    s3d_path, s3d_entry = found
    s3d_data = s3d_path.read_bytes()
    s3d_content = decompress_entry(s3d_data, s3d_entry)
    if s3d_content[:4] != b"3DMD":
        return None
    model = parse_s3d(s3d_content)
    if not model.material_texture_ids:
        return None

    # Every one of the 143 real lots surveyed has exactly one material with
    # one texture (see plan background) -- only the first is used. A lot
    # with more than one would still render (using material 0's texture
    # across the whole mesh), just without its secondary texture's detail.
    fsh_tgi = (FSH_TYPE, s3d_tgi[1], model.material_texture_ids[0])
    fsh_found = index.find(*fsh_tgi)
    if fsh_found is None:
        return None
    fsh_path, fsh_entry = fsh_found
    fsh_data = fsh_path.read_bytes()
    fsh_content = decompress_entry(fsh_data, fsh_entry)
    if fsh_content[:4] != b"SHPI":
        return None
    fsh_entries = parse_fsh_header(fsh_content)
    if not fsh_entries:
        return None
    tex_entry = fsh_entries[0]
    if tex_entry.format_code == FORMAT_DXT1:
        texture = decode_dxt1(tex_entry.pixel_data, tex_entry.width, tex_entry.height)
    elif tex_entry.format_code == FORMAT_DXT3:
        texture = decode_dxt3(tex_entry.pixel_data, tex_entry.width, tex_entry.height)
    else:
        return None  # format outside the surveyed 143 -- not expected, treat as unresolved

    viewed_positions = fit_to_view(model.positions)
    image = render_to_rgba(viewed_positions, model.uvs, model.faces, texture, width=200, height=200)

    import base64
    import io

    buf = io.BytesIO()
    from pathlib import Path as _Path
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
        write_png(image, _Path(tmp.name))
        png_bytes = _Path(tmp.name).read_bytes()
    return base64.b64encode(png_bytes).decode("ascii")


def main() -> None:
    print("Building resource index over the full Plugins folder (one-time)...")
    index = ResourceIndex.build(PLUGINS_ROOT)

    conn = sqlite3.connect(STATE_DB)
    data = json.loads(DATA_JSON.read_text())
    no_thumb = [d for d in data if not d.get("thumb")]

    rendered = 0
    unresolved = []
    for d in no_thumb:
        png_b64 = render_lot(index, conn, d["tgi"])
        if png_b64 is not None:
            d["thumb"] = png_b64
            d["thumb_source"] = "rendered"
            rendered += 1
        else:
            unresolved.append(d["tgi"])

    print(f"Rendered {rendered} of {len(no_thumb)} lots.")
    unexpected = [tgi for tgi in unresolved if tgi not in KNOWN_UNRESOLVABLE]
    if unexpected:
        print(f"UNEXPECTED failures (not the 2 known exceptions): {unexpected}")
        sys.exit(1)
    if rendered != len(no_thumb) - len(KNOWN_UNRESOLVABLE):
        print(f"Expected {len(no_thumb) - len(KNOWN_UNRESOLVABLE)} rendered, got {rendered}")
        sys.exit(1)

    DATA_JSON.write_text(json.dumps(data))
    print("data.json updated. Regenerate im-review.html with the existing template-merge step.")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Run it against the real install**

Run: `python3 scripts/render_im_lots.py`
Expected output: `Rendered 143 of 145 lots.` followed by `data.json updated...`
and exit code 0. If any TGI *other than* the 2 known exceptions fails, the
script exits 1 and prints exactly which ones — those are real bugs to
root-cause (per the plan's error-handling policy), not lots to quietly skip.

- [ ] **Step 3: Regenerate the review tool**

Run the existing template+data.json merge step (unchanged from prior
sessions) to rebuild `im-review.html`, then copy it to
`/home/chris/Documents/sc4-irm-cam-tool/im-review.html` and reopen it to
visually confirm the newly-rendered lots show real building images instead
of "No preview."

- [ ] **Step 4: Commit**

```bash
git add scripts/render_im_lots.py
git commit -m "feat: add pipeline script rendering 143 of 145 no-thumbnail I-M lots"
```

(`data.json` and `im-review.html` live in scratch space, not this git
repo, so nothing there needs committing.)
