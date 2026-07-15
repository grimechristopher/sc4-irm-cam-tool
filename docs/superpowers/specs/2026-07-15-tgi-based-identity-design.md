# TGI-Based Lot Identity — Design

## Purpose

Replace the state database's identity scheme — currently a hash of a lot's
*diagnosed content* (purpose/capacity/growth_stage/zone_types/occupant_size)
— with the LotConfig exemplar's own TGI (Type/Group/Instance). TGI is the
actual, stable identifier SimCity 4 itself uses to address one specific
exemplar; content-hashing was always a workaround for not having it
available, and its absence is the root cause of two separate problems
already patched around this session:

- **Two genuinely different lots colliding** when their diagnosed content
  happens to match (the `bonfolk-hosiery` sibling-footprint collision fixed
  in an earlier task via a narrowly-scoped disambiguation hash).
- **One physical lot, installed twice under different packages, treated as
  unrelated** (the `spar-distribution-i-ht` situation) — even though both
  copies share the exact same TGI and only one is ever actually loaded by
  the game, content-hashing had no way to recognize that.

TGI-based identity resolves both at the root, and matches how the game
itself resolves "is this the same lot" (last-loaded-by-TGI wins) — the
override mechanism this whole tool is built on already depends on that fact.

## New identity

`lot_tgi` (new primary key): a string derived from
`(lot_config_group, lot_config_instance)`, e.g.
`f"{lot_config_group:08x}:{lot_config_instance:08x}"`. Every `LotRecord`
already carries these two fields (added when `scanner.py` was rewritten for
per-lot correlation) — no new scanning work is needed to obtain them.

The old content hash is kept, but demoted from identity to a plain
`content_fingerprint` column: still computed the same way
(purpose/capacity/growth_stage/zone_types/occupant_size), still used to
detect when a known lot's diagnosed content has changed — just no longer
what makes two rows "the same" or "different."

## Change detection and re-evaluation

On each scan, for a `LotRecord` with a given `lot_tgi`:

- **Unseen `lot_tgi`**: insert as a new row, `decision='pending'`, run
  `_evaluate_folder` reasoning as today.
- **Seen `lot_tgi`, `content_fingerprint` unchanged**: skip re-evaluation,
  refresh location/tiles/multi_lot_bundle fields only — same as today's
  "already seen" behavior.
- **Seen `lot_tgi`, `content_fingerprint` changed** (a mod update changed
  the lot's stats, or — notably — a correlation improvement like the
  same-file fix newly resolves a previously-unresolved lot, which changes
  its diagnosed purpose/capacity from `None` to real values): reset
  `decision` to `'pending'` and re-run evaluation. The previous decision no
  longer applies to content that's meaningfully different from what was
  actually reviewed — confirmed as the desired behavior over the session's
  discussion of this design.

## Migration of the existing database

Automatic, idempotent, on `StateStore` open — same pattern as the earlier
location-column migration, not a separate manual step. Detected by schema
shape (old `content_hash`-keyed table present, `lot_tgi` column absent).

Verified directly against the real, live database before finalizing this
design (not assumed):

- 241 of 16,316 rows have no recorded TGI at all (predate the
  location-tracking work added earlier this session) — dropped during
  migration. **Zero of these are `decision='approved'`.**
- 566 rows currently share a TGI with at least one other row (duplicate
  content-hash entries for what is, physically, one lot) — collapsed to one
  row per TGI. **None of the 20 currently-approved rows collide with
  another row**, so no approved decision is at risk in the migration as it
  stands today.
- Collapse rule, for the general case: prefer `approved` over `rejected`
  over `pending`; break remaining ties by most recent `last_scanned_at`.

## Non-goals

- Not attempting to resolve `building_group`/`building_instance` identity
  separately — a Building's correlation is treated as part of a LotConfig's
  own diagnosed content (folded into `content_fingerprint`), so a
  correlation improvement naturally triggers the "content changed" path
  above rather than needing its own mechanism.
- Not touching `patch.py`'s exemplar-lookup mechanism — it already operates
  on exact `(file, group, instance)` values pulled from a `LotFinding` row,
  which is unaffected by what the row's primary key is called.
- Not re-litigating the `spar-distribution-i-ht` duplicate-install question
  — this design confirms it was never actually a problem (same TGI, one
  active copy, the override mechanism already wins regardless of which
  physical file the game would have loaded natively).
