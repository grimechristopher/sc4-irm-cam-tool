# IRM/CAM Plugin Compatibility Tool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Python CLI that scans a SimCity 4 Plugins folder, finds growable lots violating IRM's zone-density rule or missing CAM growth-stage siblings, and writes one override `.dat` to fix them — without ever touching the original mod files.

**Architecture:** A from-scratch, independently-implemented DBPF/QFS/exemplar codec (`dbpf/`), a rules engine encoding IRM's zone convention and CAM's density/stat formulas (`rules.py`), a scanner that walks Plugins and populates a SQLite cache (`state.py`), and report/patch/CLI layers on top. Every binary-format detail here was verified against real installed lot files during design — see the design spec.

**Tech Stack:** Python 3.11+, stdlib only (`struct`, `sqlite3`, `hashlib`, `pathlib`, `argparse`, `dataclasses`, `math`, `json`) plus `pytest` for tests. No third-party runtime dependencies.

**Spec:** `docs/superpowers/specs/2026-07-13-irm-cam-compat-tool-design.md`

---

## Before you start

All commands below assume you're in `/home/chris/Documents/sc4-irm-cam-tool`. Two real fixture files are already in `tests/fixtures/`:

- `astra_zeneca_building.sc4desc` — a Building exemplar, **text format** (`EQZT`), **uncompressed**. Contains `Purpose=0x08` (I-HT), `Capacity Satisfied={0x4400, 0x124}` (292 I-HT jobs), `Occupant Size={61.2313, 18.7903, 63.129}`.
- `astra_zeneca_lot.sc4lot` — the full lot DBPF: a directory entry, a QFS/RefPack-compressed LotConfigurations exemplar (**binary format**, `EQZB`) containing `Zone Types={9}` (I-High) and `Growth Stage={3}`, a PNG thumbnail, and a compression directory entry.

Every numeric expectation in this plan's tests was hand-verified against these two files before writing the plan — they are not placeholders.

---

### Task 1: Project scaffolding

**Files:**
- Create: `pyproject.toml`
- Create: `src/plugin_scanner/__init__.py`
- Create: `src/plugin_scanner/dbpf/__init__.py`
- Create: `tests/__init__.py`

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[project]
name = "plugin-scanner"
version = "0.1.0"
description = "SC4 Plugins folder IRM/CAM compatibility scanner"
requires-python = ">=3.11"

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
```

- [ ] **Step 2: Create empty package files**

```bash
mkdir -p src/plugin_scanner/dbpf tests
touch src/plugin_scanner/__init__.py
touch src/plugin_scanner/dbpf/__init__.py
touch tests/__init__.py
```

- [ ] **Step 3: Verify pytest runs (no tests yet, should report 0 collected)**

Run: `python3 -m pytest -q`
Expected: `no tests ran` (exit code 5) — this just confirms config/pythonpath works, not a failure.

- [ ] **Step 4: Commit**

```bash
git add pyproject.toml src tests
git commit -m "chore: project scaffolding"
```

---

### Task 2: QFS/RefPack decoder

**Files:**
- Create: `src/plugin_scanner/dbpf/qfs.py`
- Test: `tests/dbpf/test_qfs.py`

- [ ] **Step 1: Write the failing tests**

```bash
mkdir -p tests/dbpf
touch tests/dbpf/__init__.py
```

```python
# tests/dbpf/test_qfs.py
import struct
from pathlib import Path

from plugin_scanner.dbpf.qfs import decode

FIXTURE = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def test_decode_rejects_bad_magic():
    assert decode(b"\x00\x00\x00\x00\x00") is None


def test_decode_real_compressed_lotconfig_exemplar():
    data = FIXTURE.read_bytes()
    # This is the LotConfigurations exemplar entry's byte range inside the
    # real fixture file: DBPF index entry (type=0x6534284a, offset=235,
    # size=2224), verified by hand during design.
    entry = data[235 : 235 + 2224]
    # First 4 bytes are a DBPF-level stored-size prefix (== entry size,
    # not the uncompressed size); the actual RefPack stream follows.
    compressed = entry[4:]
    result = decode(compressed)
    assert result is not None
    assert len(result) == 5842
    assert result[:4] == b"EQZB"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/dbpf/test_qfs.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.dbpf.qfs'`

- [ ] **Step 3: Implement the decoder**

```python
# src/plugin_scanner/dbpf/qfs.py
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
            num_literal = c0 & 0x03
            out.extend(data[pos : pos + num_literal])
            pos += num_literal
            break

        if c0 <= 0x7F:
            c1 = data[pos]
            pos += 1
            num_literal = c0 & 0x03
            copy_len = ((c0 & 0x1C) >> 2) + 3
            copy_offset = ((c0 & 0x60) << 3) + c1 + 1
        elif c0 <= 0xBF:
            c1, c2 = data[pos], data[pos + 1]
            pos += 2
            num_literal = (c1 >> 6) & 0x03
            copy_len = (c0 & 0x3F) + 4
            copy_offset = ((c1 & 0x3F) << 8) + c2 + 1
        elif c0 <= 0xDF:
            c1, c2, c3 = data[pos], data[pos + 1], data[pos + 2]
            pos += 3
            num_literal = c0 & 0x03
            copy_len = ((c0 & 0x0C) << 6) + c3 + 5
            copy_offset = ((c0 & 0x10) << 12) + (c1 << 8) + c2 + 1
        else:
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/dbpf/test_qfs.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/dbpf/qfs.py tests/dbpf/test_qfs.py tests/dbpf/__init__.py
git commit -m "feat: RefPack/QFS decoder"
```

---

### Task 3: DBPF container reader

**Files:**
- Create: `src/plugin_scanner/dbpf/container.py`
- Test: `tests/dbpf/test_container.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/dbpf/test_container.py
from pathlib import Path

from plugin_scanner.dbpf.container import read_index, EXEMPLAR_TYPE

FIXTURE_DESC = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_building.sc4desc"
FIXTURE_LOT = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def test_read_index_single_entry_desc_file():
    data = FIXTURE_DESC.read_bytes()
    entries = read_index(data)
    assert len(entries) == 1
    e = entries[0]
    assert e.type == EXEMPLAR_TYPE
    assert e.group == 0x3EC1DB6A
    assert e.instance == 0x3D5E6009
    assert e.offset == 96
    assert e.size == 1437


def test_read_index_four_entries_lot_file():
    data = FIXTURE_LOT.read_bytes()
    entries = read_index(data)
    assert len(entries) == 4
    exemplar_entries = [e for e in entries if e.type == EXEMPLAR_TYPE]
    assert len(exemplar_entries) == 1
    assert exemplar_entries[0].instance == 0x3D5E601C
    assert exemplar_entries[0].offset == 235
    assert exemplar_entries[0].size == 2224
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/dbpf/test_container.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.dbpf.container'`

- [ ] **Step 3: Implement the reader**

