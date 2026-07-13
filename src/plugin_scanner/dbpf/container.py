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
