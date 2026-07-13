from plugin_scanner.report import render_report
from plugin_scanner.state import LotFinding


def test_render_report_groups_by_package_and_shows_status():
    findings = [
        LotFinding(
            content_hash="abc123", file_path="/x", package_name="mattb325:foo",
            lot_name="Foo", purpose_type="I-D", tiles=4, current_stage=1,
            current_capacity=20, current_zone_types="9", irm_status="violation",
            cam_status="not_applicable", proposed_fix='{"zone_types": [8]}',
            decision="pending",
        ),
    ]
    text = render_report(findings)
    assert "mattb325:foo" in text
    assert "abc123" in text
    assert "IRM: violation" in text
    assert "zone_types" in text


def test_render_report_empty_findings():
    assert "No pending findings" in render_report([])
