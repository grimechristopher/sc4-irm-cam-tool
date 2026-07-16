# I-M Lot Renderer (No-Thumbnail Coverage) Design

## Goal

Render a real, textured image for each of the 145 I-M lots (of the 288 currently
in the review tool) that has no embedded PNG lot-preview thumbnail today, so
the browser-based review tool (`im-review.html`) can show real visual evidence
for every lot instead of the "No preview — decide from the stats below"
fallback. The other 143 lots, which already have a usable embedded thumbnail,
are untouched.

## Background

The review tool exists because IRM's old-brick-vs-modern split for
Manufacturing (I-M) lots is a pure appearance judgment — nothing in the
exemplar data encodes it (confirmed empirically earlier in this project across
175 real lots: pollution, flammability, worth, wealth, and max-fire-stage all
failed to correlate with real author-assigned zone). 143 of 288 I-M lots
already have an embedded PNG preview (DBPF entry type `0x856ddbac`) that the
review tool displays directly. This project has never parsed SC4's `S3D` mesh
format or `FSH` texture format — only DBPF container reading, QFS
decompression, and exemplar property parsing exist today
(`src/plugin_scanner/dbpf/{container,qfs,exemplar,entry_reader}.py`).

## Non-goals

- Replacing the 143 existing embedded thumbnails.
- Live, in-browser 3D rendering (Three.js, orbit controls). Output is a single
  static pre-rendered PNG per lot, generated offline and embedded in
  `data.json` exactly like the existing thumbnails.
- Multiple LOD levels, multiple rotation-variant models, or animated/
  multi-state buildings — the survey below confirms none of the 145 lots need
  this.
- Anti-aliasing, multi-light shading, or other rendering polish beyond flat/
  Lambertian shading — this is a "good enough to judge architectural style"
  render, not a beauty shot.
- Any change to the main `scan`/`report`/`decide`/`apply` CLI pipeline. This
  is a standalone script (mirroring how the review tool's `data.json` has
  been generated throughout this project), built on newly tested library
  code under `src/plugin_scanner/`.
- Generalizing to non-I-M lots or content outside the already-scanned
  Plugins folder.

## Licensing constraint (binding on implementation)

A copy of SC4PIM-X (a modern, actively maintained community tool) is
available locally for reference. Its `pyproject.toml` states
`license = "All rights reserved"`, and its README confirms no formal license
was ever granted by the original author. Per this project's own established
practice for the DBPF/QFS/exemplar work (see
`2026-07-13-irm-cam-compat-tool-design.md`), PIM-X's source may be **read as
a reference to understand the S3D/FSH binary formats and verify our own
understanding**, but **no code may be copied or vendored from it**. Every
parser and the rasterizer are clean-room implementations, written from
scratch in this codebase.

## Survey findings (real data, not assumed spec coverage)

Rather than implementing against the full generic S3D/FSH specification,
implementation scope is bounded by what these 145 specific lots actually
contain — surveyed directly from the real files already on disk:

- **144 of 145** Building exemplars store their model reference in
  `Resource Key Type 1` (property `0x27812821`); the remaining 1 uses
  `Resource Key Type 0` (`0x27812820`). Both are documented as
  Uint32/Count-3 properties.
- **All 145**, without exception, store exactly **3 values** (one TGI: type,
  group, instance) in that property — not an array of per-rotation/per-zoom
  keys. The type value decodes to `0x5AD0E817` in every case, confirming a
  single S3D model reference per building.
- None of the 145 use the more exotic `Resource Key Type 2–5` properties
  (unique-per-zoom-and-rotation, unique-per-zoom, or multi-model/multi-state
  variants).

Conclusion: every one of these 145 buildings references **exactly one S3D
model file** — the game evidently rotates this single model at render time
rather than these authors baking separate per-rotation models. The renderer
only needs to resolve and parse one model per lot, and since both properties
are shaped identically here (one 3-value TGI), resolution is: check
`0x27812821` first, fall back to `0x27812820` if absent — no other
distinction between the two matters for this feature.

The equivalent survey for FSH texture pixel encodings referenced by those
145 models has **not** been run yet — S3D's material list must be parsed
first to know which FSH entries to inspect. This is Task 1 of the
implementation plan, not something to guess at up front.

## Architecture

New files, alongside the existing `dbpf/` modules:

- `src/plugin_scanner/dbpf/s3d.py` — S3D mesh parser. Reads one model's
  vertex positions, UVs, face/triangle indices, and its material list
  (each material referencing an FSH texture's group/instance). Scope: single
  LOD, single static frame — no animation, no multi-rotation resolution
  (confirmed unnecessary by the survey above).
- `src/plugin_scanner/dbpf/fsh.py` — FSH texture decoder. Scope (pixel
  formats to support) is set by Task 1's survey of what these 145 lots'
  models actually reference, not the full FSH spec. Decodes only the base
  (largest) mip level.
- `src/plugin_scanner/render.py` — NumPy-based software rasterizer: project
  triangles into camera space, z-buffer, sample the decoded texture per
  pixel, flat/Lambertian shading from one fixed light direction. No GPU, no
  new third-party rendering dependency. Fixed camera: a single elevated
  three-quarter angle (not top-down, not straight-on) chosen because that's
  the angle that actually shows roofline, wall massing, and texture — the
  cues that distinguish old-brick from modern. Output: 200×200 PNG (matching
  the existing embedded thumbnails' rough size), flat neutral background
  matching the review tool's `--surface-alt` thumb-box background.
- A pipeline script (scratch space, like the existing `data.json` generation
  scripts): for each of the 145 lots — resolve Building exemplar → resource
  key → S3D file/TGI → parse mesh → resolve material's FSH file/TGI →
  decode texture → rasterize → PNG bytes → base64 → merge into that lot's
  existing `data.json` record (its `thumb` field, currently `null`).

## Error handling

Coverage bar is **all 145**, not best-effort. Unlike other parts of this
project (which deliberately skip and fall back when data is ambiguous — e.g.
the multi-lot-bundle correlation risk), a lot in this specific, already-
surveyed set failing to render is treated as **a bug to fix**, not a case to
silently exclude. The final acceptance check is a script asserting all 145
produced a non-null image; any failure blocks completion until root-caused.

## Testing

Matches this project's existing TDD convention: unit tests for `s3d.py` and
`fsh.py` are written against real fixture bytes extracted from the actual
lot files in this survey (not hand-crafted synthetic data), the same
practice already used for the DBPF/QFS/exemplar tests. The rasterizer is
tested against small hand-constructed meshes (a single flat quad, a simple
cube) where the expected pixel output is computable by hand. The final
acceptance gate — all 145 lots render — is an integration test, not a unit
test.

## Data flow summary

```
Building exemplar (state.sqlite: building_file/group/instance)
  -> read Resource Key Type 0/1 property -> S3D model TGI
  -> locate + read S3D entry (existing container.py/qfs.py handle the DBPF
     index/QFS-decompression step already; s3d.py parses the decompressed
     bytes)
  -> s3d.py: vertices, UVs, faces, material -> FSH texture TGI
  -> locate + read FSH entry (same container.py/qfs.py reuse)
  -> fsh.py: decode base mip level to an RGB(A) pixel buffer
  -> render.py: rasterize mesh + texture -> 200x200 PNG bytes
  -> base64-encode -> merge into data.json's `thumb` field for that lot_tgi
  -> regenerate im-review.html (existing template + data.json merge step,
     unchanged)
```
