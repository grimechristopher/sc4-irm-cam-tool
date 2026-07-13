from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, EXEMPLAR_TYPE
from plugin_scanner.dbpf.entry_reader import read_exemplar

FIXTURE_DESC = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_building.sc4desc"
FIXTURE_LOT = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def test_read_exemplar_uncompressed_text():
    data = FIXTURE_DESC.read_bytes()
    entry = read_index(data)[0]
    props = read_exemplar(data, entry)
    assert props[0x27812833].values == [0x08]


def test_read_exemplar_compressed_binary():
    data = FIXTURE_LOT.read_bytes()
    entry = next(e for e in read_index(data) if e.type == EXEMPLAR_TYPE)
    props = read_exemplar(data, entry)
    assert props[0x88EDC793].values == [9]


def test_read_exemplar_returns_none_for_non_exemplar():
    data = FIXTURE_LOT.read_bytes()
    entry = next(e for e in read_index(data) if e.type != EXEMPLAR_TYPE)
    assert read_exemplar(data, entry) is None