```python
# src/plugin_scanner/dbpf/container.py
"""DBPF container format: header + index (TGI) parsing and writing.

Header/index byte offsets verified against real installed SC4 lot files
during design (both a single-entry .SC4Desc and a four-entry .SC4Lot).
"""
from __future__ import annotations

import struct
import time
from dataclasses import dataclass

EXEMPLAR_TYPE = 0x6534284A
COHORT_TYPE = 0x05342861
DIRECTORY_TYPE = 0xE86B1EEF

HEADER_SIZE = 96
INDEX_ENTRY_SIZE = 20


@dataclass(frozen=True)
class IndexEntry:
    type: int
    group: int
    instance: int
    offset: int
    size: int


def read_index(data: bytes) -> list[IndexEntry]:
    if data[:4] != b"DBPF":
        raise ValueError("not a DBPF file")
    index_count, index_offset, _index_size = struct.unpack_from("<III", data, 36)
    entries = []
    for i in range(index_count):
        off = index_offset + i * INDEX_ENTRY_SIZE
        t, g, inst, entry_off, entry_size = struct.unpack_from("<IIIII", data, off)
        entries.append(IndexEntry(t, g, inst, entry_off, entry_size))
    return entries


def read_entry_bytes(data: bytes, entry: IndexEntry) -> bytes:
    return data[entry.offset : entry.offset + entry.size]


def write_dbpf(entries: list[tuple[int, int, int, bytes]]) -> bytes:
    """Build an uncompressed DBPF file from a list of (type, group, instance, data)."""
    header = bytearray(HEADER_SIZE)
    header[0:4] = b"DBPF"
    struct.pack_into("<II", header, 4, 1, 0)  # file major/minor version
    now = int(time.time())
    struct.pack_into("<II", header, 24, now, now)  # dateCreated, dateModified
    struct.pack_into("<I", header, 32, 7)  # indexMajorVersion
    struct.pack_into("<I", header, 36, len(entries))  # indexCount

    body = bytearray()
    offsets = []
    pos = HEADER_SIZE
    for _t, _g, _i, payload in entries:
        offsets.append(pos)
        body.extend(payload)
        pos += len(payload)

    index_offset = pos
    index = bytearray()
    for (t, g, i, payload), off in zip(entries, offsets):
        index.extend(struct.pack("<IIIII", t, g, i, off, len(payload)))

    struct.pack_into("<I", header, 40, index_offset)
    struct.pack_into("<I", header, 44, len(entries) * INDEX_ENTRY_SIZE)
    struct.pack_into("<IIII", header, 48, 0, 0, 0, 0)  # holeCount/Offset/Size, indexMinorVersion

    return bytes(header) + bytes(body) + bytes(index)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/dbpf/test_container.py -v`
Expected: 2 passed

- [ ] **Step 5: Add a round-trip test for the writer, run it, verify pass**

```python
# append to tests/dbpf/test_container.py
from plugin_scanner.dbpf.container import write_dbpf


def test_write_dbpf_round_trips_through_read_index():
    payload_a = b"EQZT1###\r\nPropCount=0x00000000\r\n"
    payload_b = b"EQZB1###" + b"\x00" * 16
    data = write_dbpf([
        (EXEMPLAR_TYPE, 0x1111, 0x2222, payload_a),
        (EXEMPLAR_TYPE, 0x3333, 0x4444, payload_b),
    ])
    entries = read_index(data)
    assert len(entries) == 2
    assert entries[0].type == EXEMPLAR_TYPE
    assert entries[0].group == 0x1111
    assert entries[0].instance == 0x2222
    assert read_entry_bytes(data, entries[0]) == payload_a
    assert read_entry_bytes(data, entries[1]) == payload_b
```

Run: `python3 -m pytest tests/dbpf/test_container.py -v`
Expected: 3 passed

- [ ] **Step 6: Commit**

```bash
git add src/plugin_scanner/dbpf/container.py tests/dbpf/test_container.py
git commit -m "feat: DBPF container read/write"
```

---

### Task 4: Exemplar property model + text-format codec

**Files:**
- Create: `src/plugin_scanner/dbpf/exemplar.py`
- Test: `tests/dbpf/test_exemplar_text.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/dbpf/test_exemplar_text.py
from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes
from plugin_scanner.dbpf.exemplar import parse_text, serialize_text, Property

FIXTURE = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_building.sc4desc"


def _load_real_props():
    data = FIXTURE.read_bytes()
    entries = read_index(data)
    buf = read_entry_bytes(data, entries[0])
    return parse_text(buf)


def test_parse_text_real_fixture_known_properties():
    props = _load_real_props()
    assert props[0x27812833].values == [0x08]  # Purpose = I-HT
    assert props[0x27812834].values == [0x4400, 0x124]  # Capacity Satisfied: I-HT, 292
    assert props[0x27812810].values == [61.2313, 18.7903, 63.129]  # Occupant Size
    assert props[0x00000020].values == ["Mattb325 Astra Zeneca"]  # Exemplar Name
    assert props[0x49BEDA31].values == [0x04]  # MaxFireStage


def test_serialize_text_round_trips():
    props = _load_real_props()
    buf = serialize_text(props)
    reparsed = parse_text(buf)
    assert reparsed[0x27812834].values == props[0x27812834].values
    assert reparsed[0x27812810].values == props[0x27812810].values
    assert reparsed[0x00000020].values == props[0x00000020].values


def test_single_property_construction_and_serialization():
    props = {
        0x27812837: Property(id=0x27812837, name="Growth Stage", type="Uint8", values=[5], is_array=False),
    }
    buf = serialize_text(props)
    reparsed = parse_text(buf)
    assert reparsed[0x27812837].values == [5]
    assert reparsed[0x27812837].is_array is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/dbpf/test_exemplar_text.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.dbpf.exemplar'`

- [ ] **Step 3: Implement the property model and text codec**

```python
# src/plugin_scanner/dbpf/exemplar.py
"""Exemplar property parsing: text (EQZT/CQZT) and binary (EQZB/CQZB) codecs.

Text format verified directly against a real installed lot's Building
exemplar during design. Binary format verified against SC4PIM-X's parser as
a read-only reference (see design spec for the licensing note on why this
module is independently written rather than derived from that source).
"""
from __future__ import annotations

from dataclasses import dataclass, field

TYPE_NAMES = {
    256: "Uint8",
    512: "Sint16",
    768: "Uint32",
    1792: "Sint32",
    2048: "Sint64",
    2304: "Float32",
    2816: "Bool",
    3072: "String",
}
NAME_TO_TYPE_CODE = {v: k for k, v in TYPE_NAMES.items()}
STRUCT_FMT = {256: "B", 512: "h", 768: "I", 1792: "i", 2048: "q", 2304: "f", 2816: "b"}


@dataclass
class Property:
    id: int
    name: str | None
    type: str  # one of TYPE_NAMES.values()
    values: list
    is_array: bool = True  # False = encoded with count field 0 (a "single" value)


def _format_int(v: int, type_name: str) -> str:
    width = {"Uint8": 2, "Uint32": 8, "Sint32": 8, "Sint64": 16}.get(type_name, 8)
    if v < 0:
        v &= (1 << (width * 4)) - 1
    return f"0x{v:0{width}x}"


def _format_value(v, type_name: str) -> str:
    if type_name == "Float32":
        return f"{v:.8f}"
    if type_name == "Bool":
        return "True" if v else "False"
    return _format_int(v, type_name)


def serialize_text(props: dict[int, Property]) -> bytes:
    lines = ["EQZT1###", "ParentCohort=Key:{0x00000000,0x00000000,0x00000000}",
             f"PropCount=0x{len(props):08x}"]
    for pid, prop in props.items():
        count = 0 if not prop.is_array else len(prop.values)
        if prop.type == "String":
            value_str = '"%s"' % prop.values[0]
        else:
            value_str = ",".join(_format_value(v, prop.type) for v in prop.values)
        lines.append(f'0x{pid:08x}:{{"{prop.name}"}}={prop.type}:{count}:{{{value_str}}}')
    return ("\r\n".join(lines) + "\r\n").encode("latin-1")


def _parse_value(raw: str, type_name: str):
    raw = raw.strip()
    if type_name == "Float32":
        return float(raw)
    if type_name == "Bool":
        return raw == "True"
    return int(raw, 16) if raw.lower().startswith("0x") else int(raw)


def parse_text(buf: bytes) -> dict[int, Property]:
    text = buf.decode("latin-1")
    lines = text.splitlines()
    if not lines or not lines[0].startswith(("EQZT", "CQZT")):
        raise ValueError("not a text exemplar")

    props: dict[int, Property] = {}
    for line in lines[1:]:
        line = line.strip()
        if not line or line.startswith("ParentCohort") or line.startswith("PropCount"):
            continue
        head, rest = line.split("=", 1)
        prop_id_str, name_part = head.split(":", 1)
        prop_id = int(prop_id_str, 16)
        name = name_part.strip().strip("{}\"")
        type_name, count_str, raw_values = rest.split(":", 2)
        count = int(count_str)
        raw_values = raw_values.strip()
        if raw_values.startswith("{") and raw_values.endswith("}"):
            raw_values = raw_values[1:-1]
        if type_name == "String":
            values = [raw_values[1:-1]] if raw_values.startswith('"') else [raw_values]
        else:
            values = [_parse_value(v, type_name) for v in raw_values.split(",")] if raw_values else []
        props[prop_id] = Property(id=prop_id, name=name, type=type_name, values=values, is_array=(count != 0))
    return props
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/dbpf/test_exemplar_text.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/dbpf/exemplar.py tests/dbpf/test_exemplar_text.py
git commit -m "feat: exemplar property model and text-format codec"
```

