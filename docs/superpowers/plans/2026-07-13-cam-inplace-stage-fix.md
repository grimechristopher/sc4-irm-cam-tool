# CAM In-Place Stage Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `apply` actually write a fix for CAM-candidate lots, by patching the existing lot's Growth Stage and Capacity Satisfied (and dependent stats) in place — the same same-instance-override mechanism already used for IRM fixes — instead of the originally-planned (and deferred) new-sibling-lot approach.

**Architecture:** Two small additions to `rules.py` (stage-selection math), one change to `scan_run.py` (populate `proposed_fix["growth_stage"]` for CAM candidates), and an extension to `patch.py` (apply a Growth Stage override to the LotConfigurations exemplar *and* a Capacity/stat override to the Building exemplar — two separate entries in the same output patch, since these properties live in different exemplars, confirmed during Task 4/5 of the original plan).

**Tech Stack:** Same as the existing repo — Python 3.11+, stdlib + pytest only.

**Spec:** `docs/superpowers/specs/2026-07-13-irm-cam-compat-tool-design.md` ("CAM stage fix" section, updated 2026-07-13)

---

## Before you start

Read `src/plugin_scanner/rules.py`, `src/plugin_scanner/scan_run.py`, and `src/plugin_scanner/patch.py` in full first — this plan modifies existing, tested code rather than building from scratch. The full test suite currently passes (77 tests); run `python3 -m pytest -v` from the repo root before starting to confirm a clean baseline.

Key fact from earlier design work, confirmed against the real `tests/fixtures/astra_zeneca_building.sc4desc` / `astra_zeneca_lot.sc4lot` fixtures: **Growth Stage (`0x27812837`) lives on the LotConfigurations exemplar** (inside `.SC4Lot`, alongside Zone Types), while **Capacity Satisfied and all the derived stats live on the Building exemplar** (inside `.SC4Desc`). A CAM stage fix therefore touches *two* exemplars, not one.

---

### Task 1: Stage-selection math in `rules.py`

**Files:**
- Modify: `src/plugin_scanner/rules.py`
- Test: `tests/test_rules.py`

- [ ] **Step 1: Write the failing tests**

These reproduce the exact Astra Zeneca numbers worked out during design: 16 tiles, I-HT, current capacity 292 → natural stage 3 (16×19.1≈306 is the closest match) → target stage 5 (3+2) → new capacity 16×42.1≈674.

```python
# append to tests/test_rules.py
from plugin_scanner.rules import natural_stage, cam_target_stage


def test_natural_stage_finds_closest_density_match():
    # Astra Zeneca: 16 tiles, I-HT, capacity 292. Ratios: stage3=19.1->306,
    # stage2=12.2->195, stage4=28.9->462. 306 is closest to 292.
    assert natural_stage("I-HT", tiles=16, capacity=292) == 3


def test_natural_stage_handles_capacity_below_stage_one():
    # Below the lowest ratio's implied capacity -> clamp to stage 1.
    assert natural_stage("I-HT", tiles=16, capacity=1) == 1


def test_natural_stage_handles_capacity_above_stage_nine():
    # Above the highest ratio's implied capacity -> clamp to stage 9.
    assert natural_stage("I-HT", tiles=16, capacity=100000) == 9


def test_cam_target_stage_adds_two_capped_at_nine():
    assert cam_target_stage(3) == 5
    assert cam_target_stage(8) == 9  # 8+2=10, capped at 9
    assert cam_target_stage(9) == 9


def test_cam_target_capacity_for_astra_zeneca():
    # Full pipeline: natural stage 3 -> target stage 5 -> new capacity.
    stage = cam_target_stage(natural_stage("I-HT", tiles=16, capacity=292))
    assert stage == 5
    ratio = STAGE_VS_DENSITY["I-HT"][stage - 1]
    assert round(16 * ratio) == 674
```

Add `from plugin_scanner.rules import STAGE_VS_DENSITY` to the existing imports at the top of `tests/test_rules.py` if it isn't already imported (check first — it's used elsewhere in that file already, per Task 8 of the original plan, so this is likely already present).

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_rules.py -v`
Expected: `ImportError: cannot import name 'natural_stage'`

- [ ] **Step 3: Implement**

Add to `src/plugin_scanner/rules.py`, after the existing `STAGE_VS_DENSITY` table and before `_PURPOSE_FACTORS` (or anywhere sensible in the file — keep it near `STAGE_VS_DENSITY` since it operates on that table directly):

```python
def natural_stage(purpose: str, tiles: int, capacity: int) -> int:
    """The stage (1-9) whose density ratio best matches this lot's own
    tiles/capacity -- i.e. which stage the lot's current capacity was
    probably intended for, even if its declared Growth Stage says
    otherwise. Used as the anchor point for CAM stage-fix targeting.
    """
    ratios = STAGE_VS_DENSITY[purpose]
    best_stage = 1
    best_diff = None
    for i, ratio in enumerate(ratios):
        stage = i + 1
        implied_capacity = tiles * ratio
        diff = abs(implied_capacity - capacity)
        if best_diff is None or diff < best_diff:
            best_diff = diff
            best_stage = stage
    return best_stage


