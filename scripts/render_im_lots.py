#!/usr/bin/env python3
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
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
        write_png(image, Path(tmp.name))
        png_bytes = Path(tmp.name).read_bytes()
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
