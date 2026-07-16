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


def test_index_prefers_sorted_first_path_on_tgi_collision(tmp_path: Path, monkeypatch):
    """Two different files legitimately share a TGI (e.g. a mod overriding a
    base package's shared model). Which one wins must be deterministic --
    matching scanner.py's convention of sorting the walk -- not whatever
    order the filesystem happens to hand back.
    """
    file_z = tmp_path / "z_package" / "model.dat"
    file_z.parent.mkdir()
    file_z.write_bytes(write_dbpf([(S3D_TYPE, 0x5555, 0x6666, b"z payload")]))

    file_a = tmp_path / "a_package" / "model.dat"
    file_a.parent.mkdir()
    file_a.write_bytes(write_dbpf([(S3D_TYPE, 0x5555, 0x6666, b"a payload")]))

    # Force the walk to yield paths in reverse-sorted order, so the test
    # doesn't depend on (and can't accidentally pass due to) whatever order
    # the real filesystem's directory entries happen to come back in.
    original_rglob = Path.rglob

    def reverse_rglob(self, pattern):
        return iter(sorted(original_rglob(self, pattern), reverse=True))

    monkeypatch.setattr(Path, "rglob", reverse_rglob)

    index = ResourceIndex.build(tmp_path)

    found = index.find(S3D_TYPE, 0x5555, 0x6666)
    assert found is not None
    path, _entry = found
    assert path == file_a
