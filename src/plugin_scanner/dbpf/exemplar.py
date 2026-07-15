"""Exemplar property parsing: text (EQZT/CQZT) and binary (EQZB/CQZB) codecs.

Text format verified directly against a real installed lot's Building
exemplar during design. Binary format verified against SC4PIM-X's parser as
a read-only reference (see design spec for the licensing note on why this
module is independently written rather than derived from that source).
"""
from __future__ import annotations

import struct as _struct
from dataclasses import dataclass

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
    width = {"Uint8": 2, "Sint16": 4, "Uint32": 8, "Sint32": 8, "Sint64": 16}.get(type_name, 8)
    if v < 0:
        v &= (1 << (width * 4)) - 1
    return f"0x{v:0{width}x}"


def _format_value(v, type_name: str) -> str:
    if type_name == "Float32":
        # repr() gives the shortest decimal string that parses back to the
        # exact same float -- a fixed `.8f` precision doesn't guarantee
        # that (some real values need more digits), and an inexact
        # round-trip on an untouched property silently trips patch.py's
        # "did anything unintended change" safety check.
        return repr(v)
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


_SIGNED_BITS = {"Sint16": 16, "Sint32": 32, "Sint64": 64}


def _parse_value(raw: str, type_name: str):
    raw = raw.strip()
    if type_name == "Float32":
        return float(raw)
    if type_name == "Bool":
        return raw == "True"
    v = int(raw, 16) if raw.lower().startswith("0x") else int(raw)
    bits = _SIGNED_BITS.get(type_name)
    if bits is not None and raw.lower().startswith("0x") and v >= (1 << (bits - 1)):
        v -= 1 << bits
    return v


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


def parse_binary(buf: bytes) -> dict[int, Property]:
    if buf[:4] not in (b"EQZB", b"CQZB"):
        raise ValueError("not a binary exemplar")

    try:
        pos = 8
        pos += 12  # ParentCohort: 3x Uint32 TGI, unused by this tool
        (prop_count,) = _struct.unpack_from("<I", buf, pos)
        pos += 4

        props: dict[int, Property] = {}
        for _ in range(prop_count):
            prop_id, type_value, size_of_counter = _struct.unpack_from("<IHH", buf, pos)
            pos += 8
            if type_value not in TYPE_NAMES:
                raise ValueError(f"unknown exemplar property type code: {type_value}")
            type_name = TYPE_NAMES[type_value]

            if type_value == 3072:  # String
                pos += 1  # count byte, always 1 for strings
                (strlen,) = _struct.unpack_from("<I", buf, pos)
                pos += 4
                if pos + strlen > len(buf):
                    raise ValueError("truncated binary exemplar string value")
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
    except (_struct.error, IndexError) as e:
        raise ValueError(f"truncated or corrupt binary exemplar: {e}") from e

    return props