def cam_target_stage(natural: int) -> int:
    """Target stage for an in-place CAM fix: two stages above the lot's
    natural fit (mirroring the CAM manual's own convention of a 3-stage-wide
    candidate range for a new lot, applied here toward CAM's comparatively
    under-populated higher stages), capped at 9 -- the top of
    STAGE_VS_DENSITY's verified range. See design spec's "CAM stage fix"
    section for the full rationale; this is a considered policy choice, not
    a documented standard.
    """
    return min(natural + 2, 9)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_rules.py -v`
Expected: all pass (5 new + existing)

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/rules.py tests/test_rules.py
git commit -m "feat: CAM in-place stage-fix targeting math (natural_stage, cam_target_stage)"
```

---

### Task 2: Wire the CAM fix into `scan_run.py`

**Files:**
- Modify: `src/plugin_scanner/scan_run.py`
- Test: `tests/test_scan_run.py`

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_scan_run.py
import json


def test_run_scan_populates_growth_stage_fix_for_cam_candidate(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)

    finding = store.pending()[0]
    assert finding.cam_status == "candidate"
    fix = json.loads(finding.proposed_fix)
    assert fix["growth_stage"] == 5  # natural stage 3 (16 tiles, I-HT, 292) + 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_scan_run.py -v`
Expected: `FAIL` — either `proposed_fix` is `None` (astra_zeneca fixture has no IRM violation, so today's `_evaluate` returns `proposed_fix=None` for it) or `KeyError: 'growth_stage'`.

- [ ] **Step 3: Implement**

In `src/plugin_scanner/scan_run.py`, import the two new functions and extend `_evaluate`:

```python
from .rules import cam_target_stage, irm_violation, natural_stage
```

Find the CAM-candidacy block inside `_evaluate` (currently just sets `cam_status`) and extend it to also populate `proposed_fix["growth_stage"]`:

```python
    if record.purpose in ("I-D", "I-M", "I-HT") and record.growth_stage is not None:
        if record.growth_stage <= _VANILLA_MAX_INDUSTRIAL_STAGE:
            cam_status = "candidate"
            if record.tiles and record.capacity is not None:
                stage = natural_stage(record.purpose, record.tiles, record.capacity)
                proposed_fix["growth_stage"] = cam_target_stage(stage)
        else:
            cam_status = "ok"
```

(`proposed_fix` is already a `dict` initialized earlier in `_evaluate` and returned as `(proposed_fix or None)` at the end — this just adds a second possible key alongside the existing `"zone_types"` one, so a lot needing both an IRM fix and a CAM fix gets both keys in one JSON blob.)

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_scan_run.py -v`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/scan_run.py tests/test_scan_run.py
git commit -m "feat: populate growth_stage in proposed_fix for CAM candidates"
```

---

### Task 3: Apply the CAM stage fix in `patch.py`

**Files:**
- Modify: `src/plugin_scanner/patch.py`
- Test: `tests/test_patch.py`

This is the substantive task. A `growth_stage` fix touches **two** exemplars: the LotConfigurations exemplar (Growth Stage) and the Building exemplar (Capacity Satisfied + the capacity-dependent stats from `rules.compute_derived_stats`). Both get their own same-instance override entry, both go through the existing safety-check pattern.

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_patch.py
from plugin_scanner.rules import compute_derived_stats


def test_build_patch_applies_cam_growth_stage_fix_to_both_exemplars():
    finding = LotFinding(
        content_hash="cam1",
        file_path=str(FIXTURE_LOT.parent),  # the fixtures folder contains both
        package_name="test:pkg", lot_name="Test", purpose_type="I-HT",
        tiles=16, current_stage=3, current_capacity=292, current_zone_types="9",
        irm_status="ok", cam_status="candidate",
        proposed_fix='{"growth_stage": 5}', decision="approved",
    )

    patch_bytes = build_patch([finding])
    entries = read_index(patch_bytes)

    # Expect two entries: the LotConfigurations override (Growth Stage) and
    # the Building override (Capacity Satisfied + derived stats), same
    # instances as the two real fixture files.
    assert len(entries) == 2

    lotconfig_entry = next(e for e in entries if e.instance == 0x3D5E601C)
    lotconfig_props = read_exemplar(patch_bytes, lotconfig_entry)
    assert lotconfig_props[0x27812837].values == [5]  # Growth Stage

    building_entry = next(e for e in entries if e.instance == 0x3EC1DB6A or e.instance != 0x3D5E601C)
    building_props = read_exemplar(patch_bytes, building_entry)
    expected_capacity = round(16 * 42.1)  # I-HT stage 5 ratio
    assert building_props[0x27812834].values == [0x4400, expected_capacity]

    # Recomputed stats should match rules.compute_derived_stats exactly for
    # the new capacity, using the ORIGINAL Occupant Size (unchanged model).
    stats = compute_derived_stats("I-HT", expected_capacity, 61.2313, 18.7903, 63.129)
    assert building_props[0x27812851].values[0] == stats["pollution_air"]
    assert building_props[0x27812854].values == [stats["power_consumed"]]
    assert building_props[0xC8ED2D84].values == [stats["water_consumed"]]
    assert building_props[0xE91A0B5F].values == [stats["building_value"]]
    # Geometry-only stats must be UNCHANGED (Occupant Size didn't change).
    assert building_props[0x8A1C3E72].values == [274]  # Worth, from the real fixture
    assert building_props[0x49BEDA31].values == [4]  # MaxFireStage, unchanged
```

Note: `FIXTURE_LOT.parent` is `tests/fixtures/` itself, which contains both `astra_zeneca_building.sc4desc` and `astra_zeneca_lot.sc4lot` — this test relies on `_find_building_exemplar`/`_find_lotconfig_exemplar` (Step 3 below) being able to search a folder for the right file, same as they already do for package folders in the real pipeline. If this fixture-folder approach turns out to be awkward given how the two `_find_*_exemplar` helpers are structured, adjust the test to lay out a proper `tmp_path` folder (copying both fixtures in, mirroring `test_scan_run.py`'s `_make_plugins_folder` pattern) instead — the point is exercising both real fixture files together, not the exact directory trick.

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_patch.py -v`
Expected: fails — today's `build_patch` only recognizes `"zone_types"` in `proposed_fix` and skips anything else, so `entries` will be empty (0, not 2).

- [ ] **Step 3: Implement**

In `src/plugin_scanner/patch.py`:

1. Add a `_find_building_exemplar` helper, mirroring `_find_lotconfig_exemplar` but searching for `PROP_PURPOSE` instead of `PROP_ZONE_TYPES`, and only within `.sc4desc` files (narrower than the scanner's four extensions — same documented simplification pattern `_find_lotconfig_exemplar` already uses for `.sc4lot`):

```python
def _find_building_exemplar(file_path: Path):
    data = Path(file_path).read_bytes() if Path(file_path).is_file() else None
    if data is None:
        for candidate in sorted(Path(file_path).rglob("*")):
            if candidate.suffix.lower() != ".sc4desc":
                continue
            data = candidate.read_bytes()
            break
    if data is None:
        return None, None, None
    for entry in read_index(data):
        if entry.type != EXEMPLAR_TYPE:
            continue
        props = read_exemplar(data, entry)
        if props and PROP_PURPOSE in props:
            return data, entry, props
    return None, None, None
```

2. Add the necessary imports at the top of `patch.py`:

```python
from .constants import (
    PROP_BUILDING_VALUE,
    PROP_CAPACITY_SATISFIED,
    PROP_GROWTH_STAGE,
    PROP_OCCUPANT_SIZE,
    PROP_POLLUTION_AT_CENTER,
    PROP_POWER_CONSUMED,
    PROP_PURPOSE,
    PROP_PURPOSE_TYPES,
    PROP_WATER_CONSUMED,
    PROP_WEALTH_TYPES,
    PROP_ZONE_TYPES,
)
from .rules import compute_derived_stats
```

(Merge with whatever's already imported from `.constants` rather than duplicating the import line.)

3. Restructure `build_patch`'s per-finding loop so it handles `zone_types` and `growth_stage` independently (a finding can have either, both, or neither -- the design allows an I-D lot to need both an IRM zone fix and a CAM stage fix at once):

```python
def build_patch(findings: list[LotFinding]) -> bytes:
    entries: list[tuple[int, int, int, bytes]] = []

    for finding in findings:
        if finding.decision != "approved" or not finding.proposed_fix:
            continue
        fix = json.loads(finding.proposed_fix)

        if "zone_types" in fix:
            _apply_zone_types_fix(finding, fix, entries)

        if "growth_stage" in fix:
            _apply_growth_stage_fix(finding, fix, entries)

    return write_dbpf(entries)


def _apply_zone_types_fix(finding: LotFinding, fix: dict, entries: list) -> None:
    _data, entry, props = _find_lotconfig_exemplar(Path(finding.file_path))
    if entry is None:
        return

    original_props = copy.deepcopy(props)
    new_zone_types = fix["zone_types"]
    touched_ids = {PROP_ZONE_TYPES}
    props[PROP_ZONE_TYPES] = Property(
        id=PROP_ZONE_TYPES, name="LotConfigPropertyZoneTypes",
        type="Uint8", values=new_zone_types, is_array=True,
    )
    if PROP_WEALTH_TYPES in props:
        props[PROP_WEALTH_TYPES].values = [props[PROP_WEALTH_TYPES].values[0]] * len(new_zone_types)
        touched_ids.add(PROP_WEALTH_TYPES)
    if PROP_PURPOSE_TYPES in props:
        props[PROP_PURPOSE_TYPES].values = [props[PROP_PURPOSE_TYPES].values[0]] * len(new_zone_types)
        touched_ids.add(PROP_PURPOSE_TYPES)

    _finalize_and_append(entry, props, original_props, touched_ids, entries)


def _apply_growth_stage_fix(finding: LotFinding, fix: dict, entries: list) -> None:
    target_stage = fix["growth_stage"]

    # 1. LotConfigurations exemplar: Growth Stage.
    _lot_data, lot_entry, lot_props = _find_lotconfig_exemplar(Path(finding.file_path))
    if lot_entry is not None:
        original_lot_props = copy.deepcopy(lot_props)
        lot_props[PROP_GROWTH_STAGE] = Property(
            id=PROP_GROWTH_STAGE, name="Growth Stage",
            type="Uint8", values=[target_stage], is_array=False,
        )
        _finalize_and_append(lot_entry, lot_props, original_lot_props, {PROP_GROWTH_STAGE}, entries)

    # 2. Building exemplar: Capacity Satisfied + capacity-dependent stats.
    _bldg_data, bldg_entry, bldg_props = _find_building_exemplar(Path(finding.file_path))
    if bldg_entry is None or PROP_OCCUPANT_SIZE not in bldg_props or PROP_CAPACITY_SATISFIED not in bldg_props:
        return

    original_bldg_props = copy.deepcopy(bldg_props)
    tiles = finding.tiles
    purpose = finding.purpose_type
    if tiles is None or purpose not in ("I-D", "I-M", "I-HT"):
        return

    from .rules import STAGE_VS_DENSITY
    ratio = STAGE_VS_DENSITY[purpose][target_stage - 1]
    new_capacity = round(tiles * ratio)

    width, height, depth = bldg_props[PROP_OCCUPANT_SIZE].values
    stats = compute_derived_stats(purpose, new_capacity, width, height, depth)

    demand_id = bldg_props[PROP_CAPACITY_SATISFIED].values[0]
    bldg_props[PROP_CAPACITY_SATISFIED] = Property(
        id=PROP_CAPACITY_SATISFIED, name="Capacity Satisfied",
        type="Uint32", values=[demand_id, new_capacity], is_array=True,
    )
    bldg_props[PROP_POLLUTION_AT_CENTER].values = [
        stats["pollution_air"], stats["pollution_water"], stats["pollution_garbage"], 0,
    ]
    bldg_props[PROP_POWER_CONSUMED] = Property(
        id=PROP_POWER_CONSUMED, name="Power Consumed",
        type="Uint32", values=[stats["power_consumed"]], is_array=False,
    )
    bldg_props[PROP_WATER_CONSUMED] = Property(
        id=PROP_WATER_CONSUMED, name="Water Consumed",
        type="Uint32", values=[stats["water_consumed"]], is_array=False,
    )
    bldg_props[PROP_BUILDING_VALUE] = Property(
        id=PROP_BUILDING_VALUE, name="Building value",
        type="Sint64", values=[stats["building_value"]], is_array=False,
    )
    touched_ids = {
        PROP_CAPACITY_SATISFIED, PROP_POLLUTION_AT_CENTER,
        PROP_POWER_CONSUMED, PROP_WATER_CONSUMED, PROP_BUILDING_VALUE,
    }
    _finalize_and_append(bldg_entry, bldg_props, original_bldg_props, touched_ids, entries)


def _finalize_and_append(entry, props: dict, original_props: dict, touched_ids: set, entries: list) -> None:
    for pid, prop in props.items():
        if prop.name is None:
            prop.name = f"Property_0x{pid:08x}"

    payload = serialize_text(props)
    reparsed = parse_text(payload)
    if not _verify_only_touched_properties_changed(original_props, reparsed, touched_ids):
        return
    entries.append((entry.type, entry.group, entry.instance, payload))
```

4. `import copy` and `from .dbpf.exemplar import parse_text` need to be present at the top of the file (check what's already imported — `parse_text` may already be imported for the existing safety check; `copy` may need adding).

5. Refactor the existing `_verify_only_touched_properties_changed` call site (currently inline in the old single-purpose `build_patch`) to be reusable as shown above -- it should already be a standalone function from the earlier safety-check task, just confirm its signature matches `(original_props, new_props, touched_ids)` as used here, and adjust the call sites above if the real signature differs slightly.

Read the current `patch.py` carefully before making these changes -- the exact current structure (from the original 16-task plan plus its fix rounds) may differ in small ways from what's shown here (e.g. exact variable names), and this step's code should be adapted to fit cleanly with what's actually there rather than applied as a blind literal replacement.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_patch.py -v`
Expected: all pass, including the original IRM-fix tests (must not regress -- `_apply_zone_types_fix` should behave identically to the old inline logic)

- [ ] **Step 5: Run the full suite**

Run: `python3 -m pytest -v`
Expected: all pass, no regressions anywhere

- [ ] **Step 6: Commit**

```bash
git add src/plugin_scanner/patch.py tests/test_patch.py
git commit -m "feat: apply CAM growth-stage fix in place across LotConfigurations + Building exemplars"
```

---

### Task 4: README update

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Update the "Scope of this version" section**

Replace the bullet that currently says CAM is "detection only" with an accurate description of the new behavior. Read the current README bullet first (it starts with "CAM growth-stage sibling generation: detection only..."), then replace it with something like:

```markdown
- CAM growth-stage fixing: implemented, as an **in-place** patch (same lot,
  new Growth Stage + recalculated capacity/stats) rather than adding a
  separate higher-stage sibling lot. This means a fixed lot's original,
  lower stage is no longer available -- a small city that could grow this
  building at its old stage no longer can, until the city reaches the new
  target stage's threshold. Target stage is computed per lot (see
  `docs/superpowers/specs/2026-07-13-irm-cam-compat-tool-design.md`'s "CAM
  stage fix" section for the exact policy and its rationale) -- it is a
  considered choice, not a documented CAM standard. CAM detection and
  fixing remain industrial-only (`I-D`/`I-M`/`I-HT`).
```

- [ ] **Step 2: Verify the change end-to-end**

Build a fake Plugins folder from the real fixtures (same pattern used throughout `tests/`), run `scan` → `report` (confirm the CAM candidate shows a `growth_stage` proposed fix) → `decide ... approved` → `apply`, and confirm the resulting patch file, when read back with `read_index`/`read_exemplar` (via a quick Python script, not a new pytest test -- this is a manual sanity check), has both the LotConfigurations Growth Stage and the Building Capacity Satisfied updated as expected.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: describe in-place CAM stage fix behavior"
```

---

## Self-review notes (for the implementer)

- **Spec coverage:** stage-selection math (Task 1), scan-time proposed_fix population (Task 2), and patch-time application across both affected exemplars (Task 3) together cover the full "CAM stage fix" section of the updated design spec. Task 4 brings docs in line.
- **Type/interface consistency:** `natural_stage`/`cam_target_stage` signatures match how they're called from both `scan_run.py` (Task 2) and implicitly reasoned about in `patch.py` (Task 3, which independently recomputes capacity via `STAGE_VS_DENSITY` rather than calling `natural_stage` again -- `patch.py` only needs the *target* stage, already decided at scan time and stored in `proposed_fix`, not the natural-stage detection logic).
- **No placeholders:** every step has concrete code. Task 3's implementation code is a reasoned draft, not verbatim-guaranteed-correct (unlike the original plan's Task 2-15, which were hand-verified against real fixture bytes during design) -- the implementer must actually run it against the real fixtures and adjust to match `patch.py`'s real current structure, per Task 3 Step 3's explicit note.
