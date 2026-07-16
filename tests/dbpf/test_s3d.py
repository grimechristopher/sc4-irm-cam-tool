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
