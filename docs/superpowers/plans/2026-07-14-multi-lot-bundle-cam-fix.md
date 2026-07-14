# Multi-Lot Bundle CAM Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Correctly diagnose and fix CAM growth-stage gaps in package folders containing more than one lot (currently flagged `multi_lot_bundle=1` and left untouched), scoped to the 8 real mattb325 industrial buildings currently pending. IRM's own content stays untouched.

**Architecture:** Replace `scanner.py`'s single-accumulator-per-folder model with one LotRecord per LotConfig, correlated to its Building exemplar by exact-TGI when unambiguous or by longest-Exemplar-Name-substring-match when a folder holds more than one Building. `scan_run.py` gains a folder-wide fix algorithm (bump only the LotConfig(s) at a folder's current-highest stage, leave the rest untouched). `state.py` gains nullable location columns so `patch.py` can go straight to an exact file+TGI instead of searching a folder. `cli.py`'s `apply` additionally writes a JSON manifest of what's in the patch.

**Tech Stack:** Python 3.11+, stdlib only, pytest.

**Reference:** `docs/superpowers/specs/2026-07-14-multi-lot-bundle-cam-fix-design.md` — read this first for the *why* behind each policy below; this plan only restates *what* to build.

---

### Task 1: `LotConfigPropertySize` — a more accurate tiles source

**Files:**
- Modify: `src/plugin_scanner/constants.py`
- Modify: `src/plugin_scanner/scanner.py:36-43` (the `_tiles_from_occupant_size` area)
- Test: `tests/test_scanner.py`

The LotConfigurations exemplar carries its own explicit `[width_tiles, depth_tiles]`
property (`0x88EDC790`) — confirmed against the real Astra Zeneca fixture (`[4, 4]`,
matching the existing `tiles == 16` test) and against real bundle files where it
correctly distinguishes an 8x8 lot from a 5x5 lot sharing an identical-looking
Building exemplar. Prefer it over the existing Occupant-Size-divided-by-16 guess,
falling back to that guess only when the property is absent.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_scanner.py` (near the top, after imports):

```python
def test_tiles_from_lot_size_property_preferred_over_occupant_size_heuristic():
    from plugin_scanner.scanner import _tiles_from_lot_size

    folder_props = {}
    # Simulate a LotConfigurations exemplar's parsed properties directly --
    # this is a pure function test, no DBPF file needed.
    from plugin_scanner.dbpf.exemplar import Property
    from plugin_scanner.constants import PROP_LOT_SIZE

    props = {
        PROP_LOT_SIZE: Property(id=PROP_LOT_SIZE, name="LotConfigPropertySize", type="Uint8", values=[8, 8], is_array=True),
    }
    assert _tiles_from_lot_size(props) == 64


def test_tiles_from_lot_size_property_missing_returns_none():
    from plugin_scanner.scanner import _tiles_from_lot_size

    assert _tiles_from_lot_size({}) is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_scanner.py -k tiles_from_lot_size -v`
Expected: FAIL with `ImportError: cannot import name '_tiles_from_lot_size'` (and
`PROP_LOT_SIZE` doesn't exist yet either).

- [ ] **Step 3: Add the constant**

In `src/plugin_scanner/constants.py`, in the "LotConfigurations-exemplar properties"
section:

```python
# LotConfigurations-exemplar properties
PROP_ZONE_TYPES = 0x88EDC793
PROP_WEALTH_TYPES = 0x88EDC795
PROP_PURPOSE_TYPES = 0x88EDC796
PROP_LOT_SIZE = 0x88EDC790  # [width_tiles, depth_tiles] -- authoritative, not a heuristic
```

- [ ] **Step 4: Add `_tiles_from_lot_size` in scanner.py**

In `src/plugin_scanner/scanner.py`, add the import and the function right above
`_tiles_from_occupant_size`:

```python
from .constants import (
    PROP_CAPACITY_SATISFIED,
    PROP_GROWTH_STAGE,
    PROP_LOT_SIZE,
    PROP_OCCUPANT_SIZE,
    PROP_PURPOSE,
    PROP_ZONE_TYPES,
    PURPOSE_VALUE_TO_NAME,
)


def _tiles_from_lot_size(props: dict) -> int | None:
    """Authoritative lot footprint from LotConfigPropertySize, when present."""
    prop = props.get(PROP_LOT_SIZE)
    if prop is None or len(prop.values) < 2:
        return None
    return int(prop.values[0]) * int(prop.values[1])
```

(`_tiles_from_occupant_size` stays exactly as-is — it's still needed as the
fallback for LotConfigurations exemplars that lack `PROP_LOT_SIZE`.)

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_scanner.py -k tiles_from_lot_size -v`
Expected: PASS. Wiring this into `scan_folder` itself happens in Task 3 (which
rewrites `scan_folder` anyway) — this task only lands the helper and its tests.

- [ ] **Step 6: Commit**

```bash
git add src/plugin_scanner/constants.py src/plugin_scanner/scanner.py tests/test_scanner.py
git commit -m "feat: add LotConfigPropertySize as the authoritative tiles source"
```

---

### Task 2: Real bundle fixtures

**Files:**
- Create: `tests/fixtures/bundle_havoc_bio_8x8_lot.sc4lot`
- Create: `tests/fixtures/bundle_havoc_bio_5x5_lot.sc4lot`
- Create: `tests/fixtures/bundle_havoc_bio_8x8_building.sc4desc`
- Create: `tests/fixtures/bundle_havoc_bio_plain_building.sc4desc`
- Create: `tests/fixtures/bundle_bonfolk_3x4_lot.sc4lot`
- Create: `tests/fixtures/bundle_bonfolk_5x5_lot.sc4lot`
- Create: `tests/fixtures/bundle_bonfolk_building.sc4desc`
- Create: `tests/fixtures/bundle_maxs_8x8_lot.sc4lot`
- Create: `tests/fixtures/bundle_maxs_6x6_lot.sc4lot`
- Create: `tests/fixtures/bundle_maxs_building.sc4desc`
- Create: `tests/fixtures/bundle_baldersons_3x3_lot.sc4lot`
- Create: `tests/fixtures/bundle_baldersons_4x4_lot.sc4lot`
- Create: `tests/fixtures/bundle_baldersons_building.sc4desc`
- Create: `tests/fixtures/bundle_metalsmiths_orphan_building.sc4desc`

These are real files copied from the user's live Plugins folder (already
mechanically verified byte-for-byte against the game's own installed mods) —
this task is a copy, not new binary data.

- [ ] **Step 1: Copy the files**

```bash
cd /home/chris/Documents/sc4-irm-cam-tool
SRC="/home/chris/.local/share/Steam/steamapps/compatdata/24780/pfx/drive_c/users/steamuser/Documents/SimCity 4/Plugins/400-industrial"

cp "$SRC/mattb325.havoc-bioenhancements.yes-standard.2.0-1.sc4pac/IHT\$\$\$2_8x8_Mattb325_HavocBio(8x8)_5412b61d.SC4Lot" \
   tests/fixtures/bundle_havoc_bio_8x8_lot.sc4lot
cp "$SRC/mattb325.havoc-bioenhancements.yes-standard.2.0-1.sc4pac/IHT\$\$\$3_5x5_Mattb325_HavocBio_c3982ba3.SC4Lot" \
   tests/fixtures/bundle_havoc_bio_5x5_lot.sc4lot
cp "$SRC/mattb325.havoc-bioenhancements.yes-standard.2.0-1.sc4pac/Mattb325_HavocBio(8x8)-0x6534284a-0x3ec1db6a-0x7412b5fc.SC4Desc" \
   tests/fixtures/bundle_havoc_bio_8x8_building.sc4desc
cp "$SRC/mattb325.havoc-bioenhancements.yes-standard.2.0-1.sc4pac/Mattb325_HavocBio-0x6534284a-0x3ec1db6a-0xd4116d30.SC4Desc" \
   tests/fixtures/bundle_havoc_bio_plain_building.sc4desc

cp "$SRC/mattb325.bonfolk-hosiery.yes-standard.2.0-1.sc4pac/IM\$\$3_3x4_Mattb325 Bonfolk Hosiery_6ce725f9.SC4Lot" \
   tests/fixtures/bundle_bonfolk_3x4_lot.sc4lot
cp "$SRC/mattb325.bonfolk-hosiery.yes-standard.2.0-1.sc4pac/IM\$\$3_5x5_Mattb325 Bonfolk Hosiery_8ce69082.SC4Lot" \
   tests/fixtures/bundle_bonfolk_5x5_lot.sc4lot
cp "$SRC/mattb325.bonfolk-hosiery.yes-standard.2.0-1.sc4pac/Mattb325 Bonfolk Hosiery-0x6534284a-0x3ec1db6a-0x5d5fd9df.SC4Desc" \
   tests/fixtures/bundle_bonfolk_building.sc4desc

cp "$SRC/mattb325.maxs-microchips.yes-standard.2.0-1.sc4pac/IHT\$\$\$2_8x8_Mattb325_Maxs_Microchips_b471d509.SC4Lot" \
   tests/fixtures/bundle_maxs_8x8_lot.sc4lot
cp "$SRC/mattb325.maxs-microchips.yes-standard.2.0-1.sc4pac/IHT\$\$\$3_6x6_Mattb325_Maxs_Microchips_63f88b76.SC4Lot" \
   tests/fixtures/bundle_maxs_6x6_lot.sc4lot
cp "$SRC/mattb325.maxs-microchips.yes-standard.2.0-1.sc4pac/Mattb325_Maxs_Microchips-0x6534284a-0x3ec1db6a-0x9471d4de.SC4Desc" \
   tests/fixtures/bundle_maxs_building.sc4desc

cp "$SRC/mattb325.old-timber-warehouses.yes-standard.2.0-1.sc4pac/IM\$\$3_3x3_Mattb325_Baldersons_ee354f10.SC4Lot" \
   tests/fixtures/bundle_baldersons_3x3_lot.sc4lot
cp "$SRC/mattb325.old-timber-warehouses.yes-standard.2.0-1.sc4pac/IM\$\$2_4x4_Mattb325_Baldersons_1e354f21.SC4Lot" \
   tests/fixtures/bundle_baldersons_4x4_lot.sc4lot
cp "$SRC/mattb325.old-timber-warehouses.yes-standard.2.0-1.sc4pac/Mattb325_Baldersons-0x6534284a-0x13a0bd51-0x1e354ec7.SC4Desc" \
   tests/fixtures/bundle_baldersons_building.sc4desc
cp "$SRC/mattb325.old-timber-warehouses.yes-standard.2.0-1.sc4pac/Mattb325_Metalsmiths_sterling-0x6534284a-0x13a0bd51-0x1e35e9c4.SC4Desc" \
   tests/fixtures/bundle_metalsmiths_orphan_building.sc4desc

ls -la tests/fixtures/bundle_*
```

