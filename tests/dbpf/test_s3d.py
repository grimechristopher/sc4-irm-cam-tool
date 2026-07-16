import struct
from pathlib import Path

import pytest

from plugin_scanner.dbpf.s3d import S3DModel, S3DParseError, parse_s3d

FIXTURE = Path(__file__).parent.parent / "fixtures" / "s3d_lowes_dctr.bin"


def _s3d_prefix(minor_revision: int) -> bytes:
    """Minimal valid 3DMD + HEAD prefix, so malformed-chunk tests below can
    fail further down the parse (in VERT) rather than at the magic check.
    """
    magic = b"3DMD" + b"\x00" * 4  # 8 bytes, skipped via data[8:]
    head = b"HEAD" + b"\x00" * 6 + struct.pack("<H", minor_revision)  # 12 bytes
    return magic + head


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
    with pytest.raises(ValueError, match="3DMD"):
        parse_s3d(b"NOTS3DDATA")


def test_parse_s3d_truncated_head_raises_clean_error():
    # HEAD chunk magic present but the buffer runs out before the
    # minor_revision field -- would otherwise leak a raw struct.error.
    data = b"3DMD" + b"\x00" * 4 + b"HEAD" + b"\x00" * 3

    with pytest.raises(S3DParseError):
        parse_s3d(data)


def test_parse_s3d_unknown_legacy_vert_format_raises_clean_error():
    # minor_revision < 4 selects the legacy fixed-enum fmt codes; 99 isn't
    # one of them -- would otherwise leak a raw KeyError from the lookup
    # table in _read_vert.
    prefix = _s3d_prefix(minor_revision=1)
    vert_chunk_header = b"VERT" + b"\x00" * 4 + struct.pack("<I", 1)  # 1 block
    block_header = (
        struct.pack("<H", 0)  # unused
        + struct.pack("<H", 1)  # count = 1
        + struct.pack("<H", 99)  # fmt = 99, not a known legacy code
        + struct.pack("<H", 0)  # padding
    )
    data = prefix + vert_chunk_header + block_header

    with pytest.raises(S3DParseError):
        parse_s3d(data)


def test_parse_s3d_truncated_vert_block_raises_clean_error():
    # A valid legacy fmt (1 => 1 coord set, 1 color set, 0 texcoord sets,
    # vertex_size=16) that claims 2 vertices but the buffer only has 10
    # bytes left -- would otherwise leak a raw numpy reshape ValueError.
    prefix = _s3d_prefix(minor_revision=1)
    vert_chunk_header = b"VERT" + b"\x00" * 4 + struct.pack("<I", 1)  # 1 block
    block_header = (
        struct.pack("<H", 0)  # unused
        + struct.pack("<H", 2)  # count = 2
        + struct.pack("<H", 1)  # fmt = 1 (legacy, valid)
        + struct.pack("<H", 0)  # padding
    )
    data = prefix + vert_chunk_header + block_header + b"\x00" * 10

    with pytest.raises(S3DParseError):
        parse_s3d(data)
