"""Render LotFinding rows as a human-readable report."""
from __future__ import annotations

from .state import LotFinding


def render_report(findings: list[LotFinding]) -> str:
    if not findings:
        return "No pending findings.\n"

    by_package: dict[str, list[LotFinding]] = {}
    for f in findings:
        by_package.setdefault(f.package_name or f.file_path, []).append(f)

    lines = []
    for package_name, rows in sorted(by_package.items()):
        lines.append(f"# {package_name}")
        for f in rows:
            lines.append(f"  hash: {f.content_hash}")
            lines.append(f"  purpose: {f.purpose_type}  stage: {f.current_stage}  "
                         f"capacity: {f.current_capacity}  zone_types: {f.current_zone_types}")
            lines.append(f"  IRM: {f.irm_status}   CAM: {f.cam_status}")
            if f.proposed_fix:
                lines.append(f"  proposed fix: {f.proposed_fix}")
            if f.multi_lot_bundle:
                lines.append(
                    "  WARNING: could not confidently correlate this lot to its "
                    "Building exemplar (multiple candidates in this package, none "
                    "uniquely name-matched) -- purpose/capacity above are not "
                    "trustworthy; manual review recommended"
                )
            lines.append("")
    return "\n".join(lines)