---

### Task 5: Exemplar binary-format parser

**Files:**
- Modify: `src/plugin_scanner/dbpf/exemplar.py`
- Test: `tests/dbpf/test_exemplar_binary.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/dbpf/test_exemplar_binary.py
from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, EXEMPLAR_TYPE
from plugin_scanner.dbpf.qfs import decode
from plugin_scanner.dbpf.exemplar import parse_binary

FIXTURE = Path(__file__).parent.parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def _load_real_lotconfig_props():
    data = FIXTURE.read_bytes()
    entries = read_index(data)
    entry = next(e for e in entries if e.type == EXEMPLAR_TYPE)
    raw = read_entry_bytes(data, entry)
    decompressed = decode(raw[4:])  # skip the 4-byte stored-size prefix
    return parse_binary(decompressed)


def test_parse_binary_real_lotconfig_zone_types_and_stage():
    props = _load_real_lotconfig_props()
    assert props[0x88EDC793].values == [9]  # LotConfigPropertyZoneTypes: I-High
    assert props[0x27812837].values == [3]  # Growth Stage


def test_parse_binary_rejects_bad_magic():
    from plugin_scanner.dbpf.exemplar import parse_binary
    import pytest
    with pytest.raises(ValueError):
        parse_binary(b"NOPE0000")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/dbpf/test_exemplar_binary.py -v`
Expected: `ImportError: cannot import name 'parse_binary'`

- [ ] **Step 3: Add the binary parser to `exemplar.py`**

```python
# append to src/plugin_scanner/dbpf/exemplar.py
import struct as _struct


def parse_binary(buf: bytes) -> dict[int, Property]:
    if buf[:4] not in (b"EQZB", b"CQZB"):
        raise ValueError("not a binary exemplar")

    pos = 8
    pos += 12  # ParentCohort: 3x Uint32 TGI, unused by this tool
    (prop_count,) = _struct.unpack_from("<I", buf, pos)
    pos += 4

    props: dict[int, Property] = {}
    for _ in range(prop_count):
        prop_id, type_value, size_of_counter = _struct.unpack_from("<IHH", buf, pos)
        pos += 8
        type_name = TYPE_NAMES[type_value]

        if type_value == 3072:  # String
            pos += 1  # count byte, always 1 for strings
            (strlen,) = _struct.unpack_from("<I", buf, pos)
            pos += 4
            raw = buf[pos : pos + strlen]
            pos += strlen
            props[prop_id] = Property(id=prop_id, name=None, type=type_name,
                                       values=[raw.decode("latin-1", errors="replace")],
                                       is_array=False)
            continue

        if size_of_counter:
            pos += 1  # reserved/key-type byte
            (count,) = _struct.unpack_from("<H", buf, pos)
            pos += 2
            pos += 2  # padding
            is_array = True
        else:
            count = buf[pos]
            pos += 1
            is_array = False

        nbr = count if count else 1
        fmt = STRUCT_FMT[type_value]
        size = _struct.calcsize("<" + fmt * nbr)
        values = list(_struct.unpack_from("<" + fmt * nbr, buf, pos))
        pos += size
        props[prop_id] = Property(id=prop_id, name=None, type=type_name, values=values, is_array=is_array)

    return props
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/dbpf/test_exemplar_binary.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/dbpf/exemplar.py tests/dbpf/test_exemplar_binary.py
git commit -m "feat: exemplar binary-format parser"
```

---

### Task 6: Unified exemplar entry reader (compression + format dispatch)

**Files:**
- Create: `src/plugin_scanner/dbpf/entry_reader.py`
- Test: `tests/dbpf/test_entry_reader.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/dbpf/test_entry_reader.py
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/dbpf/test_entry_reader.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.dbpf.entry_reader'`

- [ ] **Step 3: Implement the dispatcher**

```python
# src/plugin_scanner/dbpf/entry_reader.py
"""Read one DBPF index entry as a parsed exemplar, handling compression and
text/binary format detection transparently.

Compression is detected pragmatically: if the entry's raw bytes don't start
with a recognized exemplar magic, we assume a 4-byte DBPF stored-size prefix
followed by a RefPack stream (this matched every compressed entry
encountered during design; it does not parse the formal DBPF compression
directory, which is a known simplification).
"""
from __future__ import annotations

from .container import IndexEntry, read_entry_bytes, EXEMPLAR_TYPE, COHORT_TYPE
from .exemplar import Property, parse_text, parse_binary
from .qfs import decode

_MAGICS = (b"EQZT", b"CQZT", b"EQZB", b"CQZB")


def read_exemplar(data: bytes, entry: IndexEntry) -> dict[int, Property] | None:
    if entry.type not in (EXEMPLAR_TYPE, COHORT_TYPE):
        return None

    raw = read_entry_bytes(data, entry)
    buf = raw
    if raw[:4] not in _MAGICS:
        if len(raw) > 8 and raw[4] == 0x10 and raw[5] == 0xFB:
            decoded = decode(raw[4:])
            if decoded is None or decoded[:4] not in _MAGICS:
                return None
            buf = decoded
        else:
            return None

    if buf[:4] in (b"EQZT", b"CQZT"):
        return parse_text(buf)
    return parse_binary(buf)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/dbpf/test_entry_reader.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/dbpf/entry_reader.py tests/dbpf/test_entry_reader.py
git commit -m "feat: unified compressed/text/binary exemplar entry reader"
```

---

### Task 7: Exemplar property constants

**Files:**
- Create: `src/plugin_scanner/constants.py`
- Test: `tests/test_constants.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_constants.py
from plugin_scanner import constants as C


def test_property_ids_and_lookups():
    assert C.PROP_PURPOSE == 0x27812833
    assert C.PROP_CAPACITY_SATISFIED == 0x27812834
    assert C.PROP_GROWTH_STAGE == 0x27812837
    assert C.PROP_ZONE_TYPES == 0x88EDC793
    assert C.PURPOSE_VALUE_TO_NAME[8] == "I-HT"
    assert C.DEMAND_ID["I-HT"] == 0x00004400
    assert C.ZONE_HIGH == 9 and C.ZONE_MEDIUM == 8 and C.ZONE_LOW == 7
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_constants.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.constants'`

- [ ] **Step 3: Implement**

