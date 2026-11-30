import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "bump_version", Path(__file__).resolve().parents[2] / "installer" / "bump_version.py"
)
bump_version = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bump_version)


def test_mac_version_follows_code_or_bumps_last_release():
    assert bump_version.mac_version("2.5.0", []) == "2.5.0"
    assert bump_version.mac_version("2.5.0", ["macos-v2.5.0"]) == "2.5.1"
    assert bump_version.mac_version("2.5.0", ["macos-v2.5.9", "macos-v2.5.10", "v9.9.9"]) == "2.5.11"
    assert bump_version.mac_version("2.6.0", ["macos-v2.5.10"]) == "2.6.0"