If any `cp` reports "No such file or directory", the exact package version
folder name may differ slightly (the `.yes-standard.2.0-1` suffix is a
sc4pac-generated version tag) — run
`find "$SRC" -maxdepth 1 -iname 'mattb325.<package>*'` first to get the exact
current folder name, then adjust the path.

- [ ] **Step 2: Verify each fixture parses correctly**

```bash
PYTHONPATH=src python3 -c "
from pathlib import Path
from plugin_scanner.dbpf.container import read_index, EXEMPLAR_TYPE
from plugin_scanner.dbpf.entry_reader import read_exemplar
import glob
for f in sorted(glob.glob('tests/fixtures/bundle_*')):
    data = Path(f).read_bytes()
    entries = [e for e in read_index(data) if e.type == EXEMPLAR_TYPE]
    assert entries, f'{f}: no exemplar entries found'
    for e in entries:
        props = read_exemplar(data, e)
        assert props, f'{f}: entry at {hex(e.instance)} has no properties'
    print(f, 'OK', [hex(e.instance) for e in entries])
"
```

Expected: every fixture prints `OK` with at least one instance hex value, no
assertion errors.

- [ ] **Step 3: Commit**

```bash
git add tests/fixtures/bundle_*
git commit -m "test: add real fixture files for multi-lot bundle scenarios"
```

---

### Task 3: Rewrite `scanner.py` for per-lot correlation

