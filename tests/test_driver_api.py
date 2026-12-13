"""The sensor controls of the Cython driver exist (they need hardware to run, so only their presence is checked)."""

import pytest

try:
    from pyobs_flipro.fliprodriver import FliProDriver
except ImportError as e:  # the camera library is not installed (CI)
    pytest.skip(f"Driver cannot be imported: {e}", allow_module_level=True)

METHODS = [
    "get_device_version",
    "get_mode_count",
    "get_mode",
    "get_modes",
    "set_mode",
    "get_hdr_enable",
    "get_gain_table",
    "get_gain_index",
    "set_gain_index",
    "get_black_level",
    "set_black_level",
    "get_black_sun",
    "set_black_sun",
    "get_high_gain_only",
    "set_high_gain_only",
    "get_dummy_pixel_enable",
    "set_dummy_pixel_enable",
    "get_reference_rows",
    "set_reference_rows",
    "get_electrically_black_pixel_enable",
    "set_electrically_black_pixel_enable",
    "get_fan_enable",
    "set_fan_enable",
    "get_heater_power",
    "read_exposure_unpacked",
]


@pytest.mark.parametrize("name", METHODS)
def test_method_exists(name: str) -> None:
    assert callable(getattr(FliProDriver, name))