```python
# src/plugin_scanner/constants.py
"""Exemplar property IDs and lookup tables, verified against real installed
lot files and PIM-X's property template data during design.
"""

# Building-exemplar properties
PROP_EXEMPLAR_TYPE = 0x00000010
PROP_EXEMPLAR_NAME = 0x00000020
PROP_OCCUPANT_SIZE = 0x27812810
PROP_WEALTH = 0x27812832
PROP_PURPOSE = 0x27812833
PROP_CAPACITY_SATISFIED = 0x27812834
PROP_GROWTH_STAGE = 0x27812837
PROP_POLLUTION_AT_CENTER = 0x27812851
PROP_POWER_CONSUMED = 0x27812854
PROP_WATER_CONSUMED = 0xC8ED2D84
PROP_BUILDING_VALUE = 0xE91A0B5F
PROP_BULLDOZE_COST = 0x099AFACD
PROP_CONSTRUCTION_TIME = 0x499AFA38
PROP_MAX_FIRE_STAGE = 0x49BEDA31
PROP_FLAMMABILITY = 0x29244DB5
PROP_POLLUTION_RADII = 0x68EE9764
PROP_OCCUPANT_GROUPS = 0xAA1DD396
PROP_WORTH = 0x8A1C3E72

# LotConfigurations-exemplar properties
PROP_ZONE_TYPES = 0x88EDC793
PROP_WEALTH_TYPES = 0x88EDC795
PROP_PURPOSE_TYPES = 0x88EDC796

PURPOSE_NAME_TO_VALUE = {"I-R": 5, "I-D": 6, "I-M": 7, "I-HT": 8}
PURPOSE_VALUE_TO_NAME = {v: k for k, v in PURPOSE_NAME_TO_VALUE.items()}

DEMAND_ID = {
    "R$": 0x00001010, "R$$": 0x00001020, "R$$$": 0x00001030,
    "CS$": 0x00003110, "CS$$": 0x00003120, "CS$$$": 0x00003130,
    "CO$$": 0x00003320, "CO$$$": 0x00003330,
    "I-R": 0x00004100, "I-D": 0x00004200, "I-M": 0x00004300, "I-HT": 0x00004400,
}
DEMAND_ID_TO_NAME = {v: k for k, v in DEMAND_ID.items()}

ZONE_LOW, ZONE_MEDIUM, ZONE_HIGH = 7, 8, 9
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_constants.py -v`
Expected: 1 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/constants.py tests/test_constants.py
git commit -m "feat: exemplar property constants"
```

---

### Task 8: Rules engine — IRM zone check and CAM stat-block formulas

**Files:**
- Create: `src/plugin_scanner/rules.py`
- Test: `tests/test_rules.py`

- [ ] **Step 1: Write the failing tests**

These assertions reproduce Astra Zeneca Laboratory's *real* stat block
exactly (capacity 292, all derived stats), hand-verified against the fixture
during design — not approximations.

```python
# tests/test_rules.py
import pytest

from plugin_scanner.rules import (
    irm_violation,
    biased_bc,
    compute_derived_stats,
    STAGE_VS_DENSITY,
)


def test_irm_violation_i_d_must_be_medium_only():
    assert irm_violation("I-D", {8}) is False
    assert irm_violation("I-D", {9}) is True
    assert irm_violation("I-D", {7}) is True
    assert irm_violation("I-D", {7, 8}) is True


def test_irm_violation_i_ht_must_be_high_only():
    assert irm_violation("I-HT", {9}) is False
    assert irm_violation("I-HT", {8}) is True


def test_irm_violation_i_m_is_never_flagged():
    assert irm_violation("I-M", {8}) is False
    assert irm_violation("I-M", {9}) is False
    assert irm_violation("I-M", {7}) is False


def test_stage_vs_density_i_ht_stage3_matches_astra_zeneca():
    # 4x4 lot = 16 tiles, I-HT stage 3 -> ratio 19.1 -> ~305.6, real building
    # is 292 (author's own number, close but not required to be identical).
    ratio = STAGE_VS_DENSITY["I-HT"][3 - 1]
    assert ratio == pytest.approx(19.1)
    assert round(16 * ratio) == 306


def test_biased_bc_matches_astra_zeneca():
    assert biased_bc(292) == 292  # sqrt(292/500) < 1, so min(500,292)*1


def test_compute_derived_stats_matches_astra_zeneca_exactly():
    stats = compute_derived_stats(
        purpose="I-HT",
        capacity=292,
        width=61.2313,
        height=18.7903,
        depth=63.129,
    )
    assert stats["pollution_air"] == 7
    assert stats["pollution_water"] == 2
    assert stats["pollution_garbage"] == 4
    assert stats["power_consumed"] == 53
    assert stats["water_consumed"] == 49
    assert stats["building_value"] == 2295
    assert stats["worth"] == 274
    assert stats["bulldoze_cost"] == 274
    assert stats["construction_time"] == 27
    assert stats["max_fire_stage"] == 4
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_rules.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.rules'`

- [ ] **Step 3: Implement**

```python
# src/plugin_scanner/rules.py
"""IRM zone-density rule and CAM stage/stat-block formulas.

STAGE_VS_DENSITY ratios and the pollution/power/water/value/bulldoze/
construction-time/fire-stage formulas are sourced from SC4PIM-X's lot
generation ruleset (a reference the user provided), independently
re-implemented here (see design spec for the licensing rationale). Every
number below was cross-checked against Astra Zeneca Laboratory's real,
installed stat block and matched exactly.
"""
from __future__ import annotations

import math

from .constants import ZONE_HIGH, ZONE_LOW, ZONE_MEDIUM

# Jobs-per-tile ratio for growth stages 1-9, indexed [stage - 1].
STAGE_VS_DENSITY = {
    "I-D": [5, 8.1, 12.7, 19.2, 28.1, 39.6, 53.9, 70.9, 90],
    "I-M": [6.3, 10.2, 15.9, 24, 35.1, 49.5, 67.4, 88.6, 112.5],
    "I-HT": [7.5, 12.2, 19.1, 28.9, 42.1, 59.4, 80.9, 106, 135],
}

# Per-purpose constants for the derived stat-block formulas.
_PURPOSE_FACTORS = {
    "I-D": dict(worth_k=3.299998, building_value_factor=7.4, air=0.1, water=0.06,
                garbage=0.012, power=0.3, water_consumed=0.85),
    "I-M": dict(worth_k=3.599997, building_value_factor=7.63, air=0.06, water=0.04,
                garbage=0.01, power=0.06, water_consumed=0.9),
    "I-HT": dict(worth_k=3.900000, building_value_factor=7.86, air=0.025, water=0.01,
                 garbage=0.008, power=0.18, water_consumed=0.17),
}

_IRM_REQUIRED_ZONE = {"I-D": {ZONE_MEDIUM}, "I-HT": {ZONE_HIGH}}


def irm_violation(purpose: str, zone_types: set[int]) -> bool:
    """True if `zone_types` doesn't match IRM's required bucket for `purpose`.

    I-M is never flagged: IRM permits it at either Medium or High density,
    a stylistic choice made by the lot's original author that can't be
    verified mechanically (see design spec's "Known limitation").
    """
    required = _IRM_REQUIRED_ZONE.get(purpose)
    if required is None:
        return False
    return zone_types != required


def biased_bc(capacity: int) -> int:
    return round(min(500, capacity) * max(1, math.sqrt(capacity / 500)))


def compute_derived_stats(purpose: str, capacity: int, width: float, height: float, depth: float) -> dict:
    """Recompute the capacity-dependent and geometry-dependent stat block.

    Capacity-dependent (via BiasedBC): pollution_air/water/garbage,
    power_consumed, water_consumed, building_value.
    Geometry-dependent only (unchanged if the model/Occupant Size is
    unchanged, e.g. when adding a CAM stage sibling of an existing lot):
    worth, bulldoze_cost, construction_time, max_fire_stage.
    """
    f = _PURPOSE_FACTORS[purpose]
    bbc = biased_bc(capacity)

    volume = width * height * depth
    calculated_elevation = max(height, volume / (width * depth))
    worth = int(30.0 + 10.0 / 3.0 * calculated_elevation * f["worth_k"])

    if volume < 619:
        max_fire_stage = 1
    elif volume < 3068:
        max_fire_stage = 2
    elif volume < 18869:
        max_fire_stage = 3
    elif volume < 326987:
        max_fire_stage = 4
    else:
        max_fire_stage = 5

    return {
        "pollution_air": max(1, int(bbc * f["air"])),
        "pollution_water": max(1, int(bbc * f["water"])),
        "pollution_garbage": max(4, int(bbc * f["garbage"])),
        "power_consumed": int(1 + bbc * f["power"]),
        "water_consumed": int(0 + bbc * f["water_consumed"]),
        "building_value": int(bbc * f["building_value_factor"]),
        "worth": worth,
        "bulldoze_cost": worth,
        "construction_time": int(worth / 10),
        "max_fire_stage": max_fire_stage,
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_rules.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/rules.py tests/test_rules.py
git commit -m "feat: IRM zone rule and CAM stat-block formulas"
```

