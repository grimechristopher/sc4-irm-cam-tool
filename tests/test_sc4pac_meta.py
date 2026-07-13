import json
from pathlib import Path

from plugin_scanner.sc4pac_meta import PackageIndex


def test_package_index_maps_file_path_to_package_name(tmp_path):
    lock = {
        "installed": [
            {
                "group": "mattb325",
                "name": "astra-zeneca-laboratory",
                "files": ["400-industrial/mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac"],
            }
        ]
    }
    lock_path = tmp_path / "sc4pac-plugins-lock.json"
    lock_path.write_text(json.dumps(lock))

    index = PackageIndex.load(lock_path)
    result = index.package_for_path(
        "/some/Plugins/400-industrial/mattb325.astra-zeneca-laboratory.standard.1.0.0.sc4pac/Foo.SC4Desc"
    )
    assert result == "mattb325:astra-zeneca-laboratory"


def test_package_index_returns_none_for_unknown_path(tmp_path):
    lock_path = tmp_path / "sc4pac-plugins-lock.json"
    lock_path.write_text(json.dumps({"installed": []}))
    index = PackageIndex.load(lock_path)
    assert index.package_for_path("/some/random/file.dat") is None
