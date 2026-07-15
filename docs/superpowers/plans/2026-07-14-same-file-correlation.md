# Same-File Building Correlation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Correlate a LotConfig to a Building immediately when they share the
same file, before considering the rest of the package folder — resolving
self-contained single-file lot packages (e.g. `gascooker:industrial-compilation`)
that the existing folder-wide name-matching correctly refuses to guess at.

**Architecture:** One additive check inside `scanner.py`'s existing
`_correlate_building`, using data (`.file`) already collected by `_collect`.
No new fields, no data model changes.

**Tech Stack:** Python 3.11+, stdlib only, pytest.

**Reference:** `docs/superpowers/specs/2026-07-14-same-file-correlation-design.md`

---

### Task 1: Same-file correlation check

**Files:**
- Create: `tests/fixtures/gascooker_flour_power_baker.sc4lot`
- Create: `tests/fixtures/gascooker_crankys_shaft_factory.sc4lot`
- Modify: `src/plugin_scanner/scanner.py`
- Modify: `tests/test_scanner.py`

- [ ] **Step 1: Copy the real fixture files**

```bash
cd /home/chris/Documents/sc4-irm-cam-tool
SRC="/home/chris/.local/share/Steam/steamapps/compatdata/24780/pfx/drive_c/users/steamuser/Documents/SimCity 4/Plugins/400-industrial/gascooker.industrial-compilation.yes.2.sc4pac"

cp "$SRC/!CAM/gascooker/Flour Power Baker/I-m7_2x2_flourpower_a76ec42d.SC4Lot" \
   tests/fixtures/gascooker_flour_power_baker.sc4lot
cp "$SRC/!CAM/gascooker/Crankys Shaft Factory/I-m4_2x2_crankyshaft_18ba2ff1.SC4Lot" \
   tests/fixtures/gascooker_crankys_shaft_factory.sc4lot
```

If the exact package folder name has changed (version-tag drift, same as
happened with `bonfolk-hosiery` in an earlier task), use
`find "$SRC/.." -maxdepth 1 -iname 'gascooker.industrial-compilation*'` to
find the current name first.

- [ ] **Step 2: Verify each fixture is self-contained (2 exemplars: 1 Building + 1 LotConfig)**

```bash
PYTHONPATH=src python3 -c "
from pathlib import Path
from plugin_scanner.dbpf.container import read_index, EXEMPLAR_TYPE
from plugin_scanner.dbpf.entry_reader import read_exemplar
from plugin_scanner.constants import PROP_PURPOSE, PROP_ZONE_TYPES

for name in ('gascooker_flour_power_baker.sc4lot', 'gascooker_crankys_shaft_factory.sc4lot'):
    f = Path('tests/fixtures') / name
    data = f.read_bytes()
    entries = [e for e in read_index(data) if e.type == EXEMPLAR_TYPE]
    assert len(entries) == 2, f'{name}: expected exactly 2 exemplars, got {len(entries)}'
    kinds = []
    for e in entries:
        props = read_exemplar(data, e)
        kinds.append('building' if PROP_PURPOSE in props else 'lotconfig' if PROP_ZONE_TYPES in props else 'other')
    assert sorted(kinds) == ['building', 'lotconfig'], f'{name}: expected one building + one lotconfig, got {kinds}'
    print(name, 'OK')
"
```

Expected: both fixtures print `OK`.

- [ ] **Step 3: Write the failing test**

Add to `tests/test_scanner.py`:

