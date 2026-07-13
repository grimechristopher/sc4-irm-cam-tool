from pathlib import Path

from plugin_scanner.scan_run import run_scan
from plugin_scanner.state import StateStore

FIXTURES = Path(__file__).parent / "fixtures"


def _make_plugins_folder(tmp_path):
    plugins = tmp_path / "Plugins" / "400-industrial"
    folder = plugins / "mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"
    folder.mkdir(parents=True)
    (folder / "building.SC4Desc").write_bytes((FIXTURES / "astra_zeneca_building.sc4desc").read_bytes())
    (folder / "lot.SC4Lot").write_bytes((FIXTURES / "astra_zeneca_lot.sc4lot").read_bytes())
    return plugins.parent


def test_run_scan_populates_pending_findings(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    db_path = tmp_path / "state.sqlite"
    store = StateStore(db_path)

    run_scan(plugins_root, store, package_index=None)

    pending = store.pending()
    assert len(pending) == 1
    finding = pending[0]
    assert finding.purpose_type == "I-HT"
    assert finding.irm_status == "ok"  # zone 9 is correct for I-HT
    assert finding.cam_status == "candidate"  # only stage 3 available so far


def test_run_scan_is_idempotent_on_unchanged_files(tmp_path):
    plugins_root = _make_plugins_folder(tmp_path)
    store = StateStore(tmp_path / "state.sqlite")

    run_scan(plugins_root, store, package_index=None)
    first_pending = store.pending()

    run_scan(plugins_root, store, package_index=None)
    second_pending = store.pending()

    assert len(first_pending) == len(second_pending) == 1
    assert first_pending[0].content_hash == second_pending[0].content_hash
