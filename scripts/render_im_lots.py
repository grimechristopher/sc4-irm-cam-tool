#!/usr/bin/env python3
"""Render real textured images for the I-M lots with no embedded PNG
thumbnail, and merge them into the review tool's data.json. One-off data
generation script, not part of the tested plugin_scanner package -- see
docs/superpowers/plans/2026-07-15-im-lot-renderer.md.
"""
import base64
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from plugin_scanner.dbpf.container import read_index
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.dbpf.fsh import FORMAT_DXT1, FORMAT_DXT3, decode_dxt1, decode_dxt3, parse_fsh_header
from plugin_scanner.dbpf.qfs import decode as qfs_decode
from plugin_scanner.dbpf.s3d import parse_s3d
from plugin_scanner.render import CANDIDATE_VIEW_ANGLES, downsample_rgba, encode_png, fit_to_view, render_to_rgba
from plugin_scanner.resource_index import ResourceIndex

# Render at this many times the final 200x200 output, then box-downsample
# with alpha weighting -- render_to_rgba has zero anti-aliasing on its own
# (hard, nearest-neighbor edges), which on real ~6-8-triangle building
# models read as a blurry, hard-to-parse blob rather than a clean shape.
SUPERSAMPLE_FACTOR = 4
RENDER_SIZE = 200 * SUPERSAMPLE_FACTOR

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

# Real finding from visually inspecting the first pass of renders: for a
# meaningful subset of lots (concentrated in a few compilation packages),
# the Building exemplar this project's existing scanner correlates a lot to
# -- already used elsewhere for pollution/capacity stats -- resolves to a
# small decorative sub-piece (e.g. a rooftop vent prop from a shared "MEGA
# Props" pack) rather than the lot's main visual structure, when a lot is
# actually a multi-piece assembly (Anchor building + Mechanical/Out
# accessories). No camera angle fixes that -- the referenced model and
# texture genuinely are just the accessory. Below some real coverage floor,
# a render isn't showing the building at all, so it's more honest to treat
# it as unresolved (no preview) than to ship a near-blank or wrong-object
# image. This does NOT fix the underlying wrong-building-reference issue --
# that would need a real LotConfig placed-object-list parser (new,
# substantial work, not part of this pass) -- it only stops shipping the
# misleading output for lots that hit it.
MIN_COVERAGE_FRACTION = 0.03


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


def render_lot(index: ResourceIndex, conn: sqlite3.Connection, lot_tgi: str) -> tuple[np.ndarray, float] | None:
    """Resolve and render a lot, trying every angle in CANDIDATE_VIEW_ANGLES
    and keeping whichever yields the most non-transparent pixels. Returns
    (image, coverage_fraction), or None if the lot's model/texture can't be
    resolved or decoded at all (a different failure mode than "resolved but
    the best angle still looks sparse", which is left to the caller's
    quality gate rather than decided here).
    """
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
    if props is None:
        return None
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

    best_image = None
    best_coverage = -1.0
    for yaw_deg, pitch_deg in CANDIDATE_VIEW_ANGLES:
        viewed_positions = fit_to_view(model.positions, yaw_deg, pitch_deg)
        image = render_to_rgba(
            viewed_positions, model.uvs, model.faces, texture, width=RENDER_SIZE, height=RENDER_SIZE
        )
        coverage = float((image[:, :, 3] > 0).mean())
        if coverage > best_coverage:
            best_coverage = coverage
            best_image = image

    return downsample_rgba(best_image, SUPERSAMPLE_FACTOR), best_coverage


def main() -> None:
    print("Building resource index over the full Plugins folder (one-time)...")
    index = ResourceIndex.build(PLUGINS_ROOT)

    conn = sqlite3.connect(STATE_DB)
    data = json.loads(DATA_JSON.read_text())
    # Re-process everything this pipeline has ever touched (not just the
    # currently-thumbless lots) -- the quality gate below is new, so
    # earlier renders need to be re-evaluated against it, not just the 2
    # lots that never resolved at all.
    targets = [d for d in data if not d.get("thumb") or d.get("thumb_source") == "rendered"]

    resolved_count = 0
    gated_out = []
    unresolved = []
    passed_coverage = []
    for d in targets:
        result = render_lot(index, conn, d["tgi"])
        if result is None:
            d["thumb"] = None
            d.pop("thumb_source", None)
            unresolved.append(d["tgi"])
            continue
        image, coverage = result
        if coverage < MIN_COVERAGE_FRACTION:
            d["thumb"] = None
            d.pop("thumb_source", None)
            gated_out.append((d["tgi"], coverage))
            continue
        d["thumb"] = base64.b64encode(encode_png(image)).decode("ascii")
        d["thumb_source"] = "rendered"
        resolved_count += 1
        passed_coverage.append(coverage)

    print(f"Re-processed {len(targets)} lots (best-of-{len(CANDIDATE_VIEW_ANGLES)}-angles + quality gate).")
    print(f"  Passed quality gate (coverage >= {MIN_COVERAGE_FRACTION:.0%}): {resolved_count}")
    print(f"  Failed to resolve at all (no model/texture found): {len(unresolved)}")
    print(f"  Resolved but gated out for low coverage (<{MIN_COVERAGE_FRACTION:.0%}): {len(gated_out)}")

    unexpected_unresolved = [tgi for tgi in unresolved if tgi not in KNOWN_UNRESOLVABLE]
    if unexpected_unresolved:
        print(f"  Unexpected total-resolution failures (not the 2 known exceptions): {unexpected_unresolved}")

    if gated_out:
        print("  Gated-out TGIs (package/coverage), for reference:")
        for tgi, coverage in sorted(gated_out, key=lambda x: x[1]):
            row = conn.execute("SELECT package_name FROM lots WHERE lot_tgi=?", (tgi,)).fetchone()
            pkg = row[0] if row else "?"
            print(f"    {tgi} ({pkg}): {coverage:.1%}")

    if passed_coverage:
        values = sorted(passed_coverage)
        n = len(values)
        print(f"  Coverage among lots that passed: median {values[n // 2]:.1%}, "
              f"min {min(values):.1%}, max {max(values):.1%}")

    DATA_JSON.write_text(json.dumps(data))
    print("data.json updated. Regenerate im-review.html with the existing template-merge step.")


if __name__ == "__main__":
    main()
