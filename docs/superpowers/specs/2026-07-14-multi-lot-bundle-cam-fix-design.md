# Multi-Lot Bundle CAM Fix — Design

## Purpose

Extend the scanner/patcher so it can correctly diagnose and fix CAM growth-stage
gaps in package folders that contain more than one lot — currently detected
(via `multi_lot_bundle=1`) but deliberately left untouched, since the
scanner's original one-record-per-folder model can't tell which Building
exemplar belongs to which LotConfigurations exemplar when a folder holds more
than one of either.

**Scope:** only the real, growable industrial buildings already pending as
CAM candidates and flagged `multi_lot_bundle=1` — concretely, 8 mattb325
packages (`bonfolk-hosiery`, `2121-north-san-fernando-rd`, `maxs-microchips`,
`newsome-mill`, `kane-tiberium`, `havoc-bioenhancements`,
`stratton-biotech`, `old-timber-warehouses`). IRM's own content
(`memo:industrial-revolution-mod`'s core `.dat`, and the `t-wrecks`
IRM-addon-set packages) is explicitly **out of scope** — that content *is*
IRM, not third-party content that needs preparing for IRM, and the 2 pending
IRM "violations" found inside it should be rejected, not acted on.

## Background: what's actually in these folders

Inspecting the real files (see conversation record) found three distinct
shapes, all explainable by one underlying fact: a folder can contain more
than one Building exemplar (has a `Purpose` property) and/or more than one
LotConfigurations exemplar (has a `Zone Types` property), and the *only*
correct way to know which LotConfig uses which Building is to find the real
correlation between them — the current scanner doesn't try, so it silently
mixes properties from unrelated lots (`multi_lot_bundle` exists as a
red-flag for exactly this failure mode).

- Some folders have **one Building, several LotConfigs** — alternate
  footprint-size options for the same building (e.g. `bonfolk-hosiery` ships
  a 3x4 and a 5x5 version of the same Bonfolk Hosiery, both at growth stage 3).
  No ambiguity: there's only one possible Building.
- Some have **one Building, several LotConfigs at different current
  stages** (`maxs-microchips`: 8x8 at stage 2, 6x6 at stage 3; `newsome-mill`:
  two stage-3 variants and one stage-2 variant) — all sharing one Capacity
  Satisfied value, because that property lives on the Building, not the
  LotConfig.
- Some have **two Buildings, each with its own dedicated LotConfig(s)**, i.e.
  a real two-stage family already (`havoc-bioenhancements`: an 8x8/stage-2
  building at capacity 1120, and a 5x5/stage-3 building at capacity 468, each
  with their own Building exemplar). `old-timber-warehouses` is a variant of
  this: two Buildings, but only one has any LotConfig referencing it in this
  folder — the second (`Metalsmiths_sterling`) is an orphan and should never
  be touched.

## Correlating a LotConfig to its Building

Within one folder:

1. Enumerate every Building-type exemplar (`Purpose` property present) and
   every LotConfigurations-type exemplar (`Zone Types` property present),
   each recorded with its file path, TGI (Type/Group/Instance — the
   Type/Group/Instance triple that addresses one specific exemplar record),
   and Exemplar Name (`0x00000020`).
2. If the folder has exactly one Building: every LotConfig correlates to it
   trivially (covers the single-lot case unchanged, and the
   one-Building-many-LotConfigs case).
3. If the folder has more than one Building: for each LotConfig, pick the
   Building whose Exemplar Name is the **longest substring match** within the
   LotConfig's Exemplar Name (e.g. `"IHT$$$2_8x8_Mattb325_HavocBio(8x8)"`
   contains `"Mattb325_HavocBio(8x8)"` in full, which beats the shorter
   `"Mattb325_HavocBio"` candidate that's also technically a substring). If no
   Building name is a substring match at all, that LotConfig is unresolved —
   skip it, same convention as every other "can't find it, don't guess"
   path already in the codebase.
4. A Building with zero correlated LotConfigs is simply never emitted as
   part of any record — this is what makes `old-timber-warehouses`'s orphan
   Building inert without any special-case code.

This was validated by hand against all 8 real folders in scope before
committing to it (see conversation record); a proper decode of the LotConfig's
internal object-placement data (`LotConfigPropertyLotObjectData`,
`0x88EDC900`+) would be the mechanically "real" way to do this, but that
property's layout is an undocumented flat list mixing building/prop/paving
placements with no field names, and getting it wrong would silently produce
a wrong patch rather than a crash. Name correlation is simpler, good enough
for every real case found, and easy to sanity-check by eye against the
generated fixes before ever applying them.

## Fix algorithm

An earlier draft of this section grouped lots by Building *first*, then asked
"which group is at the top stage" — that's wrong: for `maxs-microchips` (one
Building, a stage-2 LotConfig and a stage-3 LotConfig), that's a single
group, so extending "the group" would have wrongly dragged the stage-2 lot up
with it, contradicting the whole point of leaving lower stages untouched.
Grouping by Building is only the right tool for the capacity-recompute step;
which lots get bumped at all has to be decided per-LotConfig, folder-wide,
first.

1. Look at every LotConfig in the folder together (regardless of which
   Building it correlates to) and find the single highest **current** growth
   stage among them — the folder's top stage.
2. Every LotConfig sitting at that top stage gets bumped by one stage, via
   the existing `cam_target_stage(natural_stage(...))` policy. Every
   LotConfig below the top stage is left completely untouched — including
   one that shares a Building with a LotConfig that *is* being bumped
   (`maxs-microchips`'s stage-2 8x8 LotConfig stays alone even though its
   Building is about to get a new capacity for the stage-3 6x6 sibling).