```python
def test_scan_folder_correlates_self_contained_files_immediately(tmp_path):
    # gascooker:industrial-compilation-shaped scenario: many unrelated
    # buildings pooled in one folder (simulated here by copying two
    # unrelated self-contained files into the same folder, each already
    # pairing its own Building with its own LotConfig inside one file).
    # Neither building's name is a substring of the other lot's name, so
    # the OLD folder-wide name-matching fallback would correctly refuse to
    # guess -- the same-file check must resolve both without ever needing
    # that fallback.
    folder = tmp_path / "gascooker.industrial-compilation.sc4pac"
    folder.mkdir()
    (folder / "flour_power_baker.SC4Lot").write_bytes(
        (FIXTURES / "gascooker_flour_power_baker.sc4lot").read_bytes()
    )
    (folder / "crankys_shaft_factory.SC4Lot").write_bytes(
        (FIXTURES / "gascooker_crankys_shaft_factory.sc4lot").read_bytes()
    )

    records = scan_folder(folder)
    assert len(records) == 2
    for r in records:
        assert r.multi_lot_bundle is False, "same-file pairing must never be ambiguous"
        assert r.purpose is not None
        assert r.building_file == r.lot_config_file, "each record's building must come from its own file"

    purposes = {r.purpose for r in records}
    assert len(purposes) >= 1  # both are I-M purpose industrial lots in this real data
```

- [ ] **Step 4: Run the test to verify it fails**

Run: `pytest tests/test_scanner.py -k self_contained -v`
Expected: FAIL — with the current folder-wide-only correlation, two
unrelated buildings with non-matching names produce `multi_lot_bundle=True`
for both (no confident name match across the pooled 2-building/2-lotconfig
set), not the resolved result this test expects.

- [ ] **Step 5: Add the same-file check to `_correlate_building`**

In `src/plugin_scanner/scanner.py`, replace `_correlate_building`:

```python
def _correlate_building(
    lot_config: _LotConfigCandidate, buildings: list[_BuildingCandidate]
) -> _BuildingCandidate | None:
    same_file = [b for b in buildings if b.file == lot_config.file]
    if len(same_file) == 1:
        return same_file[0]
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
```

Also update the module docstring at the top of `scanner.py` to describe the
new first-priority check:

```python
"""Walk a Plugins folder (or one package sub-folder) and extract one
LotRecord per LotConfigurations exemplar found within it, each correlated to
its own Building exemplar.

Correlation, in priority order: (1) if the LotConfig's own file also
contains exactly one Building exemplar, pair them immediately -- this
resolves self-contained single-file packages (a common convention: one
DBPF file holding exactly one Building + one LotConfig together) regardless
of how many other, unrelated buildings exist elsewhere in the folder.
(2) Otherwise, if the whole folder has zero or one Building exemplar, every
LotConfig correlates to it trivially. (3) Otherwise, each LotConfig is
matched to whichever Building's Exemplar Name is the longest substring of
the LotConfig's own Exemplar Name (verified against real mattb325 packages,
which name lot files after the building they use). No confident match --
or a tie between equally-long matches -- means `multi_lot_bundle=True` and
no correlated Building, rather than guessing.
"""
```

- [ ] **Step 6: Run the test to verify it passes**

Run: `pytest tests/test_scanner.py -k self_contained -v`
Expected: PASS.

- [ ] **Step 7: Run the full test suite**

Run: `pytest -v`
Expected: all PASS, including every existing scanner test (mattb325
single-lot, bundle, and unresolved-correlation cases) unchanged — the new
check only activates when a LotConfig's own file also contains exactly one
Building, which never happens for mattb325's split-file fixtures.

- [ ] **Step 8: Commit**

```bash
git add tests/fixtures/gascooker_flour_power_baker.sc4lot tests/fixtures/gascooker_crankys_shaft_factory.sc4lot \
        src/plugin_scanner/scanner.py tests/test_scanner.py
git commit -m "feat: correlate a LotConfig to its own file's Building immediately, before folder-wide name matching"
```

---

### Task 2: Real-world verification (not a coded task)

- [ ] Re-run `scan` fresh against the real Plugins folder.
- [ ] Query the database for `gascooker:industrial-compilation`'s findings
  and confirm `multi_lot_bundle=0` for its lots (previously all `1`).
- [ ] Spot-check the other newly-added compilation packages
  (`simgoober:dirty-industrial-set`, `simgoober:hi-tech-industrial-set`,
  `simgoober:manufacturing-industrial-set`, `tag-one:industrial-compilation`)
  to see how much of their backlog this same fix resolves, since "one file,
  one building" may be a convention several of them share.
- [ ] Report results back to the user — this is a human gate, same as
  before; no `decide`/`apply` without explicit approval.