---

### Task 9: sc4pac metadata lookup

**Files:**
- Create: `src/plugin_scanner/sc4pac_meta.py`
- Test: `tests/test_sc4pac_meta.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_sc4pac_meta.py
import json
from pathlib import Path

from plugin_scanner.sc4pac_meta import PackageIndex


def test_package_index_maps_file_path_to_package_name(tmp_path):
    lock = {
        "installed": [
            {
                "group": "mattb325",
                "name": "astra-zeneca-laboratory",
                "files": ["400-industrial/mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"],
            }
        ]
    }
    lock_path = tmp_path / "sc4pac-plugins-lock.json"
    lock_path.write_text(json.dumps(lock))

    index = PackageIndex.load(lock_path)
    result = index.package_for_path(
        "/some/Plugins/400-industrial/mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac/Foo.SC4Desc"
    )
    assert result == "mattb325:astra-zeneca-laboratory"


def test_package_index_returns_none_for_unknown_path(tmp_path):
    lock_path = tmp_path / "sc4pac-plugins-lock.json"
    lock_path.write_text(json.dumps({"installed": []}))
    index = PackageIndex.load(lock_path)
    assert index.package_for_path("/some/random/file.dat") is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_sc4pac_meta.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.sc4pac_meta'`

- [ ] **Step 3: Implement**

```python
# src/plugin_scanner/sc4pac_meta.py
"""Cross-reference a file path against sc4pac's plugins lock file to find
the owning package's human-readable name."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class PackageIndex:
    # maps a folder-name fragment (e.g. "400-industrial/mattb325.astra-...")
    # to "group:name"
    _fragment_to_name: dict[str, str]

    @classmethod
    def load(cls, lock_path: Path) -> "PackageIndex":
        data = json.loads(Path(lock_path).read_text())
        fragment_to_name = {}
        for entry in data.get("installed", []):
            full_name = f"{entry['group']}:{entry['name']}"
            for file_fragment in entry.get("files", []):
                fragment_to_name[file_fragment] = full_name
        return cls(fragment_to_name)

    def package_for_path(self, path: str) -> str | None:
        normalized = path.replace("\\", "/")
        for fragment, name in self._fragment_to_name.items():
            if fragment in normalized:
                return name
        return None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_sc4pac_meta.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/sc4pac_meta.py tests/test_sc4pac_meta.py
git commit -m "feat: sc4pac lock-file package name lookup"
```

---

### Task 10: Scanner — extract lot records from Plugins

**Files:**
- Create: `src/plugin_scanner/scanner.py`
- Test: `tests/test_scanner.py`

**Known, documented simplification:** the scanner groups exemplars by
*package folder*, not by resolving each LotConfigurations exemplar's actual
`LotConfigPropertyLotObject` link to its Building exemplar. This is correct
for the overwhelming majority case (one lot per package folder, which is
true of every mattb325/marcszar/zero7 lot inspected during design) but can
merge properties incorrectly for a folder bundling multiple distinct lots.
`LotRecord.multi_lot_bundle` is set to flag this so the report can warn
instead of silently guessing.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_scanner.py
from pathlib import Path

from plugin_scanner.scanner import scan_folder

FIXTURES = Path(__file__).parent / "fixtures"


def test_scan_folder_finds_astra_zeneca_lot(tmp_path):
    # Lay out fixtures like a real sc4pac package folder.
    folder = tmp_path / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir()
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 1
    r = records[0]
    assert r.purpose == "I-HT"
    assert r.capacity == 292
    assert r.growth_stage == 3
    assert r.zone_types == {9}
    assert r.tiles == 16  # 4x4 lot — see Task 11 for where tiles comes from
    assert r.occupant_size == (61.2313, 18.7903, 63.129)
    assert r.multi_lot_bundle is False


def test_scan_folder_skips_non_dbpf_files(tmp_path):
    folder = tmp_path / "some.sc4pac"
    folder.mkdir()
    (folder / "readme.txt").write_text("not a dbpf file")
    assert scan_folder(folder) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_scanner.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.scanner'`

- [ ] **Step 3: Implement**