**Files:**
- Modify: `src/plugin_scanner/scanner.py` (full rewrite of the body, same file)
- Modify: `tests/test_scanner.py`
- Modify: `tests/test_scan_run.py:34-52` (one existing test's premise changes — see Step 5)

This is the core of the feature. `LotRecord` gains six fields recording exactly
where its LotConfig and (if correlated) its Building live. `scan_folder`
produces one `LotRecord` per LotConfigurations exemplar found in a folder,
instead of one accumulated record for the whole folder.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_scanner.py`:

```python
def test_scan_folder_single_building_multiple_lotconfigs_all_resolved(tmp_path):
    # bonfolk-hosiery: one Building, two LotConfig footprint variants at the
    # same stage. No ambiguity possible -- there's only one Building.
    folder = tmp_path / "mattb325.bonfolk-hosiery.sc4pac"
    folder.mkdir()
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "bundle_bonfolk_building.sc4desc").read_bytes())
    (folder / "lot_3x4.SC4Lot").write_bytes((FIXTURES / "bundle_bonfolk_3x4_lot.sc4lot").read_bytes())
    (folder / "lot_5x5.SC4Lot").write_bytes((FIXTURES / "bundle_bonfolk_5x5_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 2
    for r in records:
        assert r.multi_lot_bundle is False, "single Building means correlation is never ambiguous"
        assert r.purpose == "I-M"
        assert r.building_file is not None

    tiles = sorted(r.tiles for r in records)
    assert tiles == [12, 25]  # 3x4 and 5x5


def test_scan_folder_correlates_two_buildings_by_exemplar_name(tmp_path):
    # havoc-bioenhancements: two Buildings, each with its own dedicated
    # LotConfig. Must correlate the "(8x8)" pair together and the plain pair
    # together, not cross-wire them.
    folder = tmp_path / "mattb325.havoc-bioenhancements.sc4pac"
    folder.mkdir()
    (folder / "building_8x8.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_8x8_building.sc4desc").read_bytes())
    (folder / "building_plain.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_plain_building.sc4desc").read_bytes())
    (folder / "lot_8x8.SC4Lot").write_bytes((FIXTURES / "bundle_havoc_bio_8x8_lot.sc4lot").read_bytes())
    (folder / "lot_5x5.SC4Lot").write_bytes((FIXTURES / "bundle_havoc_bio_5x5_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 2
    by_tiles = {r.tiles: r for r in records}
    assert set(by_tiles) == {64, 25}  # 8x8 and 5x5

    eight_by_eight = by_tiles[64]
    assert eight_by_eight.growth_stage == 2
    assert eight_by_eight.capacity == 1120  # the (8x8) building's own capacity
    assert eight_by_eight.multi_lot_bundle is False

    five_by_five = by_tiles[25]
    assert five_by_five.growth_stage == 3
    assert five_by_five.capacity == 468  # the plain building's own capacity, NOT 1120
    assert five_by_five.multi_lot_bundle is False


def test_scan_folder_orphan_building_never_emitted(tmp_path):
    # old-timber-warehouses: two Buildings, but only "Baldersons" has any
    # LotConfig referencing it in this folder. "Metalsmiths_sterling" must
    # never appear in the output at all -- nothing points at it.
    folder = tmp_path / "mattb325.old-timber-warehouses.sc4pac"
    folder.mkdir()
    (folder / "baldersons.SC4Desc").write_bytes((FIXTURES / "bundle_baldersons_building.sc4desc").read_bytes())
    (folder / "metalsmiths.SC4Desc").write_bytes((FIXTURES / "bundle_metalsmiths_orphan_building.sc4desc").read_bytes())
    (folder / "lot_3x3.SC4Lot").write_bytes((FIXTURES / "bundle_baldersons_3x3_lot.sc4lot").read_bytes())
    (folder / "lot_4x4.SC4Lot").write_bytes((FIXTURES / "bundle_baldersons_4x4_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 2
    assert all(r.purpose is not None for r in records), "both lots correlate to Baldersons, not the orphan"
    tiles = sorted(r.tiles for r in records)
    assert tiles == [9, 16]  # 3x3 and 4x4


def test_scan_folder_unresolved_correlation_flagged_bundle(tmp_path):
    # Two Buildings whose names share no substring relationship with either
    # LotConfig's name -- correlation must refuse to guess.
    folder = tmp_path / "ambiguous.sc4pac"
    folder.mkdir()
    (folder / "building_a.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_8x8_building.sc4desc").read_bytes())
    (folder / "building_b.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_plain_building.sc4desc").read_bytes())
    # Neither building's exemplar name ("Mattb325_HavocBio(8x8)" / "Mattb325_HavocBio")
    # appears in this unrelated LotConfig's name.
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())

    records = scan_folder(folder)
    assert len(records) == 1
    assert records[0].multi_lot_bundle is True
    assert records[0].purpose is None
    assert records[0].building_file is None
```

Also add near the top of `tests/test_scanner.py`, alongside the existing
`FIXTURES` constant (no change needed there, it already points at
`tests/fixtures`).

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_scanner.py -v`
Expected: the four new tests FAIL (existing ones still pass) — `scan_folder`
still returns one accumulated record per folder, not one per LotConfig.

- [ ] **Step 3: Rewrite `scanner.py`**

Replace the entire contents of `src/plugin_scanner/scanner.py`:

```python
"""Walk a Plugins folder (or one package sub-folder) and extract one
LotRecord per LotConfigurations exemplar found within it, each correlated to
its own Building exemplar.

Correlation: if a folder has zero or one Building exemplar, every LotConfig
correlates to it trivially (there's only one possible answer). If a folder
has more than one Building, each LotConfig is matched to whichever Building's
Exemplar Name is the longest substring of the LotConfig's own Exemplar Name
(verified against real mattb325 packages, which name lot files after the
building they use). No confident match -- or a tie between equally-long
matches -- means `multi_lot_bundle=True` and no correlated Building, rather
than guessing.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .constants import (
    PROP_CAPACITY_SATISFIED,
    PROP_EXEMPLAR_NAME,
    PROP_GROWTH_STAGE,
    PROP_LOT_SIZE,
    PROP_OCCUPANT_SIZE,
    PROP_PURPOSE,
    PROP_ZONE_TYPES,
    PURPOSE_VALUE_TO_NAME,
)
from .dbpf.container import read_index
from .dbpf.entry_reader import read_exemplar

_DBPF_EXTENSIONS = {".sc4desc", ".sc4lot", ".sc4model", ".dat"}


@dataclass
class LotRecord:
    folder: Path
    purpose: str | None
    capacity: int | None
    growth_stage: int | None
    zone_types: set[int] | None
    occupant_size: tuple[float, float, float] | None
    tiles: int | None
    multi_lot_bundle: bool
    lot_config_file: Path
    lot_config_group: int
    lot_config_instance: int
    building_file: Path | None
    building_group: int | None
    building_instance: int | None


@dataclass
class _BuildingCandidate:
    file: Path
    group: int
    instance: int
    name: str | None
    purpose: str | None
    capacity: int | None
    occupant_size: tuple[float, float, float] | None


@dataclass
class _LotConfigCandidate:
    file: Path
    group: int
    instance: int
    name: str | None
    zone_types: set[int]
    growth_stage: int | None
    tiles: int | None


def _tiles_from_lot_size(props: dict) -> int | None:
    """Authoritative lot footprint from LotConfigPropertySize, when present."""
    prop = props.get(PROP_LOT_SIZE)
    if prop is None or len(prop.values) < 2:
        return None
    return int(prop.values[0]) * int(prop.values[1])


def _tiles_from_occupant_size(width: float, depth: float) -> int:
    """Fallback lot-footprint estimate from a Building's physical dimensions,
    used only when LotConfigPropertySize is absent. Rounds each dimension to
    the nearest 16m tile and multiplies -- a heuristic, not real footprint
    data, and known to misestimate when a LotConfig shares an
    identically-sized Building with a differently-shaped sibling.
    """
    return round(width / 16) * round(depth / 16)


def _collect(folder: Path) -> tuple[list[_BuildingCandidate], list[_LotConfigCandidate]]:
    buildings: list[_BuildingCandidate] = []
    lot_configs: list[_LotConfigCandidate] = []

    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in _DBPF_EXTENSIONS:
            continue
        try:
            data = path.read_bytes()
            entries = read_index(data)
        except (ValueError, IndexError, OSError):
            continue
        for entry in entries:
            try:
                props = read_exemplar(data, entry)
                if not props:
                    continue

                name_prop = props.get(PROP_EXEMPLAR_NAME)
                name = name_prop.values[0] if name_prop else None

                if PROP_PURPOSE in props:
                    purpose_value = props[PROP_PURPOSE].values[0]
                    capacity = props[PROP_CAPACITY_SATISFIED].values[1]
                    w, h, d = props[PROP_OCCUPANT_SIZE].values
                    buildings.append(_BuildingCandidate(
                        file=path, group=entry.group, instance=entry.instance,
                        name=name, purpose=PURPOSE_VALUE_TO_NAME.get(purpose_value),
                        capacity=capacity, occupant_size=(w, h, d),
                    ))
                if PROP_ZONE_TYPES in props:
                    zone_types = set(props[PROP_ZONE_TYPES].values)
                    growth_stage = (
                        props[PROP_GROWTH_STAGE].values[0] if PROP_GROWTH_STAGE in props else None
                    )
                    lot_configs.append(_LotConfigCandidate(
                        file=path, group=entry.group, instance=entry.instance,
                        name=name, zone_types=zone_types, growth_stage=growth_stage,
                        tiles=_tiles_from_lot_size(props),
                    ))
            except (ValueError, KeyError, IndexError):
                continue

    return buildings, lot_configs


def _correlate_building(
    lot_config: _LotConfigCandidate, buildings: list[_BuildingCandidate]
) -> _BuildingCandidate | None:
    if len(buildings) <= 1:
        return buildings[0] if buildings else None
    if lot_config.name is None:
        return None
    matches = [b for b in buildings if b.name and b.name in lot_config.name]
    if not matches:
        return None
    best_len = max(len(b.name) for b in matches)
    best = [b for b in matches if len(b.name) == best_len]
    return best[0] if len(best) == 1 else None


def scan_folder(folder: Path) -> list[LotRecord]:
    buildings, lot_configs = _collect(folder)

    records: list[LotRecord] = []
    for lc in lot_configs:
        building = _correlate_building(lc, buildings)
        unresolved = len(buildings) > 1 and building is None

        tiles = lc.tiles
        if tiles is None and building and building.occupant_size:
            tiles = _tiles_from_occupant_size(building.occupant_size[0], building.occupant_size[2])

        records.append(LotRecord(
            folder=folder,
            purpose=building.purpose if building else None,
            capacity=building.capacity if building else None,
            growth_stage=lc.growth_stage,
            zone_types=lc.zone_types,
            occupant_size=building.occupant_size if building else None,
            tiles=tiles,
            multi_lot_bundle=unresolved,
            lot_config_file=lc.file,
            lot_config_group=lc.group,
            lot_config_instance=lc.instance,
            building_file=building.file if building else None,
            building_group=building.group if building else None,
            building_instance=building.instance if building else None,
        ))
    return records
```

Note what's intentionally different from the old implementation:
- A folder with Buildings but zero LotConfigs (pure prop packs, seen in the
  real Plugins folder as `bsc:mega-props-*` etc.) now produces `[]` instead of
  one weird, always-`not_applicable` accumulated record. Those rows were
  always inert noise; this is a welcome side effect, not a regression.
- `PROP_EXEMPLAR_NAME` is already defined in `constants.py` (`0x00000020`) --
  no new constant needed for it.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_scanner.py -v`
Expected: all tests PASS, including the pre-existing Astra Zeneca ones
(single Building, single LotConfig — correlation is trivial, output identical
to before, `tiles == 16` still holds via `_tiles_from_lot_size` now instead of
the occupant-size heuristic, same numeric result).

- [ ] **Step 5: Update the one existing test whose premise changed**

`tests/test_scan_run.py`'s `test_run_scan_threads_multi_lot_bundle_true_into_finding`
built its "bundle" scenario as one Building + two *identical copies* of the
same LotConfig file. Under the new correlation rules that's no longer
ambiguous at all — there's only one Building in the folder, so both copies
correlate to it trivially (this is exactly Task 3's whole point: most
"multiple files in a folder" cases are not actually ambiguous). Replace it
with a scenario that's still genuinely unresolved under the new rules — two
unrelated Buildings, neither name-correlated to the LotConfig:

```python
def test_run_scan_threads_multi_lot_bundle_true_into_finding(tmp_path):
    # Two Buildings whose names share no relationship with the LotConfig's
    # name -- correlation must refuse to guess, and that unresolved status
    # must propagate into the persisted LotFinding.
    plugins = tmp_path / "Plugins" / "400-industrial"
    folder = plugins / "some-bundle.sc4pac"
    folder.mkdir(parents=True)
    (folder / "building_a.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_8x8_building.sc4desc").read_bytes())
    (folder / "building_b.SC4Desc").write_bytes((FIXTURES / "bundle_havoc_bio_plain_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    plugins_root = plugins.parent
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)

    pending = store.pending()
    assert len(pending) == 1
    assert pending[0].multi_lot_bundle == 1
```

This also requires adding `FIXTURES = Path(__file__).parent / "fixtures"` to
the top of `tests/test_scan_run.py` if not already present (check first —
it currently is not, since the file only references fixtures via the
`_make_plugins_folder` helper's inline `Path(__file__).parent / "fixtures"`
expression; either reuse that pattern or add the constant, matching whichever
already exists in the file at the time you make this edit).

- [ ] **Step 6: Run the full test suite**

Run: `pytest -v`
Expected: all tests PASS (the updated test included).

- [ ] **Step 7: Commit**

```bash
git add src/plugin_scanner/scanner.py tests/test_scanner.py tests/test_scan_run.py
git commit -m "feat: correlate each LotConfig to its own Building exemplar instead of accumulating per folder"
```

---

### Task 4: `state.py` — location columns and migration

**Files:**
- Modify: `src/plugin_scanner/state.py`
- Test: `tests/test_state.py`

**Files:**

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_state.py`:

```python
def test_migration_adds_new_columns_to_pre_existing_db(tmp_path):
    # A database created by an older version of this tool (no location
    # columns) must not break when opened by the new code -- the columns
    # get added in place, existing rows keep their data.
    import sqlite3

    db_path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE lots (
            content_hash TEXT PRIMARY KEY,
            file_path TEXT NOT NULL,
            package_name TEXT,
            lot_name TEXT,
            purpose_type TEXT,
            tiles INTEGER,
            current_stage INTEGER,
            current_capacity INTEGER,
            current_zone_types TEXT,
            irm_status TEXT,
            cam_status TEXT,
            proposed_fix TEXT,
            multi_lot_bundle INTEGER NOT NULL DEFAULT 0,
            decision TEXT NOT NULL DEFAULT 'pending',
            first_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
            last_scanned_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    conn.execute(
        "INSERT INTO lots (content_hash, file_path, decision) VALUES ('old1', '/some/path', 'approved')"
    )
    conn.commit()
    conn.close()

    store = StateStore(db_path)  # must not raise
    approved = store.approved()
    assert len(approved) == 1
    assert approved[0].content_hash == "old1"
    assert approved[0].lot_config_file is None  # new column, no data yet, but present


def test_upsert_refreshes_location_fields_on_rescan_without_touching_decision():
    store = StateStore(Path(":memory:"))
    finding_v1 = LotFinding(
        content_hash="h1", file_path="/a", package_name=None, lot_name=None,
        purpose_type="I-HT", tiles=16, current_stage=3, current_capacity=292,
        current_zone_types="9", irm_status="ok", cam_status="candidate",
        proposed_fix='{"growth_stage": 4}',
        lot_config_file="/a/lot.SC4Lot", lot_config_group=1, lot_config_instance=2,
        building_file="/a/building.SC4Desc", building_group=3, building_instance=4,
    )
    store.upsert(finding_v1)
    store.decide("h1", "approved")

    # Re-scan: same hash, but the package got reinstalled at a new path, so
    # every location field is different this time. irm/cam/proposed_fix are
    # passed as None, matching how scan_run.py calls upsert for an
    # already-seen hash (never re-reasons about an already-decided finding).
    finding_v2 = LotFinding(
        content_hash="h1", file_path="/b", package_name=None, lot_name=None,
        purpose_type="I-HT", tiles=16, current_stage=3, current_capacity=292,
        current_zone_types="9", irm_status=None, cam_status=None, proposed_fix=None,
        lot_config_file="/b/lot.SC4Lot", lot_config_group=1, lot_config_instance=2,
        building_file="/b/building.SC4Desc", building_group=3, building_instance=4,
    )
    store.upsert(finding_v2)

    rows = store._query("content_hash = 'h1'")
    assert len(rows) == 1
    row = rows[0]
    assert row.lot_config_file == "/b/lot.SC4Lot"  # refreshed
    assert row.decision == "approved"  # untouched
    assert row.cam_status == "candidate"  # untouched, NOT nulled out by the None passed above
    assert row.proposed_fix == '{"growth_stage": 4}'  # untouched
```

Note this test constructs `LotFinding` with `Path(":memory:")` for an
in-memory SQLite DB — check `StateStore.__init__`'s signature accepts a
`Path`; `Path(":memory:")` stringifies correctly for `sqlite3.connect`, this
is an existing, safe pattern for isolated DB tests.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_state.py -v`
Expected: FAIL — `LotFinding` doesn't accept `lot_config_file` etc. yet.

- [ ] **Step 3: Update `state.py`**

In `src/plugin_scanner/state.py`, update `_SCHEMA`:

```python
_SCHEMA = """
CREATE TABLE IF NOT EXISTS lots (
    content_hash TEXT PRIMARY KEY,
    file_path TEXT NOT NULL,
    package_name TEXT,
    lot_name TEXT,
    purpose_type TEXT,
    tiles INTEGER,
    current_stage INTEGER,
    current_capacity INTEGER,
    current_zone_types TEXT,
    irm_status TEXT,
    cam_status TEXT,
    proposed_fix TEXT,
    multi_lot_bundle INTEGER NOT NULL DEFAULT 0,
    lot_config_file TEXT,
    lot_config_group INTEGER,
    lot_config_instance INTEGER,
    building_file TEXT,
    building_group INTEGER,
    building_instance INTEGER,
    decision TEXT NOT NULL DEFAULT 'pending',
    first_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_scanned_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

_MIGRATION_COLUMNS = [
    ("lot_config_file", "TEXT"),
    ("lot_config_group", "INTEGER"),
    ("lot_config_instance", "INTEGER"),
    ("building_file", "TEXT"),
    ("building_group", "INTEGER"),
    ("building_instance", "INTEGER"),
]
```

Update `LotFinding`:

```python
@dataclass
class LotFinding:
    content_hash: str
    file_path: str
    package_name: str | None
    lot_name: str | None
    purpose_type: str | None
    tiles: int | None
    current_stage: int | None
    current_capacity: int | None
    current_zone_types: str | None
    irm_status: str | None
    cam_status: str | None
    proposed_fix: str | None
    decision: str = "pending"
    multi_lot_bundle: int = 0
    lot_config_file: str | None = None
    lot_config_group: int | None = None
    lot_config_instance: int | None = None
    building_file: str | None = None
    building_group: int | None = None
    building_instance: int | None = None
```

Update `StateStore.__init__` to migrate an already-existing database (a
`CREATE TABLE IF NOT EXISTS` alone does nothing to a table that already
exists from before this change):

```python
class StateStore:
    def __init__(self, db_path: Path):
        self._conn = sqlite3.connect(db_path)
        self._conn.execute(_SCHEMA)
        for name, col_type in _MIGRATION_COLUMNS:
            try:
                self._conn.execute(f"ALTER TABLE lots ADD COLUMN {name} {col_type}")
            except sqlite3.OperationalError:
                pass  # column already exists -- fine on a fresh or already-migrated DB
        self._conn.commit()
```

Update `upsert`'s `ON CONFLICT` clause to refresh the new location fields
(and `tiles`/`multi_lot_bundle`, which also need refreshing on every re-scan
per the design doc) on every re-scan, while continuing to leave
`irm_status`/`cam_status`/`proposed_fix`/`decision` alone (those stay
whatever a human already decided):

```python
    def upsert(self, finding: LotFinding) -> None:
        placeholders = ", ".join(f":{c}" for c in _COLUMNS)
        columns = ", ".join(_COLUMNS)
        self._conn.execute(
            f"""
            INSERT INTO lots ({columns}) VALUES ({placeholders})
            ON CONFLICT(content_hash) DO UPDATE SET
                file_path = excluded.file_path,
                package_name = excluded.package_name,
                tiles = excluded.tiles,
                multi_lot_bundle = excluded.multi_lot_bundle,
                lot_config_file = excluded.lot_config_file,
                lot_config_group = excluded.lot_config_group,
                lot_config_instance = excluded.lot_config_instance,
                building_file = excluded.building_file,
                building_group = excluded.building_group,
                building_instance = excluded.building_instance,
                last_scanned_at = datetime('now')
            """,
            {c: getattr(finding, c) for c in _COLUMNS},
        )
        self._conn.commit()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_state.py -v`
Expected: PASS.

- [ ] **Step 5: Run the full test suite**

Run: `pytest -v`
Expected: all PASS — check in particular any existing `test_state.py` test
that constructs a `LotFinding` positionally rather than by keyword (unlikely
given the codebase's style, but confirm) still works, since the new fields
were added with defaults at the end.

- [ ] **Step 6: Commit**

```bash
git add src/plugin_scanner/state.py tests/test_state.py
git commit -m "feat: add exemplar location columns to state.py, with migration for existing databases"
```

---

### Task 5: `scan_run.py` — folder-wide fix algorithm

**Files:**
- Modify: `src/plugin_scanner/scan_run.py`
- Modify: `tests/test_scan_run.py`

This replaces the per-record `_evaluate` with a folder-wide `_evaluate_folder`
implementing the corrected algorithm from the design doc: find the folder's
current-highest growth stage among eligible LotConfigs, bump only the ones
sitting at that stage, leave everything else untouched, and recompute a
shared Building's capacity from the largest footprint among only its own
bumped siblings.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_scan_run.py`:

```python
def test_evaluate_folder_bumps_same_stage_siblings_together():
    # bonfolk-hosiery-shaped scenario: one Building, two LotConfigs at the
    # same current stage (3) with different footprints (12 and 25 tiles).
    # Both must be bumped together; capacity comes from the LARGER sibling.
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    building = ("/pkg/building.SC4Desc", 0x1, 0x2)
    small = LotRecord(
        folder=Path("/pkg"), purpose="I-M", capacity=400, growth_stage=3,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=12,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/small.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=Path(building[0]), building_group=building[1], building_instance=building[2],
    )
    large = LotRecord(
        folder=Path("/pkg"), purpose="I-M", capacity=400, growth_stage=3,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=25,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/large.SC4Lot"), lot_config_group=0x20, lot_config_instance=0x21,
        building_file=Path(building[0]), building_group=building[1], building_instance=building[2],
    )

    results = _evaluate_folder([small, large])
    assert len(results) == 2
    for (irm_status, cam_status, proposed_fix) in results:
        assert cam_status == "candidate"
        assert proposed_fix["growth_stage"] == 4  # natural_stage from 25 tiles + 1

    # Both siblings get the SAME target stage, computed from the larger one.
    from plugin_scanner.rules import natural_stage, cam_target_stage
    expected_stage = cam_target_stage(natural_stage("I-M", 25, 400))
    assert results[0][2]["growth_stage"] == expected_stage
    assert results[1][2]["growth_stage"] == expected_stage


def test_evaluate_folder_leaves_lower_stage_sibling_untouched():
    # maxs-microchips-shaped scenario: one Building shared by a stage-2
    # LotConfig and a stage-3 LotConfig. Only the stage-3 one should be
    # touched; the stage-2 one must come back with cam_status "ok" and no
    # proposed_fix, even though it shares a Building with the one that IS
    # being bumped.
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    building = ("/pkg/building.SC4Desc", 0x1, 0x2)
    stage2 = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=780, growth_stage=2,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=64,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/s2.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=Path(building[0]), building_group=building[1], building_instance=building[2],
    )
    stage3 = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=780, growth_stage=3,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=36,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/s3.SC4Lot"), lot_config_group=0x20, lot_config_instance=0x21,
        building_file=Path(building[0]), building_group=building[1], building_instance=building[2],
    )

    results = _evaluate_folder([stage2, stage3])
    stage2_result, stage3_result = results

    assert stage2_result[1] == "ok"
    assert stage2_result[2] is None

    assert stage3_result[1] == "candidate"
    assert stage3_result[2]["growth_stage"] is not None


def test_evaluate_folder_two_building_family_only_touches_top():
    # havoc-bioenhancements-shaped scenario: two DIFFERENT Buildings, one per
    # stage. Only the top-stage pair gets touched.
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    stage2 = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=1120, growth_stage=2,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=64,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/s2.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=Path("/pkg/b1.SC4Desc"), building_group=0x30, building_instance=0x31,
    )
    stage3 = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=468, growth_stage=3,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=25,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/s3.SC4Lot"), lot_config_group=0x20, lot_config_instance=0x21,
        building_file=Path("/pkg/b2.SC4Desc"), building_group=0x40, building_instance=0x41,
    )

    results = _evaluate_folder([stage2, stage3])
    stage2_result, stage3_result = results

    assert stage2_result[1] == "ok"
    assert stage2_result[2] is None
    assert stage3_result[1] == "candidate"
    assert stage3_result[2]["growth_stage"] is not None


def test_evaluate_folder_unresolved_record_is_not_applicable():
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    unresolved = LotRecord(
        folder=Path("/pkg"), purpose=None, capacity=None, growth_stage=3,
        zone_types={9}, occupant_size=None, tiles=None, multi_lot_bundle=True,
        lot_config_file=Path("/pkg/l.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=None, building_group=None, building_instance=None,
    )
    irm_status, cam_status, proposed_fix = _evaluate_folder([unresolved])[0]
    assert cam_status == "not_applicable"
    assert proposed_fix is None


def test_evaluate_folder_already_camified_family_stays_ok():
    # A family whose top stage is already above the vanilla cap (>3) must not
    # get bumped again on a re-scan -- no ping-ponging.
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    already_fixed = LotRecord(
        folder=Path("/pkg"), purpose="I-HT", capacity=1500, growth_stage=4,
        zone_types={9}, occupant_size=(10.0, 10.0, 10.0), tiles=64,
        multi_lot_bundle=False,
        lot_config_file=Path("/pkg/l.SC4Lot"), lot_config_group=0x10, lot_config_instance=0x11,
        building_file=Path("/pkg/b.SC4Desc"), building_group=0x30, building_instance=0x31,
    )
    irm_status, cam_status, proposed_fix = _evaluate_folder([already_fixed])[0]
    assert cam_status == "ok"
    assert proposed_fix is None
```

Also add `test_run_scan_populates_growth_stage_fix_for_cam_candidate` and
`test_run_scan_populates_pending_findings`'s existing assertions must still
pass unchanged (single-lot folder — `_evaluate_folder` with one record
reduces to exactly the old single-record behavior).

Remove the old standalone `_evaluate` tests
(`test_evaluate_marks_ploppable_lot_not_applicable_for_irm_and_cam`,
`test_evaluate_marks_im_ploppable_lot_not_applicable_for_cam`) — replace them
with folder-wide equivalents:

```python
def test_evaluate_folder_marks_ploppable_lot_not_applicable_for_irm_and_cam():
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    record = LotRecord(
        folder=Path("/fake"), purpose="I-HT", capacity=100,
        growth_stage=255, zone_types={15}, occupant_size=(10.0, 10.0, 10.0),
        tiles=1, multi_lot_bundle=False,
        lot_config_file=Path("/fake/l.SC4Lot"), lot_config_group=0x1, lot_config_instance=0x2,
        building_file=Path("/fake/b.SC4Desc"), building_group=0x3, building_instance=0x4,
    )
    irm_status, cam_status, proposed_fix = _evaluate_folder([record])[0]
    assert irm_status == "not_applicable"
    assert cam_status == "not_applicable"
    assert proposed_fix is None


def test_evaluate_folder_marks_im_ploppable_lot_not_applicable_for_cam():
    from plugin_scanner.scan_run import _evaluate_folder
    from plugin_scanner.scanner import LotRecord

    record = LotRecord(
        folder=Path("/fake"), purpose="I-M", capacity=100,
        growth_stage=1, zone_types={15}, occupant_size=(10.0, 10.0, 10.0),
        tiles=1, multi_lot_bundle=False,
        lot_config_file=Path("/fake/l.SC4Lot"), lot_config_group=0x1, lot_config_instance=0x2,
        building_file=Path("/fake/b.SC4Desc"), building_group=0x3, building_instance=0x4,
    )
    irm_status, cam_status, proposed_fix = _evaluate_folder([record])[0]
    assert cam_status == "not_applicable"
    assert proposed_fix is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_scan_run.py -v`
Expected: FAIL — `_evaluate_folder` doesn't exist yet.

- [ ] **Step 3: Rewrite `scan_run.py`**

Replace `src/plugin_scanner/scan_run.py` entirely:

```python
"""Orchestrates one scan pass: walk Plugins, hash each found lot, and upsert
new/changed findings into the state store (unchanged hashes are skipped)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .rules import cam_target_stage, irm_violation, is_growable_industrial_zone, natural_stage
from .scanner import LotRecord, scan_folder
from .sc4pac_meta import PackageIndex
from .state import LotFinding, StateStore

_VANILLA_MAX_INDUSTRIAL_STAGE = 3


# NOTE: hashes derived content properties, not the raw exemplar TGI + bytes.
# This is a known trade-off: two genuinely different lots with identical
# stats in different folders would collide. A full fix would need
# scanner.py's LotRecord to carry TGI/raw exemplar bytes; deferred for now.
def _content_hash(record: LotRecord) -> str:
    payload = json.dumps(
        {
            "purpose": record.purpose,
            "capacity": record.capacity,
            "growth_stage": record.growth_stage,
            "zone_types": sorted(record.zone_types) if record.zone_types else None,
            "occupant_size": record.occupant_size,
        },
        sort_keys=True,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def _building_key(record: LotRecord) -> tuple:
    return (record.building_file, record.building_group, record.building_instance)


def _is_cam_eligible(record: LotRecord) -> bool:
    return (
        record.purpose in ("I-D", "I-M", "I-HT")
        and record.growth_stage is not None
        and is_growable_industrial_zone(record.zone_types)
        and not record.multi_lot_bundle
    )


def _evaluate_folder(records: list[LotRecord]) -> list[tuple[str, str, dict | None]]:
    """Folder-wide CAM fix decision: find the folder's current-highest growth
    stage among eligible LotConfigs, bump only the ones sitting at that
    stage, leave every other LotConfig untouched -- even one sharing a
    Building with a record that IS being bumped. See the design doc's "Fix
    algorithm" section for the full reasoning, including why grouping by
    Building first (an earlier, incorrect draft) would have wrongly dragged
    a lower-stage sibling up with its bumped group-mate.
    """
    eligible = [r for r in records if _is_cam_eligible(r)]
    top_stage = max((r.growth_stage for r in eligible), default=None)
    can_extend = top_stage is not None and top_stage <= _VANILLA_MAX_INDUSTRIAL_STAGE

    # For each Building that has at least one record being bumped, the
    # largest tiles among only ITS bumped siblings -- the reference used to
    # recompute that Building's one shared Capacity Satisfied value.
    bumped_reference_tiles: dict[tuple, int] = {}
    if can_extend:
        for r in eligible:
            if r.growth_stage == top_stage and r.tiles:
                key = _building_key(r)
                bumped_reference_tiles[key] = max(bumped_reference_tiles.get(key, 0), r.tiles)

    results: list[tuple[str, str, dict | None]] = []
    for record in records:
        irm_status = "not_applicable"
        cam_status = "not_applicable"
        proposed_fix: dict = {}

        if record.purpose in ("I-D", "I-HT") and is_growable_industrial_zone(record.zone_types):
            if irm_violation(record.purpose, record.zone_types):
                irm_status = "violation"
                required = {"I-D": 8, "I-HT": 9}[record.purpose]
                proposed_fix["zone_types"] = [required]
            else:
                irm_status = "ok"

        if _is_cam_eligible(record):
            if can_extend and record.growth_stage == top_stage:
                cam_status = "candidate"
                key = _building_key(record)
                reference_tiles = bumped_reference_tiles.get(key, record.tiles)
                if reference_tiles and record.capacity is not None:
                    stage = natural_stage(record.purpose, reference_tiles, record.capacity)
                    proposed_fix["growth_stage"] = cam_target_stage(stage)
            else:
                cam_status = "ok"

        results.append((irm_status, cam_status, proposed_fix or None))

    return results


def run_scan(plugins_root: Path, store: StateStore, package_index: PackageIndex | None) -> None:
    for folder in sorted(plugins_root.rglob("*.sc4pac")):
        if not folder.is_dir():
            continue
        records = scan_folder(folder)
        if not records:
            continue

        evaluations = _evaluate_folder(records)
        package_name = package_index.package_for_path(str(folder)) if package_index else None

        for record, (irm_status, cam_status, proposed_fix) in zip(records, evaluations):
            content_hash = _content_hash(record)
            zone_types_str = ",".join(map(str, sorted(record.zone_types))) if record.zone_types else None
            already_seen = store.has_seen(content_hash)

            store.upsert(
                LotFinding(
                    content_hash=content_hash,
                    file_path=str(record.folder),
                    package_name=package_name,
                    lot_name=None,
                    purpose_type=record.purpose,
                    tiles=record.tiles,
                    current_stage=record.growth_stage,
                    current_capacity=record.capacity,
                    current_zone_types=zone_types_str,
                    irm_status=None if already_seen else irm_status,
                    cam_status=None if already_seen else cam_status,
                    proposed_fix=None if already_seen else (json.dumps(proposed_fix) if proposed_fix else None),
                    multi_lot_bundle=int(record.multi_lot_bundle),
                    lot_config_file=str(record.lot_config_file),
                    lot_config_group=record.lot_config_group,
                    lot_config_instance=record.lot_config_instance,
                    building_file=str(record.building_file) if record.building_file else None,
                    building_group=record.building_group,
                    building_instance=record.building_instance,
                )
            )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_scan_run.py -v`
Expected: PASS.

- [ ] **Step 5: Run the full test suite**

Run: `pytest -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add src/plugin_scanner/scan_run.py tests/test_scan_run.py
git commit -m "feat: folder-wide CAM fix algorithm -- bump only the top-stage lot(s), leave siblings untouched"
```

---

### Task 6: `patch.py` — exact-TGI lookup and shared-Building grouping

**Files:**
- Modify: `src/plugin_scanner/patch.py`
- Modify: `tests/test_patch.py` (substantial rewrite — see below)

Two changes: (1) stop searching a folder for "whichever file has the right
property" and go straight to the exact file+TGI the database row recorded;
(2) when multiple approved findings share one Building (Category A footprint
siblings), write exactly one Building override between them — computed from
the largest bumped sibling — instead of one conflicting override per finding.

- [ ] **Step 1: Rewrite `patch.py`**

Replace `src/plugin_scanner/patch.py` entirely:

```python
"""Build the single override .dat from approved findings.

Two kinds of in-place fixes are handled, each producing a same-instance
override exemplar with every property copied from the original except the
ones intentionally touched:

- IRM zone-type fixes (`proposed_fix["zone_types"]`): patches the
  LotConfigurations exemplar's Zone Types (and, if present, the paired
  Wealth/Purpose Types arrays, kept the same length as Zone Types for
  consistency).
- CAM growth-stage fixes (`proposed_fix["growth_stage"]`): patches Growth
  Stage on the LotConfigurations exemplar *and* Capacity Satisfied plus the
  capacity-derived stat block (pollution, power/water consumed, building
  value) on the Building exemplar, since those two properties live on
  different exemplars in different files.

A finding may carry either fix, both, or neither; findings with no
recognized key in proposed_fix are skipped rather than guessed at.

Findings are located by the exact (file, group, instance) recorded in the
database at scan time (see scanner.py's correlation logic) rather than by
searching a folder -- this removes the ambiguity risk a folder search would
reintroduce whenever more than one candidate file exists.

Multiple approved findings can share one Building exemplar (e.g. two
footprint variants of the same lot, both needing a growth_stage fix): they
must produce exactly ONE Building override between them, not one per
finding, or the patch would contain duplicate, conflicting entries for the
same instance. See `build_patch`'s grouping step below.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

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
from .dbpf.container import EXEMPLAR_TYPE, read_index
from .dbpf.container import write_dbpf
from .dbpf.entry_reader import read_exemplar
from .dbpf.exemplar import Property, parse_text, serialize_text
from .rules import STAGE_VS_DENSITY, compute_derived_stats
from .state import LotFinding

_ZONE_TYPES_TOUCHED_PROPERTY_IDS = {PROP_ZONE_TYPES, PROP_WEALTH_TYPES, PROP_PURPOSE_TYPES}
_GROWTH_STAGE_LOT_TOUCHED_PROPERTY_IDS = {PROP_GROWTH_STAGE}
_GROWTH_STAGE_BUILDING_TOUCHED_PROPERTY_IDS = {
    PROP_CAPACITY_SATISFIED,
    PROP_POLLUTION_AT_CENTER,
    PROP_POWER_CONSUMED,
    PROP_WATER_CONSUMED,
    PROP_BUILDING_VALUE,
}


def _verify_only_touched_properties_changed(original_props, new_props, touched_ids) -> bool:
    """Diff a generated property set against the parsed original.

    Per the design spec's "Fix mechanics" section: before writing, assert
    only the intentionally-touched fields differ from the original. Returns
    False on any unexpected addition, removal, or mutation so the caller can
    skip writing a mismatched override rather than aborting the whole patch.
    """
    for pid, original_prop in original_props.items():
        if pid in touched_ids:
            continue
        new_prop = new_props.get(pid)
        if new_prop is None or new_prop.values != original_prop.values:
            return False
    for pid in new_props:
        if pid not in original_props and pid not in touched_ids:
            return False
    return True


def _read_exemplar_at(file: str | Path | None, group: int | None, instance: int | None):
    """Open `file` and return the exact exemplar entry at (group, instance),
    or (None, None, None) if any of the three is missing, the file can't be
    read, or no entry matches -- never searches or guesses.
    """
    if file is None or group is None or instance is None:
        return None, None, None
    try:
        data = Path(file).read_bytes()
        for entry in read_index(data):
            if entry.type == EXEMPLAR_TYPE and entry.group == group and entry.instance == instance:
                props = read_exemplar(data, entry)
                if props:
                    return data, entry, props
    except (ValueError, OSError, IndexError):
        pass
    return None, None, None


def _build_finalized_entry(entry, props, original_props, touched_ids):
    """Fill in unnamed properties, serialize, re-parse, run the
    only-touched-properties-changed safety check, and return the entry
    tuple if it passes (None otherwise). Shared by every fix kind so they
    can't drift on the safety check itself.
    """
    for pid, prop in props.items():
        if prop.name is None:
            prop.name = f"Property_0x{pid:08x}"

    payload = serialize_text(props)

    reparsed = parse_text(payload)
    if not _verify_only_touched_properties_changed(original_props, reparsed, touched_ids):
        return None

    return (entry.type, entry.group, entry.instance, payload)


def _build_lotconfig_entry(finding: LotFinding, fix: dict):
    """Build the LotConfigurations override for whichever of {Zone Types,
    Growth Stage} are present in `fix`, as a SINGLE combined entry, so a
    finding that needs both an IRM zone fix and a CAM stage fix doesn't
    produce two conflicting override entries for the same instance.

    Returns the entry tuple, or None if the exemplar can't be found or the
    change fails its safety check.
    """
    _data, entry, props = _read_exemplar_at(
        finding.lot_config_file, finding.lot_config_group, finding.lot_config_instance
    )
    if entry is None:
        return None

    original_props = copy.deepcopy(props)
    touched_ids: set[int] = set()

    if "zone_types" in fix:
        new_zone_types = fix["zone_types"]
        props[PROP_ZONE_TYPES] = Property(
            id=PROP_ZONE_TYPES, name="LotConfigPropertyZoneTypes",
            type="Uint8", values=new_zone_types, is_array=True,
        )
        if PROP_WEALTH_TYPES in props:
            props[PROP_WEALTH_TYPES].values = [props[PROP_WEALTH_TYPES].values[0]] * len(new_zone_types)
        if PROP_PURPOSE_TYPES in props:
            props[PROP_PURPOSE_TYPES].values = [props[PROP_PURPOSE_TYPES].values[0]] * len(new_zone_types)
        touched_ids |= _ZONE_TYPES_TOUCHED_PROPERTY_IDS

    if "growth_stage" in fix:
        target_stage = fix["growth_stage"]
        props[PROP_GROWTH_STAGE] = Property(
            id=PROP_GROWTH_STAGE, name="Growth Stage",
            type="Uint8", values=[target_stage], is_array=False,
        )
        touched_ids |= _GROWTH_STAGE_LOT_TOUCHED_PROPERTY_IDS

    return _build_finalized_entry(entry, props, original_props, touched_ids)


def _build_growth_stage_building_entry(finding: LotFinding, target_stage: int):
    """Compute the Building exemplar's Capacity Satisfied + derived-stats
    override for a growth_stage fix, using `finding`'s own tiles/purpose as
    the reference (callers pick which finding among a group of Building-
    sharing siblings to pass in here -- see `build_patch`). Returns None if
    the Building exemplar can't be found or the change fails its safety
    check.
    """
    _bldg_data, bldg_entry, bldg_props = _read_exemplar_at(
        finding.building_file, finding.building_group, finding.building_instance
    )
    if bldg_entry is None or PROP_OCCUPANT_SIZE not in bldg_props or PROP_CAPACITY_SATISFIED not in bldg_props:
        return None

    tiles = finding.tiles
    purpose = finding.purpose_type
    if tiles is None or purpose not in STAGE_VS_DENSITY:
        return None

    original_bldg_props = copy.deepcopy(bldg_props)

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
    return _build_finalized_entry(
        bldg_entry, bldg_props, original_bldg_props, _GROWTH_STAGE_BUILDING_TOUCHED_PROPERTY_IDS
    )


def _building_key(finding: LotFinding) -> tuple:
    return (finding.building_file, finding.building_group, finding.building_instance)


def build_patch(findings: list[LotFinding]) -> tuple[bytes, list[str]]:
    entries: list[tuple[int, int, int, bytes]] = []
    skipped_content_hashes: list[str] = []

    eligible: list[tuple[LotFinding, dict]] = []
    for finding in findings:
        if finding.decision != "approved" or not finding.proposed_fix:
            continue
        if finding.multi_lot_bundle:
            skipped_content_hashes.append(finding.content_hash)
            continue
        fix = json.loads(finding.proposed_fix)
        if "zone_types" not in fix and "growth_stage" not in fix:
            skipped_content_hashes.append(finding.content_hash)
            continue
        eligible.append((finding, fix))

    # Findings sharing one Building exemplar (Category A footprint-variant
    # siblings) must get exactly ONE Building override between them: compute
    # it once, from whichever sibling has the largest tiles, keyed by the
    # Building's own (file, group, instance).
    siblings_by_building: dict[tuple, list[LotFinding]] = {}
    target_stage_by_building: dict[tuple, int] = {}
    for finding, fix in eligible:
        if "growth_stage" in fix:
            key = _building_key(finding)
            siblings_by_building.setdefault(key, []).append(finding)
            target_stage_by_building[key] = fix["growth_stage"]

    building_entry_by_key: dict[tuple, tuple | None] = {}
    for key, siblings in siblings_by_building.items():
        reference = max(siblings, key=lambda f: f.tiles or 0)
        building_entry_by_key[key] = _build_growth_stage_building_entry(
            reference, target_stage_by_building[key]
        )

    building_key_written: set[tuple] = set()
    for finding, fix in eligible:
        has_zone_types = "zone_types" in fix
        has_growth_stage = "growth_stage" in fix
        entries_before = len(entries)

        apply_growth_stage_on_lotconfig = False
        if has_growth_stage:
            key = _building_key(finding)
            apply_growth_stage_on_lotconfig = building_entry_by_key.get(key) is not None

        lotconfig_fix: dict = {}
        if has_zone_types:
            lotconfig_fix["zone_types"] = fix["zone_types"]
        if apply_growth_stage_on_lotconfig:
            lotconfig_fix["growth_stage"] = fix["growth_stage"]

        if lotconfig_fix:
            lotconfig_entry = _build_lotconfig_entry(finding, lotconfig_fix)
            if lotconfig_entry is not None:
                entries.append(lotconfig_entry)
                if apply_growth_stage_on_lotconfig:
                    building_key_written.add(_building_key(finding))

        if len(entries) == entries_before:
            skipped_content_hashes.append(finding.content_hash)

    for key in building_key_written:
        entries.append(building_entry_by_key[key])

    return write_dbpf(entries), skipped_content_hashes
```

- [ ] **Step 2: Rewrite `tests/test_patch.py`**

Replace `tests/test_patch.py` entirely (every test now supplies
`lot_config_file/group/instance` and `building_file/group/instance` instead
of a single `file_path` used for folder search; the two folder-search tests
are deleted outright since `_read_exemplar_at` never searches):

```python
from pathlib import Path

from plugin_scanner.dbpf.container import read_index, read_entry_bytes, EXEMPLAR_TYPE
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.patch import build_patch
from plugin_scanner.rules import compute_derived_stats
from plugin_scanner.state import LotFinding

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE_LOT = FIXTURES / "astra_zeneca_lot.sc4lot"
FIXTURE_BUILDING = FIXTURES / "astra_zeneca_building.sc4desc"

# Real TGIs of the Astra Zeneca fixtures (confirmed via read_index).
LOT_GROUP, LOT_INSTANCE = 0xA8FBD372, 0x3D5E601C
BUILDING_GROUP, BUILDING_INSTANCE = 0x3EC1DB6A, 0x3D5E6009


def _astra_zeneca_finding(**overrides):
    defaults = dict(
        content_hash="abc123",
        file_path=str(FIXTURE_LOT.parent),
        package_name="test:pkg", lot_name="Test", purpose_type="I-D",
        tiles=16, current_stage=1, current_capacity=20, current_zone_types="9",
        irm_status="violation", cam_status="not_applicable",
        proposed_fix='{"zone_types": [8]}', decision="approved",
        lot_config_file=str(FIXTURE_LOT), lot_config_group=LOT_GROUP, lot_config_instance=LOT_INSTANCE,
        building_file=str(FIXTURE_BUILDING), building_group=BUILDING_GROUP, building_instance=BUILDING_INSTANCE,
    )
    defaults.update(overrides)
    return LotFinding(**defaults)


def test_build_patch_writes_irm_override_with_corrected_zone_types():
    finding = _astra_zeneca_finding()

    patch_bytes, _skipped = build_patch([finding])

    entries = read_index(patch_bytes)
    assert len(entries) == 1
    exemplar_entry = entries[0]
    assert exemplar_entry.type == EXEMPLAR_TYPE
    assert exemplar_entry.instance == LOT_INSTANCE

    props = read_exemplar(patch_bytes, exemplar_entry)
    assert props[0x88EDC793].values == [8]  # corrected to Medium
    assert props[0x27812837].values == [3]  # Growth Stage unchanged from original


def test_build_patch_preserves_all_properties_except_zone_types():
    original_data = FIXTURE_LOT.read_bytes()
    original_entry = next(e for e in read_index(original_data) if e.type == EXEMPLAR_TYPE)
    original_props = read_exemplar(original_data, original_entry)

    finding = _astra_zeneca_finding()
    patch_bytes, _skipped = build_patch([finding])
    patched_entry = read_index(patch_bytes)[0]
    patched_props = read_exemplar(patch_bytes, patched_entry)

    skip = {0x88EDC793, 0x88EDC795, 0x88EDC796}  # ZoneTypes, WealthTypes, PurposeTypes
    for pid, original_prop in original_props.items():
        if pid in skip:
            continue
        assert pid in patched_props, f"property 0x{pid:08x} was dropped"
        assert patched_props[pid].values == original_prop.values, f"property 0x{pid:08x} changed unexpectedly"


def test_build_patch_skips_findings_without_zone_types_fix():
    finding = _astra_zeneca_finding(
        content_hash="xyz", purpose_type="I-HT", current_stage=3, current_capacity=292,
        irm_status="ok", cam_status="candidate", proposed_fix=None,
    )
    patch_bytes, _skipped = build_patch([finding])
    assert read_index(patch_bytes) == []


def test_build_patch_applies_cam_growth_stage_fix_to_both_exemplars():
    finding = _astra_zeneca_finding(
        content_hash="cam1", purpose_type="I-HT", current_stage=3, current_capacity=292,
        irm_status="ok", cam_status="candidate", proposed_fix='{"growth_stage": 4}',
    )

    patch_bytes, _skipped = build_patch([finding])
    entries = read_index(patch_bytes)

    assert len(entries) == 2

    lotconfig_entry = next(e for e in entries if e.instance == LOT_INSTANCE)
    lotconfig_props = read_exemplar(patch_bytes, lotconfig_entry)
    assert lotconfig_props[0x27812837].values == [4]  # Growth Stage

    building_entry = next(e for e in entries if e.instance == BUILDING_INSTANCE)
    building_props = read_exemplar(patch_bytes, building_entry)
    expected_capacity = round(16 * 28.9)  # I-HT stage 4 ratio
    assert building_props[0x27812834].values == [0x4400, expected_capacity]

    stats = compute_derived_stats("I-HT", expected_capacity, 61.2313, 18.7903, 63.129)
    assert building_props[0x27812851].values[0] == stats["pollution_air"]
    assert building_props[0x27812854].values == [stats["power_consumed"]]
    assert building_props[0xC8ED2D84].values == [stats["water_consumed"]]
    assert building_props[0xE91A0B5F].values == [stats["building_value"]]
    assert building_props[0x8A1C3E72].values == [274]  # Worth, unchanged
    assert building_props[0x49BEDA31].values == [4]  # MaxFireStage, unchanged


def test_build_patch_combined_zone_types_and_growth_stage_fix_no_duplicate_tgi():
    finding = _astra_zeneca_finding(
        content_hash="combo1", current_stage=1, current_capacity=20,
        irm_status="violation", cam_status="candidate",
        proposed_fix='{"zone_types": [8], "growth_stage": 3}',
    )

    patch_bytes, _skipped = build_patch([finding])
    entries = read_index(patch_bytes)

    lotconfig_entries = [e for e in entries if e.instance == LOT_INSTANCE]
    assert len(lotconfig_entries) == 1, "must be exactly one LotConfigurations entry, not two conflicting ones"

    props = read_exemplar(patch_bytes, lotconfig_entries[0])
    assert props[0x88EDC793].values == [8]
    assert props[0x27812837].values == [3]


def test_build_patch_skips_multi_lot_bundle_findings_even_if_approved():
    finding = _astra_zeneca_finding(content_hash="bundle1", multi_lot_bundle=1)
    patch_bytes, _skipped = build_patch([finding])
    assert read_index(patch_bytes) == [], "must not act on a multi_lot_bundle finding even when approved"


def test_build_patch_growth_stage_fix_is_atomic_across_both_exemplars():
    # No Building exemplar at all (an instance that doesn't exist in the
    # given file) -- the Building half fails, so the LotConfigurations half
    # of the growth_stage fix must not be written either.
    finding = _astra_zeneca_finding(
        content_hash="atomic1", purpose_type="I-HT", current_stage=3, current_capacity=292,
        irm_status="ok", cam_status="candidate", proposed_fix='{"growth_stage": 4}',
        building_file=str(FIXTURE_LOT),  # points at a file with no Building exemplar in it
        building_group=0xDEAD, building_instance=0xBEEF,
    )

    patch_bytes, _skipped = build_patch([finding])
    entries = read_index(patch_bytes)
    assert entries == [], "growth_stage fix must be all-or-nothing: no Building half means no LotConfig half either"


def test_build_patch_combined_fix_falls_back_to_zone_types_when_building_missing():
    finding = _astra_zeneca_finding(
        content_hash="combofallback1", current_stage=1, current_capacity=20,
        irm_status="violation", cam_status="candidate",
        proposed_fix='{"zone_types": [8], "growth_stage": 4}',
        building_file=str(FIXTURE_LOT),
        building_group=0xDEAD, building_instance=0xBEEF,
    )

    patch_bytes, _skipped = build_patch([finding])
    entries = read_index(patch_bytes)

    assert len(entries) == 1, "must fall back to the zone_types-only LotConfigurations entry"
    lotconfig_entry = entries[0]
    assert lotconfig_entry.instance == LOT_INSTANCE

    props = read_exemplar(patch_bytes, lotconfig_entry)
    assert props[0x88EDC793].values == [8]
    assert props[0x27812837].values == [3]  # Growth Stage left at original value, not 4


def test_build_patch_reports_skipped_findings_that_produced_no_entries():
    finding = _astra_zeneca_finding(content_hash="skip1", multi_lot_bundle=1)
    patch_bytes, skipped = build_patch([finding])
    assert read_index(patch_bytes) == []
    assert skipped == ["skip1"]


def test_build_patch_does_not_report_unapproved_findings_as_skipped():
    finding = _astra_zeneca_finding(content_hash="notattempted1", decision="pending", package_name=None, lot_name=None)
    patch_bytes, skipped = build_patch([finding])
    assert skipped == []


def test_build_patch_successful_finding_not_in_skipped_list():
    finding = _astra_zeneca_finding(content_hash="success1")
    patch_bytes, skipped = build_patch([finding])
    assert len(read_index(patch_bytes)) == 1
    assert skipped == []


def test_build_patch_two_siblings_sharing_one_building_get_exactly_one_building_override(tmp_path):
    # bonfolk-hosiery-shaped scenario: two LotFindings, different
    # LotConfig TGIs, but the SAME Building TGI, both needing a growth_stage
    # fix. Must produce exactly 3 entries (2 LotConfigs + 1 Building), not 4
    # -- writing the Building override twice would be duplicate-TGI
    # corruption.
    import shutil
    fixtures_dir = Path(__file__).parent / "fixtures"
    folder = tmp_path / "bonfolk"
    folder.mkdir()
    shutil.copy(fixtures_dir / "bundle_bonfolk_building.sc4desc", folder / "building.SC4Desc")
    shutil.copy(fixtures_dir / "bundle_bonfolk_3x4_lot.sc4lot", folder / "lot_3x4.SC4Lot")
    shutil.copy(fixtures_dir / "bundle_bonfolk_5x5_lot.sc4lot", folder / "lot_5x5.SC4Lot")

    from plugin_scanner.scanner import scan_folder
    records = scan_folder(folder)
    assert len(records) == 2
    small = next(r for r in records if r.tiles == 12)
    large = next(r for r in records if r.tiles == 25)

    from plugin_scanner.rules import natural_stage, cam_target_stage
    target_stage = cam_target_stage(natural_stage("I-M", 25, small.capacity))

    def _finding_for(record, content_hash):
        return LotFinding(
            content_hash=content_hash, file_path=str(folder), package_name="test:pkg",
            lot_name=None, purpose_type=record.purpose, tiles=record.tiles,
            current_stage=record.growth_stage, current_capacity=record.capacity,
            current_zone_types="9", irm_status="ok", cam_status="candidate",
            proposed_fix=json.dumps({"growth_stage": target_stage}), decision="approved",
            lot_config_file=str(record.lot_config_file), lot_config_group=record.lot_config_group,
            lot_config_instance=record.lot_config_instance,
            building_file=str(record.building_file), building_group=record.building_group,
            building_instance=record.building_instance,
        )

    findings = [_finding_for(small, "small1"), _finding_for(large, "large1")]
    patch_bytes, skipped = build_patch(findings)
    entries = read_index(patch_bytes)

    assert skipped == []
    assert len(entries) == 3, "2 LotConfig overrides + exactly 1 shared Building override"
    lotconfig_entries = [e for e in entries if e.instance in (small.lot_config_instance, large.lot_config_instance)]
    assert len(lotconfig_entries) == 2
    building_entries = [e for e in entries if e.instance == small.building_instance]
    assert len(building_entries) == 1

    # Capacity must be computed from the LARGER sibling (25 tiles), not the
    # smaller one.
    from plugin_scanner.rules import STAGE_VS_DENSITY
    building_props = read_exemplar(patch_bytes, building_entries[0])
    expected_capacity = round(25 * STAGE_VS_DENSITY["I-M"][target_stage - 1])
    assert building_props[0x27812834].values[1] == expected_capacity
```

Add `import json` to the top of the file (needed by the new sibling test).

- [ ] **Step 3: Run tests to verify they pass**

Run: `pytest tests/test_patch.py -v`
Expected: all PASS.

- [ ] **Step 4: Run the full test suite**

Run: `pytest -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/patch.py tests/test_patch.py
git commit -m "feat: locate exemplars by exact TGI instead of folder search; write one Building override per shared instance"
```

---

### Task 7: JSON manifest alongside the patch

**Files:**
- Modify: `src/plugin_scanner/cli.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Check the existing `_cmd_apply` test(s) in `tests/test_cli.py`**

Read the file first to see the current apply-command test pattern (fixture
DB setup, `CliRunner`-style invocation or direct `main()` call) and match its
conventions exactly when adding the new test below.

- [ ] **Step 2: Write the failing test**

Add to `tests/test_cli.py` (adjust the DB/args setup to match whatever
pattern the existing apply tests already use in this file):

```python
def test_apply_writes_json_manifest_alongside_patch(tmp_path):
    from plugin_scanner.cli import main
    from plugin_scanner.state import StateStore, LotFinding

    db_path = tmp_path / "state.sqlite"
    store = StateStore(db_path)
    store.upsert(LotFinding(
        content_hash="h1", file_path="/pkg", package_name="test:pkg",
        lot_name=None, purpose_type="I-D", tiles=16, current_stage=1,
        current_capacity=20, current_zone_types="9", irm_status="violation",
        cam_status="not_applicable", proposed_fix='{"zone_types": [8]}',
        lot_config_file=str(Path(__file__).parent / "fixtures" / "astra_zeneca_lot.sc4lot"),
        lot_config_group=0xA8FBD372, lot_config_instance=0x3D5E601C,
        building_file=str(Path(__file__).parent / "fixtures" / "astra_zeneca_building.sc4desc"),
        building_group=0x3EC1DB6A, building_instance=0x3D5E6009,
    ))
    store.decide("h1", "approved")

    out_path = tmp_path / "irm-cam-compat.dat"
    main(["apply", "--db", str(db_path), "--out", str(out_path)])

    manifest_path = tmp_path / "irm-cam-compat.manifest.json"
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text())
    assert len(manifest["entries"]) == 1
    entry = manifest["entries"][0]
    assert entry["content_hash"] == "h1"
    assert entry["package_name"] == "test:pkg"
    assert entry["fix"] == {"zone_types": [8]}
```

Add `import json` and `from pathlib import Path` at the top of
`tests/test_cli.py` if not already present.

- [ ] **Step 3: Run the test to verify it fails**

Run: `pytest tests/test_cli.py -k manifest -v`
Expected: FAIL — no manifest file gets written yet.

- [ ] **Step 4: Update `_cmd_apply` in `cli.py`**

Add `import json` to the top of `src/plugin_scanner/cli.py`. Replace
`_cmd_apply`:

```python
def _cmd_apply(args):
    store = StateStore(_require_existing_db(args.db))
    approved = store.approved()
    if not approved:
        print(
            "warning: no approved findings -- writing an empty patch file with no effect in-game",
            file=sys.stderr,
        )
    patch_bytes, skipped = build_patch(approved)
    out_path = Path(args.out)
    out_path.write_bytes(patch_bytes)
    attempted = len(approved)
    written_findings = [f for f in approved if f.content_hash not in skipped]
    written = len(written_findings)
    print(f"Wrote {out_path} ({written} of {attempted} approved findings included)")
    if skipped:
        print(
            f"warning: {len(skipped)} approved finding(s) could not be written "
            "(exemplar not found, safety check failed, or multi-lot-bundle) -- "
            "their content hashes:",
            file=sys.stderr,
        )
        for content_hash in skipped:
            print(f"  {content_hash}", file=sys.stderr)

    manifest_path = out_path.parent / f"{out_path.stem}.manifest.json"
    manifest = {
        "entries": [
            {
                "content_hash": f.content_hash,
                "package_name": f.package_name,
                "file_path": f.file_path,
                "purpose_type": f.purpose_type,
                "fix": json.loads(f.proposed_fix) if f.proposed_fix else None,
            }
            for f in written_findings
        ]
    }
    manifest_path.write_text(json.dumps(manifest, indent=2))
    print(f"Wrote {manifest_path}")
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_cli.py -v`
Expected: all PASS.

- [ ] **Step 6: Run the full test suite**

Run: `pytest -v`
Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add src/plugin_scanner/cli.py tests/test_cli.py
git commit -m "feat: apply also writes a JSON manifest of what's in the patch"
```

---

### Task 8: Update docs and the `multi_lot_bundle` report wording

**Files:**
- Modify: `src/plugin_scanner/report.py`
- Modify: `README.md`
- Test: `tests/test_report.py`

The `multi_lot_bundle` warning text currently says "purpose/capacity/
zone_types above may be an incoherent mix" — that described the old
accumulate-everything behavior. Now it only ever means "this LotConfig's
Building correlation couldn't be resolved."

- [ ] **Step 1: Check `tests/test_report.py`** for any test asserting the
exact old warning string, and update it to match the new wording in Step 2
below (read the file first so the exact assertion text is known before
editing).

- [ ] **Step 2: Update the warning text in `report.py`**

In `src/plugin_scanner/report.py`, replace the warning block:

```python
            if f.multi_lot_bundle:
                lines.append(
                    "  WARNING: could not confidently correlate this lot to its "
                    "Building exemplar (multiple candidates in this package, none "
                    "uniquely name-matched) -- purpose/capacity above are not "
                    "trustworthy; manual review recommended"
                )
```

- [ ] **Step 3: Run tests**

Run: `pytest tests/test_report.py -v`
Expected: PASS (after updating any test that asserted the old string).

- [ ] **Step 4: Update `README.md`'s "Scope of this version" section**

In `README.md`, add a new bullet after the existing CAM growth-stage
bullet, describing the new capability:

```markdown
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
```

Also update the existing bullet about `_find_lotconfig_exemplar` only
searching `.sc4lot` files — this is no longer accurate, since exemplar
lookup by exact TGI replaced the folder search entirely. Remove that bullet.

- [ ] **Step 5: Commit**

```bash
git add src/plugin_scanner/report.py tests/test_report.py README.md
git commit -m "docs: update report wording and README for multi-lot bundle support"
```

---

### Task 9: Final review, then real-world verification (report-only)

**Files:** none (verification task)

- [ ] **Step 1: Run the full test suite one more time**

Run: `pytest -v`
Expected: all tests pass, 0 failures.

- [ ] **Step 2: Re-scan the real Plugins folder fresh**

```bash
cd /home/chris/Documents/sc4-irm-cam-tool
PYTHONPATH=src python3 -m plugin_scanner.cli scan \
  --plugins "/home/chris/.local/share/Steam/steamapps/compatdata/24780/pfx/drive_c/users/steamuser/Documents/SimCity 4/Plugins" \
  --db state.sqlite \
  --lock "/home/chris/.local/share/Steam/steamapps/compatdata/24780/pfx/drive_c/users/steamuser/Documents/SimCity 4/Plugins/sc4pac-plugins-lock.json"
PYTHONPATH=src python3 -m plugin_scanner.cli report --db state.sqlite
```

- [ ] **Step 3: Report the results back to the user for review**

This is a human gate, not something to act on automatically. Specifically
call out:
- The 8 mattb325 buildings' new proposed fixes (which lot(s) per folder are
  proposed for bumping, to what stage, and — for the two real Building
  families and any footprint-variant groups — which sibling(s) stayed
  untouched).
- Confirm the 2 pending IRM findings are still present and still recommended
  for rejection (they're inside IRM's own packages, out of scope per the
  design doc).
- Confirm `memo:industrial-revolution-mod` and the `t-wrecks` addon-set
  packages' CAM findings are still present and also recommended for
  rejection, for the same reason.

Do not run `decide` or `apply` until the user has reviewed this report and
explicitly says to proceed — this mirrors the same gate used for the first
batch of 18 fixes.
