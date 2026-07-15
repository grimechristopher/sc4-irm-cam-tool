from plugin_scanner.report import render_report
from plugin_scanner.state import LotFinding


def test_render_report_groups_by_package_and_shows_status():
    findings = [
        LotFinding(
            lot_tgi="abc123", content_fingerprint="fp", file_path="/x", package_name="mattb325:foo",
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


def test_render_report_warns_on_multi_lot_bundle():
    findings = [
        LotFinding(
            lot_tgi="abc123", content_fingerprint="fp", file_path="/x", package_name="mattb325:foo",
            lot_name="Foo", purpose_type="I-D", tiles=4, current_stage=1,
            current_capacity=20, current_zone_types="9", irm_status="violation",
            cam_status="not_applicable", proposed_fix='{"zone_types": [8]}',
            decision="pending", multi_lot_bundle=1,
        ),
    ]
    text = render_report(findings)
    assert "WARNING" in text
    assert "could not confidently correlate" in text


def test_render_report_no_warning_when_not_multi_lot_bundle():
    findings = [
        LotFinding(
            lot_tgi="abc123", content_fingerprint="fp", file_path="/x", package_name="mattb325:foo",
            lot_name="Foo", purpose_type="I-D", tiles=4, current_stage=1,
            current_capacity=20, current_zone_types="9", irm_status="violation",
            cam_status="not_applicable", proposed_fix='{"zone_types": [8]}',
            decision="pending", multi_lot_bundle=0,
        ),
    ]
    text = render_report(findings)
    assert "WARNING" not in text