Lot tile count isn't a standalone exemplar property in our fixture — it has
to come from the LotConfigurations exemplar's shape data, which this tool
doesn't parse in full. For this iteration, derive tiles from `Occupant
Size` instead (each SC4 tile is 16m square, so `tiles = round(width/16) *
round(depth/16)`), which matches the 4x4 lot in the fixture
(`round(61.2313/16) * round(63.129/16) = 4 * 4 = 16`).

```python
# src/plugin_scanner/scanner.py
"""Walk a Plugins folder (or one package sub-folder) and extract lot
records combining Building-exemplar and LotConfigurations-exemplar
properties found within it.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .constants import (
    PROP_CAPACITY_SATISFIED,
    PROP_GROWTH_STAGE,
    PROP_OCCUPANT_SIZE,
    PROP_PURPOSE,
    PROP_ZONE_TYPES,
    PURPOSE_VALUE_TO_NAME,
)
from .dbpf.container import read_index
from .dbpf.entry_reader import read_exemplar

_DBPF_EXTENSIONS = {".sc4desc", ".sc4lot", ".sc4model"}


@dataclass
class LotRecord:
    folder: Path
    purpose: str | None
    capacity: int | None
    growth_stage: int | None
    zone_types: set[int] | None
    occupant_size: tuple[float, float, float] | None
    tiles: int | None
    multi_lot_bundle: bool


def _tiles_from_occupant_size(width: float, depth: float) -> int:
    return round(width / 16) * round(depth / 16)


def scan_folder(folder: Path) -> list[LotRecord]:
    purpose_value = None
    capacity = None
    growth_stage = None
    zone_types = None
    occupant_size = None
    lot_config_seen = 0
    building_seen = 0

    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in _DBPF_EXTENSIONS:
            continue
        try:
            data = path.read_bytes()
            entries = read_index(data)
        except (ValueError, IndexError):
            continue
        for entry in entries:
            props = read_exemplar(data, entry)
            if not props:
                continue
            if PROP_PURPOSE in props:
                building_seen += 1
                purpose_value = props[PROP_PURPOSE].values[0]
                capacity = props[PROP_CAPACITY_SATISFIED].values[-1]
                w, h, d = props[PROP_OCCUPANT_SIZE].values
                occupant_size = (w, h, d)
            if PROP_ZONE_TYPES in props:
                lot_config_seen += 1
                zone_types = set(props[PROP_ZONE_TYPES].values)
                if PROP_GROWTH_STAGE in props:
                    growth_stage = props[PROP_GROWTH_STAGE].values[0]

    if purpose_value is None and zone_types is None:
        return []

    tiles = _tiles_from_occupant_size(occupant_size[0], occupant_size[2]) if occupant_size else None

    return [
        LotRecord(
            folder=folder,
            purpose=PURPOSE_VALUE_TO_NAME.get(purpose_value),
            capacity=capacity,
            growth_stage=growth_stage,
            zone_types=zone_types,
            occupant_size=occupant_size,
            tiles=tiles,
            multi_lot_bundle=(building_seen > 1 or lot_config_seen > 1),
        )
    ]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_scanner.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/scanner.py tests/test_scanner.py
git commit -m "feat: scanner extracting lot records from package folders"
```

---

### Task 11: SQLite state store

**Files:**
- Create: `src/plugin_scanner/state.py`
- Test: `tests/test_state.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_state.py
from plugin_scanner.state import StateStore, LotFinding


def test_upsert_and_query_pending(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="abc123",
        file_path="/plugins/foo.sc4pac",
        package_name="mattb325:foo",
        lot_name="Foo",
        purpose_type="I-HT",
        tiles=16,
        current_stage=3,
        current_capacity=292,
        current_zone_types="9",
        irm_status="ok",
        cam_status="candidate",
        proposed_fix='{"target_stage": 5}',
    )
    store.upsert(finding)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].content_hash == "abc123"
    assert pending[0].decision == "pending"


def test_upsert_same_hash_is_idempotent_and_skips_reasoning(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="abc123", file_path="/x", package_name=None, lot_name=None,
        purpose_type="I-D", tiles=1, current_stage=1, current_capacity=5,
        current_zone_types="8", irm_status="ok", cam_status="not_applicable",
        proposed_fix=None,
    )
    store.upsert(finding)
    assert store.has_seen("abc123") is True
    assert store.has_seen("unknown") is False


def test_decide_updates_decision(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    finding = LotFinding(
        content_hash="abc123", file_path="/x", package_name=None, lot_name=None,
        purpose_type="I-D", tiles=1, current_stage=1, current_capacity=5,
        current_zone_types="7", irm_status="violation", cam_status="not_applicable",
        proposed_fix='{"zone_types": [8]}',
    )
    store.upsert(finding)
    store.decide("abc123", "approved")
    approved = store.approved()
    assert len(approved) == 1
    assert approved[0].decision == "approved"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_state.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.state'`

- [ ] **Step 3: Implement**

```python
# src/plugin_scanner/state.py
"""SQLite-backed persistence for scan findings, keyed by content hash so
re-scans only reason about new/changed lots."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, fields
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS lots (
    content_hash TEXT PRIMARY KEY,
    file_path TEXT NOT NULL,
    package_name TEXT,
    lot_name TEXT,
    purpose_type TEXT,
    tiles INTEGER,
    current_stage INTEGER,
    current_capacity INTEGER,
    current_zone_types TEXT,
    irm_status TEXT,
    cam_status TEXT,
    proposed_fix TEXT,
    decision TEXT NOT NULL DEFAULT 'pending',
    first_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_scanned_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


@dataclass
class LotFinding:
    content_hash: str
    file_path: str
    package_name: str | None
    lot_name: str | None
    purpose_type: str | None
    tiles: int | None
    current_stage: int | None
    current_capacity: int | None
    current_zone_types: str | None
    irm_status: str | None
    cam_status: str | None
    proposed_fix: str | None
    decision: str = "pending"


_COLUMNS = [f.name for f in fields(LotFinding)]


class StateStore:
    def __init__(self, db_path: Path):
        self._conn = sqlite3.connect(db_path)
        self._conn.execute(_SCHEMA)
        self._conn.commit()

    def upsert(self, finding: LotFinding) -> None:
        placeholders = ", ".join(f":{c}" for c in _COLUMNS)
        columns = ", ".join(_COLUMNS)
        self._conn.execute(
            f"""
            INSERT INTO lots ({columns}) VALUES ({placeholders})
            ON CONFLICT(content_hash) DO UPDATE SET last_scanned_at = datetime('now')
            """,
            {c: getattr(finding, c) for c in _COLUMNS},
        )
        self._conn.commit()

    def has_seen(self, content_hash: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM lots WHERE content_hash = ?", (content_hash,)
        ).fetchone()
        return row is not None

    def _query(self, where: str) -> list[LotFinding]:
        cursor = self._conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM lots WHERE {where}")
        return [LotFinding(**dict(zip(_COLUMNS, row))) for row in cursor.fetchall()]

    def pending(self) -> list[LotFinding]:
        return self._query("decision = 'pending'")

    def approved(self) -> list[LotFinding]:
        return self._query("decision = 'approved'")

    def decide(self, content_hash: str, decision: str) -> None:
        self._conn.execute(
            "UPDATE lots SET decision = ? WHERE content_hash = ?", (decision, content_hash)
        )
        self._conn.commit()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_state.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/state.py tests/test_state.py
git commit -m "feat: SQLite state store for scan findings"
```

---

### Task 12: Content hashing + scan orchestration

**Files:**
- Create: `src/plugin_scanner/scan_run.py`
- Test: `tests/test_scan_run.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_scan_run.py
from pathlib import Path

from plugin_scanner.scan_run import run_scan
from plugin_scanner.state import StateStore

FIXTURES = Path(__file__).parent / "fixtures"


def _make_plugins_folder(tmp_path):
    plugins = tmp_path / "Plugins" / "400-industrial"
    folder = plugins / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir(parents=True)
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    return plugins.parent


def test_run_scan_populates_pending_findings(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"
    store = StateStore(db_path)

    run_scan(plugins_root, store, package_index=None)

    pending = store.pending()
    assert len(pending) == 1
    finding = pending[0]
    assert finding.purpose_type == "I-HT"
    assert finding.irm_status == "ok"  # zone 9 is correct for I-HT
    assert finding.cam_status == "candidate"  # only stage 3 available so far


def test_run_scan_is_idempotent_on_unchanged_files(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)
    first_pending = store.pending()

    run_scan(plugins_root, store, package_index=None)
    second_pending = store.pending()

    assert len(first_pending) == len(second_pending) == 1
    assert first_pending[0].content_hash == second_pending[0].content_hash
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_scan_run.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.scan_run'`

- [ ] **Step 3: Implement**

CAM candidacy for this iteration: a lot is a `cam_status="candidate"` if its
current growth stage is at or below 3 (vanilla's max), since that means no
higher-stage sibling exists yet. Anything already at stage 4+ is `"ok"`.

```python
# src/plugin_scanner/scan_run.py
"""Orchestrates one scan pass: walk Plugins, hash each found lot, and upsert
new/changed findings into the state store (unchanged hashes are skipped)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .rules import irm_violation
from .scanner import LotRecord, scan_folder
from .sc4pac_meta import PackageIndex
from .state import LotFinding, StateStore

_VANILLA_MAX_INDUSTRIAL_STAGE = 3


def _content_hash(record: LotRecord) -> str:
    payload = json.dumps(
        {
            "purpose": record.purpose,
            "capacity": record.capacity,
            "growth_stage": record.growth_stage,
            "zone_types": sorted(record.zone_types) if record.zone_types else None,
            "occupant_size": record.occupant_size,
        },
        sort_keys=True,
    ).encode()
    return hashlib.sha256(str(record.folder).encode() + payload).hexdigest()


def _evaluate(record: LotRecord) -> tuple[str, str, dict | None]:
    irm_status = "not_applicable"
    cam_status = "not_applicable"
    proposed_fix: dict = {}

    if record.purpose in ("I-D", "I-HT") and record.zone_types is not None:
        if irm_violation(record.purpose, record.zone_types):
            irm_status = "violation"
            required = {"I-D": 8, "I-HT": 9}[record.purpose]
            proposed_fix["zone_types"] = [required]
        else:
            irm_status = "ok"

    if record.purpose in ("I-D", "I-M", "I-HT") and record.growth_stage is not None:
        if record.growth_stage <= _VANILLA_MAX_INDUSTRIAL_STAGE:
            cam_status = "candidate"
        else:
            cam_status = "ok"

    return irm_status, cam_status, (proposed_fix or None)


def run_scan(plugins_root: Path, store: StateStore, package_index: PackageIndex | None) -> None:
    for folder in sorted(plugins_root.rglob("*.sc4pac")):
        if not folder.is_dir():
            continue
        for record in scan_folder(folder):
            content_hash = _content_hash(record)
            if store.has_seen(content_hash):
                store.upsert(  # touches last_scanned_at only, per StateStore.upsert's ON CONFLICT
                    LotFinding(
                        content_hash=content_hash, file_path=str(record.folder),
                        package_name=None, lot_name=None, purpose_type=record.purpose,
                        tiles=record.tiles, current_stage=record.growth_stage,
                        current_capacity=record.capacity,
                        current_zone_types=",".join(map(str, sorted(record.zone_types))) if record.zone_types else None,
                        irm_status=None, cam_status=None, proposed_fix=None,
                    )
                )
                continue

            irm_status, cam_status, proposed_fix = _evaluate(record)
            package_name = package_index.package_for_path(str(record.folder)) if package_index else None

            store.upsert(
                LotFinding(
                    content_hash=content_hash,
                    file_path=str(record.folder),
                    package_name=package_name,
                    lot_name=None,
                    purpose_type=record.purpose,
                    tiles=record.tiles,
                    current_stage=record.growth_stage,
                    current_capacity=record.capacity,
                    current_zone_types=",".join(map(str, sorted(record.zone_types))) if record.zone_types else None,
                    irm_status=irm_status,
                    cam_status=cam_status,
                    proposed_fix=json.dumps(proposed_fix) if proposed_fix else None,
                )
            )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_scan_run.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/scan_run.py tests/test_scan_run.py
git commit -m "feat: scan orchestration with idempotent content-hash tracking"
```

---

### Task 13: Report rendering

**Files:**
- Create: `src/plugin_scanner/report.py`
- Test: `tests/test_report.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_report.py
from plugin_scanner.report import render_report
from plugin_scanner.state import LotFinding


def test_render_report_groups_by_package_and_shows_status():
    findings = [
        LotFinding(
            content_hash="abc123", file_path="/x", package_name="mattb325:foo",
            lot_name="Foo", purpose_type="I-D", tiles=4, current_stage=1,
            current_capacity=20, current_zone_types="9", irm_status="violation",
            cam_status="not_applicable", proposed_fix='{"zone_types": [8]}',
            decision="pending",
        ),
    ]
    text = render_report(findings)
    assert "mattb325:foo" in text
    assert "abc123" in text
    assert "IRM: violation" in text
    assert "zone_types" in text


def test_render_report_empty_findings():
    assert "No pending findings" in render_report([])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_report.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.report'`

- [ ] **Step 3: Implement**

```python
# src/plugin_scanner/report.py
"""Render LotFinding rows as a human-readable report."""
from __future__ import annotations

from .state import LotFinding


def render_report(findings: list[LotFinding]) -> str:
    if not findings:
        return "No pending findings.\n"

    by_package: dict[str, list[LotFinding]] = {}
    for f in findings:
        by_package.setdefault(f.package_name or f.file_path, []).append(f)

    lines = []
    for package_name, rows in sorted(by_package.items()):
        lines.append(f"# {package_name}")
        for f in rows:
            lines.append(f"  hash: {f.content_hash}")
            lines.append(f"  purpose: {f.purpose_type}  stage: {f.current_stage}  "
                         f"capacity: {f.current_capacity}  zone_types: {f.current_zone_types}")
            lines.append(f"  IRM: {f.irm_status}   CAM: {f.cam_status}")
            if f.proposed_fix:
                lines.append(f"  proposed fix: {f.proposed_fix}")
            lines.append("")
    return "\n".join(lines)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_report.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/report.py tests/test_report.py
git commit -m "feat: report rendering"
```

---

### Task 14: Patch generation

**Files:**
- Create: `src/plugin_scanner/patch.py`
- Test: `tests/test_patch.py`

For this iteration, `build_patch` handles the IRM-violation case (writing a
same-instance override with corrected Zone Types, all other properties
copied unchanged). CAM sibling-lot generation (new instance IDs, full model
reuse) is a larger follow-up — `proposed_fix` entries with a `"zone_types"`
key are applied; entries without one are skipped and reported as
not-yet-automated, never silently dropped.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_patch.py
from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, EXEMPLAR_TYPE
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.patch import build_patch
from plugin_scanner.state import LotFinding

FIXTURE_LOT = Path(__file__).parent / "fixtures" / "astra_zeneca_lot.sc4lot"


def test_build_patch_writes_irm_override_with_corrected_zone_types():
    finding = LotFinding(
        content_hash="abc123",
        file_path=str(FIXTURE_LOT),
        package_name="test:pkg", lot_name="Test", purpose_type="I-D",
        tiles=16, current_stage=1, current_capacity=20, current_zone_types="9",
        irm_status="violation", cam_status="not_applicable",
        proposed_fix='{"zone_types": [8]}', decision="approved",
    )

    patch_bytes = build_patch([finding])

    entries = read_index(patch_bytes)
    assert len(entries) == 1
    exemplar_entry = entries[0]
    assert exemplar_entry.type == EXEMPLAR_TYPE
    assert exemplar_entry.instance == 0x3D5E601C  # same instance as the original

    props = read_exemplar(patch_bytes, exemplar_entry)
    assert props[0x88EDC793].values == [8]  # corrected to Medium
    assert props[0x27812837].values == [3]  # Growth Stage unchanged from original


def test_build_patch_skips_findings_without_zone_types_fix():
    finding = LotFinding(
        content_hash="xyz", file_path=str(FIXTURE_LOT), package_name=None,
        lot_name=None, purpose_type="I-HT", tiles=16, current_stage=3,
        current_capacity=292, current_zone_types="9", irm_status="ok",
        cam_status="candidate", proposed_fix=None, decision="approved",
    )
    patch_bytes = build_patch([finding])
    assert read_index(patch_bytes) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_patch.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.patch'`

- [ ] **Step 3: Implement**

```python
# src/plugin_scanner/patch.py
"""Build the single override .dat from approved findings.

Only IRM zone-type fixes are handled in this iteration: a same-instance
override exemplar with every property copied from the original except Zone
Types (and, if present, the paired Wealth/Purpose Types arrays, kept the
same length as Zone Types for consistency). CAM sibling-lot generation is
follow-up work; findings whose proposed_fix has no "zone_types" key are
skipped rather than guessed at.
"""
from __future__ import annotations

import json
from pathlib import Path

from .constants import PROP_PURPOSE_TYPES, PROP_WEALTH_TYPES, PROP_ZONE_TYPES
from .dbpf.container import EXEMPLAR_TYPE, read_index
from .dbpf.container import write_dbpf
from .dbpf.entry_reader import read_exemplar
from .dbpf.exemplar import Property, serialize_text
from .state import LotFinding


def _find_lotconfig_exemplar(file_path: Path):
    data = Path(file_path).read_bytes() if Path(file_path).is_file() else None
    if data is None:
        # file_path may be a package folder; search it for the LotConfigurations file
        for candidate in sorted(Path(file_path).rglob("*")):
            if candidate.suffix.lower() not in (".sc4lot",):
                continue
            data = candidate.read_bytes()
            break
    if data is None:
        return None, None, None
    for entry in read_index(data):
        if entry.type != EXEMPLAR_TYPE:
            continue
        props = read_exemplar(data, entry)
        if props and PROP_ZONE_TYPES in props:
            return data, entry, props
    return None, None, None


def build_patch(findings: list[LotFinding]) -> bytes:
    entries: list[tuple[int, int, int, bytes]] = []

    for finding in findings:
        if finding.decision != "approved" or not finding.proposed_fix:
            continue
        fix = json.loads(finding.proposed_fix)
        if "zone_types" not in fix:
            continue

        _data, entry, props = _find_lotconfig_exemplar(Path(finding.file_path))
        if entry is None:
            continue

        new_zone_types = fix["zone_types"]
        props[PROP_ZONE_TYPES] = Property(
            id=PROP_ZONE_TYPES, name="LotConfigPropertyZoneTypes",
            type="Uint8", values=new_zone_types, is_array=True,
        )
        if PROP_WEALTH_TYPES in props:
            props[PROP_WEALTH_TYPES].values = [props[PROP_WEALTH_TYPES].values[0]] * len(new_zone_types)
        if PROP_PURPOSE_TYPES in props:
            props[PROP_PURPOSE_TYPES].values = [props[PROP_PURPOSE_TYPES].values[0]] * len(new_zone_types)

        for pid, prop in props.items():
            if prop.name is None:
                prop.name = f"Property_0x{pid:08x}"

        payload = serialize_text(props)
        entries.append((entry.type, entry.group, entry.instance, payload))

    return write_dbpf(entries)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_patch.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/patch.py tests/test_patch.py
git commit -m "feat: IRM override patch generation"
```

---

### Task 15: CLI

**Files:**
- Create: `src/plugin_scanner/cli.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_cli.py
from pathlib import Path

from plugin_scanner.cli import main

FIXTURES = Path(__file__).parent / "fixtures"


def _make_plugins_folder(tmp_path):
    plugins = tmp_path / "Plugins" / "400-industrial"
    folder = plugins / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir(parents=True)
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    return plugins.parent


def test_scan_then_report_shows_finding(tmp_path, capsys):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"

    main(["scan", "--plugins", str(plugins_root), "--db", str(db_path)])
    main(["report", "--db", str(db_path)])

    captured = capsys.readouterr()
    assert "I-HT" in captured.out
    assert "CAM: candidate" in captured.out


def test_decide_and_apply_writes_patch_file(tmp_path, capsys):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"
    patch_path = tmp_path / "irm-cam-compat.dat"

    main(["scan", "--plugins", str(plugins_root), "--db", str(db_path)])

    from plugin_scanner.state import StateStore
    store = StateStore(db_path)
    content_hash = store.pending()[0].content_hash

    main(["decide", "--db", str(db_path), content_hash, "approved"])
    main(["apply", "--db", str(db_path), "--out", str(patch_path)])

    assert patch_path.exists()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_cli.py -v`
Expected: `ModuleNotFoundError: No module named 'plugin_scanner.cli'`

- [ ] **Step 3: Implement**

```python
# src/plugin_scanner/cli.py
"""Command-line entry point: scan, report, decide, apply."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .patch import build_patch
from .report import render_report
from .sc4pac_meta import PackageIndex
from .scan_run import run_scan
from .state import StateStore


def _cmd_scan(args):
    store = StateStore(Path(args.db))
    package_index = PackageIndex.load(Path(args.lock)) if args.lock else None
    run_scan(Path(args.plugins), store, package_index)


def _cmd_report(args):
    store = StateStore(Path(args.db))
    print(render_report(store.pending()))


def _cmd_decide(args):
    store = StateStore(Path(args.db))
    store.decide(args.content_hash, args.decision)


def _cmd_apply(args):
    store = StateStore(Path(args.db))
    patch_bytes = build_patch(store.approved())
    Path(args.out).write_bytes(patch_bytes)
    print(f"Wrote {args.out}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="plugin-scanner")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan")
    p_scan.add_argument("--plugins", required=True)
    p_scan.add_argument("--db", required=True)
    p_scan.add_argument("--lock", required=False, default=None)
    p_scan.set_defaults(func=_cmd_scan)

    p_report = sub.add_parser("report")
    p_report.add_argument("--db", required=True)
    p_report.set_defaults(func=_cmd_report)

    p_decide = sub.add_parser("decide")
    p_decide.add_argument("--db", required=True)
    p_decide.add_argument("content_hash")
    p_decide.add_argument("decision", choices=["approved", "rejected"])
    p_decide.set_defaults(func=_cmd_decide)

    p_apply = sub.add_parser("apply")
    p_apply.add_argument("--db", required=True)
    p_apply.add_argument("--out", required=True)
    p_apply.set_defaults(func=_cmd_apply)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    args.func(args)


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_cli.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/cli.py tests/test_cli.py
git commit -m "feat: CLI (scan/report/decide/apply)"
```

---

### Task 16: Full test suite pass and README

**Files:**
- Create: `README.md`

- [ ] **Step 1: Run the entire test suite**

Run: `python3 -m pytest -v`
Expected: all tests across every file from Tasks 2-15 pass (30+ tests).

- [ ] **Step 2: Write `README.md`**

```markdown
# plugin-scanner

Scans a SimCity 4 Plugins folder for IRM zone-density violations and CAM
growth-stage gaps, and writes a single override `.dat` to fix them —
without ever modifying the original mod files.

## Usage

```bash
python3 -m plugin_scanner scan --plugins "/path/to/Plugins" --db state.sqlite --lock "/path/to/sc4pac-plugins-lock.json"
python3 -m plugin_scanner report --db state.sqlite
python3 -m plugin_scanner decide --db state.sqlite <content_hash> approved
python3 -m plugin_scanner apply --db state.sqlite --out "/path/to/Plugins/994-user-patches/irm-cam-compat.dat"
```

Re-running `scan` only reasons about new or changed lots (tracked by content
hash in the SQLite state file), so it's safe and fast to re-run after
installing new mods.

## Scope of this version

- IRM zone-type violation detection and fixing: implemented.
- CAM growth-stage sibling generation: detection only (`cam_status`) —
  patch generation for this is follow-up work, see
  `docs/superpowers/specs/2026-07-13-irm-cam-compat-tool-design.md`.
- I-M's old-fashioned-vs-modern style split is never auto-decided (see the
  design spec's "Known limitation").
```

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: README"
```

---

## Self-review notes (for the implementer)

- **Spec coverage:** DBPF read/write, QFS decode, text+binary exemplar codec, IRM rule, CAM stat formulas, SQLite state, report, and CLI are all covered. CAM *patch* generation (new sibling lot IDs, collision avoidance) is explicitly scoped as follow-up in Task 14/16 rather than half-built — the spec's fix-mechanics section describes it, but building it correctly needs new-ID collision handling that deserves its own focused plan once the IRM path is proven out end-to-end.
- **Type consistency check:** `LotFinding`, `LotRecord`, and `Property` field names are used identically across `scanner.py`, `scan_run.py`, `state.py`, `report.py`, and `patch.py` — verified during writing.
- **No placeholders:** every step has runnable code and a concrete expected-output line.