3. For each Building that has at least one LotConfig being bumped, recompute
   its one shared Capacity Satisfied (and derived stats) using the **larger**
   footprint among only *that Building's bumped siblings* — never an
   untouched lower-stage sibling. `bonfolk-hosiery`: both siblings are at the
   folder's only stage (3), so both get bumped together and the larger of
   the two (5x5) is the reference. `maxs-microchips`: only the 6x6 sibling is
   bumped, so its own footprint is the reference directly.
4. Folders where the top-stage LotConfig and a lower-stage LotConfig sit on
   *different* Buildings (`havoc-bioenhancements`, `stratton-biotech` — a
   real two-building family) fall out of the same rule for free: only the
   Building whose LotConfig is at the folder's top stage gets touched at all.
5. Ties for the folder's top stage across two different Buildings (not
   observed in any of the 8 real folders, but not excluded by the data
   either) are handled the same way as same-Building same-stage siblings —
   every LotConfig at that top stage gets bumped, per step 2, with no
   separate rule needed.

A lot's own footprint ("tiles") should be read from the LotConfig's own
`LotConfigPropertySize` property (`0x88EDC790`, a `[width_tiles, depth_tiles]`
pair) rather than derived by dividing the Building's physical Occupant Size
by 16 and rounding — confirmed via the real files that two different-stage
siblings sharing one Building can report *identical* Occupant Size despite
being genuinely different footprints (8x8 vs 5x5 in `havoc-bioenhancements`),
which makes the existing heuristic unreliable specifically for this case.
This is a strict accuracy improvement for every lot, not just bundles; no
regression is expected for the 18 already-applied single-lot fixes since
`tiles` isn't part of `content_hash` (only purpose/capacity/growth_stage/
zone_types/occupant_size are), so this can't create duplicate or orphaned
rows for already-scanned lots — a re-scan just updates the field in place.

## Data model changes

`LotRecord` (scanner.py) gains, per lot:
- `lot_config_file`, `lot_config_instance` — exactly where to write the
  Growth Stage / Zone Types override.
- `building_file`, `building_instance` — exactly where to write the Capacity
  Satisfied / derived-stats override.
- `building_group_key` — ties together LotRecords that share one Building,
  so `scan_run.py` can apply the group-level policy above instead of
  reasoning about one lot in isolation.

`state.py`'s `lots` table gains the same four fields as nullable columns.
`scan_run.py`'s "already seen" branch (currently only refreshes
`last_scanned_at`/`file_path`/`package_name`) must also refresh these new
location fields on every scan, even for unchanged content hashes — otherwise
the 18 already-approved rows would keep working today but silently break the
next time `apply` runs after this change ships, since they'd have no location
data to patch against. This is a location backfill, not a re-diagnosis:
`irm_status`/`cam_status`/`proposed_fix` stay whatever they already were for
unchanged hashes.

`patch.py`'s `_find_lotconfig_exemplar`/`_find_building_exemplar` stop
searching a folder for "whichever file has the right property" and instead
open the exact file and TGI the database row points to. This removes the
underlying ambiguity risk entirely, rather than mitigating it.

## Manifest file

`apply` writes a JSON manifest alongside the `.dat`
(`901-auto-cam-irm/irm-cam-compat.manifest.json`), fully regenerated together
with it every time (same approved-findings query, so they can never drift out
of sync with each other). Purpose: a script-readable (not prose) index of
what's currently in the patch, so "what's patched, and why" doesn't require
opening `state.sqlite` directly. Shape:

```json
{
  "entries": [
    {
      "content_hash": "…",
      "package_name": "mattb325:havoc-bioenhancements",
      "file_path": "…",
      "purpose_type": "I-HT",
      "fix": {"growth_stage": 4}
    }
  ]
}
```

`content_hash` is the same identifier the `decide` command already accepts,
so removing or updating one lot's fix is: look it up in the manifest, run
`decide <hash> rejected` (or approve a different fix), re-run `apply`.

## Testing

- New fixtures copied from the real files: `havoc-bioenhancements` (two-group
  family), `bonfolk-hosiery` (one group, same-stage siblings),
  `maxs-microchips` (one group, different-stage siblings),
  `old-timber-warehouses` (orphan Building) — covering every real shape found.
- Unit tests for the correlation function against these fixtures, asserting
  the exact expected (LotConfig → Building) pairing and grouping per folder.
- Unit tests for the fix algorithm against hand-computed expected target
  stages and recomputed capacities for each fixture.
- Regression test: re-scanning the already-scanned single-lot folders (e.g.
  Astra Zeneca) must produce identical `content_hash`es and identical
  proposed fixes to before this change.
- End-to-end, after implementation: re-run `scan` fresh against the real
  Plugins folder in report-only mode, review the new proposed fixes for the 8
  mattb325 folders by hand before approving or applying anything — same
  human gate used for the first batch of 18.

## Error handling

- No confident Building correlation for a LotConfig → skip it, never guess
  (matches every existing "not found" convention in the codebase).
- The existing `_verify_only_touched_properties_changed` safety check still
  applies to every write this produces, including the new sibling-bump and
  shared-capacity-recompute cases.

## Non-goals

- No new lot instances / minted IDs — every fix stays an in-place override of
  an existing TGI, consistent with the earlier decision to avoid sibling-lot
  generation.
- No special-casing for folders with more than two real Buildings — none
  observed among the 8 in scope; the grouping algorithm above doesn't assume
  a maximum group count, so it should generalize without new code if one
  ever turns up.
- IRM's own packages (`memo:industrial-revolution-mod`, the `t-wrecks`
  addon-set packages) are out of scope; their pending findings should be
  rejected, not fixed, as part of this work.
