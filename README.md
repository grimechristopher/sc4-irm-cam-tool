# plugin-scanner

Scans a SimCity 4 Plugins folder for IRM zone-density violations and CAM
growth-stage gaps, and writes a single override `.dat` to fix them —
without ever modifying the original mod files.

## Requirements

Python >=3.11. No third-party runtime dependencies — everything used is
from the standard library.

## Usage

Run as a module (there is no installed console-script entry point, and
`python3 -m plugin_scanner` will not work since the package has no
`__main__.py` — invoke `plugin_scanner.cli` directly). `src` is also not
installed as a package, so it must be made importable — the examples below
do this by running from the repo root with `PYTHONPATH=src`, which is what
every command below actually needs to work as shown:

```bash
PYTHONPATH=src python3 -m plugin_scanner.cli scan --plugins "/path/to/Plugins" --db state.sqlite --lock "/path/to/sc4pac-plugins-lock.json"
PYTHONPATH=src python3 -m plugin_scanner.cli report --db state.sqlite
PYTHONPATH=src python3 -m plugin_scanner.cli decide --db state.sqlite <lot_tgi> approved
PYTHONPATH=src python3 -m plugin_scanner.cli apply --db state.sqlite --out "/path/to/Plugins/901-auto-cam-irm/irm-cam-compat.dat"
```

Note: `apply` does not create the output folder (e.g. `901-auto-cam-irm`) — it must
already exist. Run `mkdir -p` on the target folder first if it doesn't exist yet.

`--lock` is optional on `scan`; without it, findings are still recorded but
won't be labeled with sc4pac package names. If the lock file can't be
loaded, `scan` prints a warning and proceeds without package-name
enrichment rather than failing.

Each lot is identified by its own TGI (Type/Group/Instance — the LotConfig
exemplar's real, stable address, the same identifier the game itself uses)
rather than a hash of its diagnosed content. Re-running `scan` only
re-reasons about a lot when its diagnosed content has actually changed since
last scan (e.g. a mod update), so it's safe and fast to re-run after
installing new mods. A lot whose content changes has its decision reset to
`pending` — a prior approval/rejection no longer applies to different
content. Findings that have already been decided (`approved` or `rejected`)
drop out of `report`'s pending list, even after a re-scan, as long as their
content hasn't changed.

`apply` writes a patch file even when there are no approved findings (an
empty, no-op `.dat`), printing a warning to stderr rather than failing. It
also writes a JSON manifest alongside the `.dat` listing every finding that
was actually written, keyed by `lot_tgi`.

All four subcommands exit with a clear, specific error on stderr (rather
than a stack trace) for common mistakes: a `--db` that doesn't exist yet
for `report`/`decide`/`apply`, a `--plugins` path that doesn't exist, or an
unknown TGI passed to `decide`. These are checked directly by the
subcommand. A missing parent directory for `--out`/`--db` is instead caught
by a generic exception handler around command dispatch in `main()` (not a
subcommand-specific pre-flight check), but the user-facing result is the
same: a clear error message rather than a crash.

## Testing

Run `pytest` from the repo root. No extra configuration is needed —
`pyproject.toml` already sets `pythonpath = ["src"]` for pytest, so the
`PYTHONPATH=src` prefix required above is not needed when running tests.

## Scope of this version

- IRM zone-type violation detection and fixing: implemented, and currently
  only for industrial purposes (`I-D`, `I-HT`). Residential (`R$`/`R$$`/`R$$$`)
  and Commercial (`CS$`/`CO$`) lots are recognized by the scanner (see the
  full `DEMAND_ID` map in `constants.py`) but are never evaluated for IRM
  violations.
- CAM growth-stage fixing: implemented, as an **in-place** patch — the
  existing lot's Growth Stage and Capacity Satisfied (plus recalculated
  pollution/power/water/building-value stats) are overridden directly on the
  same TGI, rather than adding a separate higher-stage sibling lot. The
  trade-off: the lot's original, lower stage is no longer available — a
  small city that could grow this building at its old stage no longer can,
  until the city reaches the new target stage's threshold. Target stage is
  computed per lot: find the lot's "natural" stage (whichever CAM
  density-curve stage its current capacity already best matches), then
  target = `min(natural stage + 1, 9)`. This mirrors the CAM manual's own
  convention for picking a stage for a *new* lot (a 3-stage-wide candidate
  range, picking a stage within it), applied here to an *existing* lot's own
  natural range — see
  `docs/superpowers/specs/2026-07-13-irm-cam-compat-tool-design.md`'s "CAM
  stage fix" section for the full rationale. This is a considered policy
  choice made by this tool's author, not a documented CAM standard — no such
  standard exists for converting an existing lot (confirmed against the CAM
  2.5+ manual). A lot needing both an IRM zone fix and a CAM stage fix gets
  both applied together in one consistent override, not two conflicting
  entries. The fix is atomic across the two exemplars it touches
  (LotConfigurations for Growth Stage, Building for Capacity/stats) — if
  either half can't be applied, neither is. CAM detection and fixing remain
  industrial-only (`I-D`/`I-M`/`I-HT`); Residential and Commercial lots
  always report `cam_status: not_applicable`, even though they're otherwise
  recognized by the scanner.
- Multi-lot package folders (`multi_lot_bundle`): the scanner now correlates
  each LotConfigurations exemplar to its own Building exemplar within a
  folder — by exact match when there's only one Building, or by matching
  Exemplar Names when there's more than one — instead of treating every
  multi-file folder as unfixable. A folder is still marked `multi_lot_bundle`
  (and left untouched) only when that correlation is genuinely ambiguous
  (more than one Building, no confident name match for a given LotConfig).
  When a folder holds a real multi-stage family or multiple footprint
  variants of one building, only the lot(s) at the folder's current-highest
  growth stage get bumped — lower stages are left completely alone, so no
  previously-reachable stage is lost.
- I-M's old-fashioned-vs-modern style split is never auto-decided (see the
  design spec's "Known limitation").
- `apply`'s patch-safety check can silently drop an approved finding: if
  the pre-write verification in `patch.py` detects that regenerating the
  lot's properties touched more than the intended Zone/Wealth/Purpose Types
  fields, that finding is skipped rather than written, with no warning
  printed. If an approved finding you expect doesn't show up in the
  resulting patch file, this check likely rejected it — this can happen if
  the underlying mod file changed between `scan` and `apply`. `apply`
  currently only prints `Wrote {out}` and does not report how many
  findings were actually included in the patch versus skipped.
- `scan` only looks inside folders whose name ends in `.sc4pac` (i.e.,
  packages installed via the sc4pac package manager). Manually-installed
  mods not organized this way are not currently scanned.
- `content_hash` is computed from parsed lot properties (purpose, capacity,
  growth_stage, zone_types, occupant_size), not from the lot's raw exemplar
  bytes — two different lots with identical stats and dimensions in
  different packages would be treated as the same content_hash and merge
  into one DB row. This is a known, accepted trade-off (see the comment in
  `scan_run.py` near `_content_hash` for the full rationale), not a bug.
