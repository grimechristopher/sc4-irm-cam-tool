# Same-File Building Correlation — Design

## Purpose

Extend `scanner.py`'s LotConfig-to-Building correlation with a new, higher-priority
check: if a LotConfig's own file also contains exactly one Building exemplar,
pair them immediately, before ever considering the rest of the package folder.

## Background

Real-world verification against a newly-added package
(`gascooker:industrial-compilation`) found that many SC4 lot packages use a
different packaging convention than mattb325's (which splits a Building and
its LotConfig into separate `.sc4desc`/`.sc4lot` files): a single `.SC4Lot`
file containing exactly two exemplars — one Building, one LotConfig — fully
self-contained, with no ambiguity about which building it uses.

`scan_folder`'s current correlation (`_correlate_building`) doesn't look at
this signal. It pools every Building and every LotConfig found anywhere in
the whole package folder before attempting to correlate, so a self-contained
file's own, already-unambiguous pairing gets buried among however many other
buildings happen to exist elsewhere in that folder — for
`gascooker:industrial-compilation` specifically, 24 buildings across 24 files
under `!CAM/` and `BSC/` subfolders, none of which are actually related to
each other. The existing longest-substring-name-match fallback correctly
refuses to guess in that situation (its documented, safe behavior), but it
means clean, self-contained files get flagged `multi_lot_bundle` unnecessarily.

## Fix

In `_correlate_building(lot_config, buildings)`, add a new first check: filter
`buildings` to those whose `.file` equals `lot_config.file`. If that filtered
list has exactly one entry, return it immediately — before the existing
`len(buildings) <= 1` / name-matching logic runs at all.

This requires no new data: `_BuildingCandidate` and `_LotConfigCandidate`
already carry `.file` (set in `_collect`). This is purely a reordering/
addition to `_correlate_building`'s existing logic.

Behavior for cases already working is unchanged:
- mattb325's split-file convention: a LotConfig's own file never contains a
  Building exemplar (Buildings and LotConfigs are always in separate files),
  so the new check's filtered list is always empty (not exactly one) and
  falls through to the existing logic unchanged.
- A file with one LotConfig and two-or-more Buildings: the new check's
  filtered list has 2+ entries (not exactly one), so it falls through to the
  existing logic rather than guessing among them.

## Testing

- New fixtures: two real files from `gascooker:industrial-compilation`
  (e.g. the `Flour Power Baker` and `Crankys Shaft Factory` pairs under
  `!CAM/`), each a single, real, self-contained `.SC4Lot` file.
- Unit test: a folder containing several of these self-contained files (no
  attempt to guess between them by name) all correlate correctly and
  `multi_lot_bundle` is `False` for all of them.
- Regression: existing scanner tests (mattb325 single-lot, bundle, and
  unresolved-correlation cases) must still pass unchanged.

## Non-goals

- Not investigating the `!CAM`/`BSC` duplicate-content question raised
  during design discussion — that's a separate, follow-up observation to
  make after re-scanning with this fix, not something this fix addresses.
- Not attempting any other new correlation heuristic beyond this one,
  additive, same-file check.
