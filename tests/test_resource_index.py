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
