"""Command-line entry point: scan, report, decide, apply."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .patch import build_patch
from .report import render_report
from .sc4pac_meta import PackageIndex
from .scan_run import run_scan
from .state import StateStore


def _cmd_scan(args):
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
    run_scan(Path(args.plugins), store, package_index)


def _cmd_report(args):
    store = StateStore(Path(args.db))
    print(render_report(store.pending()), end="")


def _cmd_decide(args):
    store = StateStore(Path(args.db))
    store.decide(args.content_hash, args.decision)


def _cmd_apply(args):
    store = StateStore(Path(args.db))
    patch_bytes = build_patch(store.approved())
    Path(args.out).write_bytes(patch_bytes)
    print(f"Wrote {args.out}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="plugin-scanner")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan")
    p_scan.add_argument("--plugins", required=True)
    p_scan.add_argument("--db", required=True)
    p_scan.add_argument("--lock", required=False, default=None)
    p_scan.set_defaults(func=_cmd_scan)

    p_report = sub.add_parser("report")
    p_report.add_argument("--db", required=True)
    p_report.set_defaults(func=_cmd_report)

    p_decide = sub.add_parser("decide")
    p_decide.add_argument("--db", required=True)
    p_decide.add_argument("content_hash")
    p_decide.add_argument("decision", choices=["approved", "rejected"])
    p_decide.set_defaults(func=_cmd_decide)

    p_apply = sub.add_parser("apply")
    p_apply.add_argument("--db", required=True)
    p_apply.add_argument("--out", required=True)
    p_apply.set_defaults(func=_cmd_apply)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    args.func(args)


if __name__ == "__main__":
    main()
