# plugin-scanner

Scans a SimCity 4 Plugins folder for IRM zone-density violations and CAM
growth-stage gaps, and writes a single override `.dat` to fix them —
without ever modifying the original mod files.

## Usage

Run as a module (there is no installed console-script entry point, and
`python3 -m plugin_scanner` will not work since the package has no
`__main__.py` — invoke `plugin_scanner.cli` directly):

```bash
python3 -m plugin_scanner.cli scan --plugins "/path/to/Plugins" --db state.sqlite --lock "/path/to/sc4pac-plugins-lock.json"
python3 -m plugin_scanner.cli report --db state.sqlite
python3 -m plugin_scanner.cli decide --db state.sqlite <content_hash> approved
python3 -m plugin_scanner.cli apply --db state.sqlite --out "/path/to/Plugins/994-user-patches/irm-cam-compat.dat"
```

`src` is not installed as a package, so make sure it's importable, e.g. by
running from the repo root with `PYTHONPATH=src`:

```bash
PYTHONPATH=src python3 -m plugin_scanner.cli --help
```

`--lock` is optional on `scan`; without it, findings are still recorded but
won't be labeled with sc4pac package names. If the lock file can't be
loaded, `scan` prints a warning and proceeds without package-name
enrichment rather than failing.

Re-running `scan` only reasons about new or changed lots (tracked by content
hash in the SQLite state file), so it's safe and fast to re-run after
installing new mods. Findings that have already been decided (`approved` or
`rejected`) drop out of `report`'s pending list, even after a re-scan.

`apply` writes a patch file even when there are no approved findings (an
empty, no-op `.dat`), printing a warning to stderr rather than failing.

All four subcommands validate their inputs up front and exit with a clear,
specific error on stderr (rather than a stack trace) for common mistakes:
a `--db` that doesn't exist yet for `report`/`decide`/`apply`, a `--plugins`
path that doesn't exist, an unknown content hash passed to `decide`, or an
`--out`/`--db` parent directory that doesn't exist.

## Scope of this version

- IRM zone-type violation detection and fixing: implemented.
- CAM growth-stage sibling generation: detection only (`cam_status`) —
  patch generation for this is follow-up work, see
  `docs/superpowers/specs/2026-07-13-irm-cam-compat-tool-design.md`.
- I-M's old-fashioned-vs-modern style split is never auto-decided (see the
  design spec's "Known limitation").
