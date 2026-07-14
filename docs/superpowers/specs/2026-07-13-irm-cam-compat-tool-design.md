# IRM/CAM Plugin Compatibility Tool — Design

## Purpose

A standalone Python CLI tool that scans a SimCity 4 `Plugins` folder, identifies
growable RCI lots that are missing Industrial Revolution Mod (IRM) zone-density
compliance or Colossus Addon Mod (CAM) higher-growth-stage variants, and
generates a single override `.dat` file to fix/extend them — without ever
modifying the original mod files.

Motivating context: the user runs both IRM and CAM together. IRM restricts
I-D to Medium-density industrial zones and I-HT to High-density zones (I-M can
validly be either, split by the building's visual style — see "Known
limitation" below). CAM extends growth stages for all RCI types beyond
vanilla's cap (Industrial 1-3 → 1-10), with lots needing capacity numbers that
fit CAM's density curve at whatever stage they're assigned.

## Non-goals

- Not a general-purpose DBPF/lot editor. No GUI, no interactive lot editing.
- Does not touch original mod files. All changes land in one generated
  override `.dat`.
- Does not attempt to resolve the I-M "old-fashioned vs. newer style" question
  automatically — that's a human aesthetic judgment call the tool surfaces
  but never decides (see "Known limitation").

## Architecture

```
plugin_scanner/           (new standalone repo)
├── dbpf/
│   ├── container.py      DBPF header + index (TGI) read/write
│   ├── qfs.py             RefPack/QFS decode + encode (clean-room)
│   └── exemplar.py        Text (EQZT/CQZT) and binary (EQZB/CQZB) property
│                          codec: read → {prop_id: (type, values)}, and write
├── scanner.py             Walk Plugins/, find LotConfigurations + linked
│                          Building exemplars, extract relevant properties
├── sc4pac_meta.py         Cross-reference file paths against
│                          sc4pac-plugins-lock.json for package names
├── rules.py               STAGEvsDENSITY ratio tables, IRM zone-bucket
│                          rules, and the PIM-X-derived stat-block formulas
│                          (pollution/power/water/bulldoze/construction time/
│                          fire stage) for synthesizing CAM sibling lots
├── state.py               SQLite persistence (single file)
├── report.py              Render pending/candidate findings for review
├── patch.py               Build the single override .dat from approved rows
└── cli.py                 `scan`, `report`, `decide`, `apply` subcommands
```

All binary-format knowledge (DBPF layout, RefPack algorithm, exemplar
property encoding) is implemented independently in this codebase. It was
*verified* against real installed lot files and against SC4PIM-X's source
(itself an unlicensed decompilation of an abandoned 2009 tool — "all rights
reserved", no formal license granted) purely as a reference to confirm our
own understanding of the file formats, matching that project's own
clean-room approach to RefPack. No code is copied or vendored from it.

## Data model (SQLite: `plugin_scanner_state.sqlite`)

Single table `lots`, keyed by `content_hash` = SHA-256(TGI + raw exemplar
bytes) — stable across file moves, changes when a mod updates.

| column | meaning |
|---|---|
| `content_hash` (PK) | hash of TGI + exemplar bytes |
| `file_path`, `package_name`, `lot_name` | provenance, for the report |
| `purpose_type` | I-D / I-M / I-HT / R$ / R$$ / R$$$ / CS$ / CS$$ / CS$$$ / CO$$ / CO$$$ |
| `tiles`, `current_stage`, `current_capacity`, `current_zone_types` | parsed facts |
| `irm_status` | `ok` / `violation` / `not_applicable` (R/C lots, or I-M — see below) |
| `cam_status` | `ok` / `candidate` / `not_applicable` |
| `proposed_fix` | JSON: corrected Zone Types, or new stage + recomputed stat block |
| `decision` | `pending` / `approved` / `rejected` |
| `first_seen_at`, `last_scanned_at` | bookkeeping |

`irm_status` for I-M lots is always `not_applicable` (both Medium and High
are valid placements; nothing to flag as wrong) — the *current* Zone Types
value is still recorded and shown in the report for the user's own awareness,
per "Known limitation" below.

## Data flow

```
scan:   walk Plugins/ → parse each .dat/.sc4lot/.sc4model → for lots with a
        new/changed content_hash, run rules.py → upsert row as `pending`
        (existing unchanged hashes are skipped, not re-reasoned)

report: query DB for decision='pending', render human-readable findings
        (grouped by package_name) — no files written

decide: flip `decision` on specific content_hash(es), or --all-irm-violations
        / --all-cam-candidates

apply:  rebuild ONE Plugins/901-auto-cam-irm/irm-cam-compat.dat from every
        row currently decision='approved' — full rebuild each time, not an
        incremental append, so it's always reproducible from DB state.
        Rows whose file_path no longer exists get marked `stale` and
        excluded.
```

Load order: `901-auto-cam-irm` sorts after all real content folders
(`400-industrial`, etc.), so the IRM same-TGI overrides win as "last loaded."

## Fix mechanics

**IRM violation fix** (I-D not Medium, I-HT not High, or anything zoned Low):
same TGI as the original LotConfigurations exemplar, every property copied
verbatim except Zone Types (and its paired Wealth/Purpose Types array
entries). Before writing, the tool diffs its generated property set against
the parsed original and asserts only those fields differ — abort with a
report error rather than write a mismatched override.

**CAM stage fix** (a lot only available at CAM's vanilla-compatible stages,
≤3): patches the existing lot **in place** — same TGI, same mechanism as the
IRM fix above — rather than adding a new sibling lot at a new ID. This is a
deliberate simplification over the original sibling-lot design: it reuses
the already-built same-instance-override + safety-check machinery instead of
needing new-ID minting and collision handling, at the cost of the lot's
original lower stage no longer being available (a small city that could
previously grow this building at stage 3 no longer can, until the city
reaches the new target stage's threshold).

Target stage is computed, not fixed, per lot:
1. Find the lot's "natural" stage — whichever stage `S` in
   `STAGEvsDENSITY[purpose]` makes `tiles × ratio[S]` closest to the lot's
   *current* capacity (i.e., which stage the author's own capacity choice
   already best matches).
2. Target stage = `min(natural stage + 1, 9)` — the *top* of the lot's
   natural 3-stage range `[natural-1, natural, natural+1]`. This mirrors the
   official CAM manual's own convention for picking a stage for a *new*
   lot — PIM-X derives a 3-stage-wide candidate range from the model's
   geometry and recommends the *middle* of it — but applied to an *existing*
   lot whose current stage/capacity already sits at (or near) that natural
   middle. Since the whole point of this fix is to move the lot into CAM's
   comparatively starved stage 4-9 range rather than leave it unchanged, the
   top of its own natural range is the right anchor: it's the highest stage
   still consistent with the lot's own geometry-implied density, not an
   arbitrary jump past it. (An earlier version of this policy used `+2`,
   reasoning from the range's *width* rather than its *top* — that shift
   past the lot's own natural range wasn't actually grounded in the manual's
   convention, and was corrected during implementation once the manual's
   actual mechanism was understood.) The ceiling of 9 matches
   `STAGEvsDENSITY`'s verified range (CAM extends industrial to stage 10,
   but no verified per-stage ratio exists for 10). This policy is a reasoned
   choice, not a documented "existing-lot conversion" standard — no such
   standard exists (confirmed against the CAM 2.5+ manual and community
   discussion) — so it should be understood as *our* judgment call, clearly
   explainable but not authoritative.
3. `Capacity Satisfied` = `tiles × STAGEvsDENSITY[purpose][target stage]`,
   recalculated for that lot's own tiles/purpose.
4. Pollution (air/water/garbage), Power Consumed, Water Consumed, and
   Building Value are recomputed from that new capacity using the
   PIM-X-derived formulas (`rules.compute_derived_stats`), so the patched
   lot is a fully consistent stat block, not a bare capacity/stage bump.
   `Worth`, `Bulldoze Cost`, `Construction Time`, and `MaxFireStage` are
   geometry-only (depend on Occupant Size, which is unchanged) and are left
   untouched, along with every other property.

The `STAGEvsDENSITY` ratios themselves were independently confirmed current
for CAM 2.5+ (the version in active use, requiring game version 1.1.641):
the official CAM 2.5 manual states the growth-stage-vs-density values are
"the same as CAM 1.0 with exception to the Agricultural stages" — so no
update to the table was needed. The same manual's own "IRM Support" section
also independently confirms this tool's IRM zone convention and property
(`LotConfigPropertyZoneTypes`, values `0x08`=Medium/`0x09`=High Industrial)
are exactly correct.

## Error handling

- Per-file parse failures (unrecognized compression/format) are caught,
  logged with the file path, and skipped — never abort the whole scan.
- Override safety check (above) applies to both IRM and CAM fixes and
  prevents silently-wrong overrides; a failed check skips that finding
  rather than writing a mismatched patch.
- Re-running `scan` after installing new mods only reasons about
  new/changed content hashes.

## Testing

- Unit tests for RefPack decode/encode against fixture bytes (including at
  least one real installed lot's compressed exemplar, already hand-verified
  during design).
- Unit tests for text- and binary-format exemplar parsing against real
  fixtures (Astra Zeneca Laboratory `.SC4Desc`/`.SC4Lot`, hand-verified).
- Unit tests for `rules.py` formulas, asserting they reproduce real numbers
  (Astra Zeneca: 16 tiles × 19.1 ≈ 292 I-HT jobs).
- Round-trip test: parse a real lot, re-serialize, re-parse, assert identical
  property set.
- End-to-end test in report-only mode against the user's real Plugins
  folder, asserting it flags exactly the previously hand-identified lots and
  no false positives on already-compliant ones.

## Known limitation: I-M style is not auto-decidable

IRM permits I-M lots at either Medium (old-fashioned) or High (modern)
density — both are mechanically valid, so there is no property-level check
that can call one "wrong." The tool reports each I-M lot's current bucket for
the user's own review but never changes it. How to eventually help with this
(e.g. surfacing it more prominently, or some heuristic/manual-tagging
workflow) is deferred to a future iteration.
