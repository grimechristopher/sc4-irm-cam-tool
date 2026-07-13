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

**CAM sibling addition** (a building family with only low CAM stages
available): new TGI (derived deterministically from the original's IID,
collision-checked against everything seen this run), reusing the original's
model/prop resource keys, with:
- `Growth Stage` = target stage
- `Capacity Satisfied` = `tiles × STAGEvsDENSITY[purpose][stage]`
- Pollution (air/water/garbage), Power Consumed, Water Consumed, Building
  Value, Bulldoze Cost, Construction Time, and MaxFireStage all recomputed
  from that new capacity using the PIM-X-derived formulas, so the sibling is
  a fully consistent stat block rather than a bare capacity bump.

## Error handling

- Per-file parse failures (unrecognized compression/format) are caught,
  logged with the file path, and skipped — never abort the whole scan.
- IRM override safety check (above) prevents silently-wrong overrides.
- New-ID collisions for CAM siblings are checked against the full scan set
  plus the in-progress patch; perturb and retry on collision.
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
