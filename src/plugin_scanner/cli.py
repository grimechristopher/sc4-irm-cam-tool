"""Command-line entry point: scan, report, decide, apply."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .patch import build_patch
from .report import render_report
from .sc4pac_meta import PackageIndex
from .scan_run import run_scan
from .state import StateStore


def _require_existing_db(path_str: str) -> Path:
    path = Path(path_str)
    if not path.exists():
        print(
            f"error: database {path_str!r} does not exist. "
            "Run `scan` first, or check that --db points at the right file.",
            file=sys.stderr,
        )
        sys.exit(1)
    return path


def _cmd_scan(args):
    plugins_root = Path(args.plugins)
    if not plugins_root.is_dir():
        print(
            f"error: --plugins path {args.plugins!r} does not exist or is not a directory",
            file=sys.stderr,
        )
        sys.exit(1)
    store = StateStore(Path(args.db))
    package_index = None
    if args.lock:
        try:
            package_index = PackageIndex.load(Path(args.lock))
        except Exception as exc:
            print(
                f"warning: could not load --lock {args.lock!r} ({exc}); "
                "proceeding without package name enrichment",
                file=sys.stderr,
            )
    run_scan(plugins_root, store, package_index)


def _cmd_report(args):
    store = StateStore(_require_existing_db(args.db))
    print(render_report(store.pending()), end="")


def _cmd_decide(args):
    store = StateStore(_require_existing_db(args.db))
    if not store.decide(args.content_hash, args.decision):
        print(
            f"error: no finding with hash {args.content_hash!r} found "
            "(check the hash from `report` output)",
            file=sys.stderr,
        )
        sys.exit(1)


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
                "lot_config_group": f.lot_config_group,
                "lot_config_instance": f.lot_config_instance,
                "building_group": f.building_group,
                "building_instance": f.building_instance,
            }
            for f in written_findings
        ]
    }
    manifest_path.write_text(json.dumps(manifest, indent=2))
    print(f"Wrote {manifest_path}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="plugin-scanner",
        description=(
            "Scan SimCity 4 plugins for IRM/CAM lot compatibility issues, "
            "review findings, and apply a compatibility patch."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser(
        "scan",
        help="Scan your Plugins folder for lots and record findings in the database",
    )
    p_scan.add_argument(
        "--plugins", required=True, help="Path to your SimCity 4 Plugins folder"
    )
    p_scan.add_argument(
        "--db", required=True, help="Path to the state database (created if missing)"
    )
    p_scan.add_argument(
        "--lock",
        required=False,
        default=None,
        help="Optional path to an sc4pac lock file, used to label findings with package names",
    )
    p_scan.set_defaults(func=_cmd_scan)

    p_report = sub.add_parser(
        "report", help="Print a human-readable report of pending findings"
    )
    p_report.add_argument(
        "--db", required=True, help="Path to an existing state database (from `scan`)"
    )
    p_report.set_defaults(func=_cmd_report)

    p_decide = sub.add_parser(
        "decide", help="Approve or reject a single finding by its content hash"
    )
    p_decide.add_argument(
        "--db", required=True, help="Path to an existing state database (from `scan`)"
    )
    p_decide.add_argument(
        "content_hash", help="Content hash of the finding, as shown in `report` output"
    )
    p_decide.add_argument(
        "decision", choices=["approved", "rejected"], help="Decision to record for this finding"
    )
    p_decide.set_defaults(func=_cmd_decide)

    p_apply = sub.add_parser(
        "apply", help="Write a DBPF patch file for all approved findings"
    )
    p_apply.add_argument(
        "--db", required=True, help="Path to an existing state database (from `scan`)"
    )
    p_apply.add_argument(
        "--out", required=True, help="Path to write the patch .dat file to"
    )
    p_apply.set_defaults(func=_cmd_apply)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    try:
        args.func(args)
    except sqlite3.OperationalError as exc:
        print(
            f"error: could not open database {args.db!r} ({exc}); does the parent directory exist?",
            file=sys.stderr,
        )
        sys.exit(1)
    except FileNotFoundError as exc:
        print(
            f"error: could not write file ({exc}); does the parent directory exist?",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
