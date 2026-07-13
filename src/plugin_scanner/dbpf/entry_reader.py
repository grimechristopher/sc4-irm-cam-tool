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
    """Read one DBPF index entry as a parsed exemplar.

    Returns None if the entry isn't an exemplar/cohort, or if the payload
    can't be decompressed or doesn't decode to a recognized exemplar magic.
    Raises ValueError if the content matches a recognized magic but is
    otherwise malformed (propagated from parse_text/parse_binary) --
    callers scanning many files should catch this per entry.
    """
    if entry.type not in (EXEMPLAR_TYPE, COHORT_TYPE):
        return None

    raw = read_entry_bytes(data, entry)
    buf = raw
    if raw[:4] not in _MAGICS:
        decoded = decode(raw[4:])
        if decoded is None or decoded[:4] not in _MAGICS:
            return None
        buf = decoded

    if buf[:4] in (b"EQZT", b"CQZT"):
        return parse_text(buf)
    return parse_binary(buf)
