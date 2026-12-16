"""Tests for the KL4040 settings in the GUI, offscreen and with a fake driver."""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtWidgets  # type: ignore[import-untyped]

    from pyobs_flipro import gui
except ImportError as e:  # no Qt extras, or the camera library is not installed
    pytest.skip(f"GUI cannot be imported: {e}", allow_module_level=True)

from tests.test_kl4040 import HIGH_TABLE, LOW_TABLE, FakeDriver


def make_window(monkeypatch: pytest.MonkeyPatch, device_type: int = 0x01004040) -> tuple[Any, FakeDriver]:
    driver = FakeDriver()
    caps = SimpleNamespace(
        uiDeviceType=device_type, uiMaxPixelImageWidth=4096, uiMaxPixelImageHeight=4096, uiBlackLevelMax=16383
    )
    driver.get_capabilities = lambda: caps  # type: ignore[method-assign]
    driver.get_temperatures = lambda: (0.0, 0.0, 0.0)  # type: ignore[method-assign]
    driver.get_temperature_set_point = lambda: -10.0  # type: ignore[method-assign]
    driver.get_cooler_duty_cycle = lambda: 50.0  # type: ignore[method-assign]
    monkeypatch.setattr(gui, "FliProDriver", lambda device: driver)
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return gui.MainWindow(SimpleNamespace()), driver


def test_kl4040_controls_and_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    window, _ = make_window(monkeypatch)
    assert window._binning_widget._binnings == [(1, 1), (2, 2)]
    assert [window._combo_gains[0].currentText(), window._combo_gains[1].currentText()] == ["16.5", "2.8"]
    assert window._spin_black_level.value() == 15680 and window._spin_black_level_low.value() == 15680
    window._driver.close = lambda: None  # type: ignore[method-assign]
    window.close()


def test_mode_change_resets_the_black_level(monkeypatch: pytest.MonkeyPatch) -> None:
    window, _ = make_window(monkeypatch)
    window._spin_black_level.setValue(15000)
    window._spin_black_level_low.setValue(15000)
    window._binning_widget.combo_binnings.setCurrentIndex(1)
    assert window._kl4040_mode() == 2
    assert window._spin_black_level.value() == 15800 and window._spin_black_level_low.value() == 15800
    window.close()


def test_settings_are_sent_only_when_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    window, driver = make_window(monkeypatch)
    window._combo_gains[1].setCurrentIndex(window._combo_gains[1].findData(59))  # low gain 6.2
    gain, offset, cards = window._send_kl4040_settings()
    assert (gain, offset) == (16.5, 15680.0) and cards["LOWGAIN"][0] == 6.2
    assert [c[0] for c in driver.calls[-5:]] == ["set_mode", "set_gain_index", "set_gain_index"] + [
        "set_black_level"
    ] * 2
    assert ("set_gain_index", (0, 59)) in driver.calls
    n = len(driver.calls)
    window._send_kl4040_settings()
    assert len(driver.calls) == n
    window._spin_black_level_low.setValue(15605)
    _, offset, cards = window._send_kl4040_settings()
    assert offset == 15680.0 and cards["FLI-BLKL"][0] == 15605
    assert driver.calls[-2:] == [("set_black_level", (0, 15605)), ("set_black_level", (1, 15680))]
    window.close()


def test_other_cameras_keep_the_old_gui(monkeypatch: pytest.MonkeyPatch) -> None:
    window, driver = make_window(monkeypatch, device_type=0x01000400)
    assert window._binning_widget._binnings == [(1, 1), (2, 2), (3, 3), (4, 4)]
    assert window._kl4040_tables is None and not hasattr(window, "_combo_shutter")
    assert HIGH_TABLE and LOW_TABLE
    window.close()


@pytest.mark.asyncio
async def test_window_is_sent_in_sensor_pixels_and_exposure_is_stopped_after_a_failed_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, driver = make_window(monkeypatch)
    monkeypatch.setattr(window, "_wait_for_frame", lambda t: None)

    def failing_read(size: int) -> None:
        raise ValueError("Could not fetch frame.")

    driver.read_exposure = failing_read  # type: ignore[method-assign]
    window._binning_widget.combo_binnings.setCurrentIndex(1)  # 2x2, the window widget is now 2048x2048 binned
    assert window._window_widget.values[2:] == (2048, 2048)

    with pytest.raises(ValueError, match="Could not fetch frame"):
        await window._expose_clicked(1)

    assert ("set_image_area", (0, 0, 4096, 4096)) in driver.calls  # full sensor, not a quarter of it
    assert driver.calls[-1] == ("stop_exposure", ())
    window.close()


@pytest.mark.asyncio
async def test_window_is_cut_from_a_full_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    import numpy as np

    window, driver = make_window(monkeypatch)
    monkeypatch.setattr(window, "_wait_for_frame", lambda t: None)
    frame = np.arange(4096 * 4096, dtype=np.uint32).reshape(4096, 4096).astype(np.uint16)
    driver.read_exposure = lambda size: frame  # type: ignore[method-assign]
    shown: list[Any] = []
    monkeypatch.setattr(window._data_display, "set_data", lambda hdu: shown.append(hdu))
    monkeypatch.setattr(gui, "make_header", lambda *args, **kwargs: gui.fits.Header())
    widget = window._window_widget
    widget.spin_left.setValue(100)
    widget.spin_top.setValue(200)
    widget.spin_width.setValue(1000)
    widget.spin_height.setValue(800)
    assert widget.values == (100, 200, 1000, 800)

    await window._expose_clicked(1)

    assert ("set_image_area", (0, 0, 4096, 4096)) in driver.calls  # never a narrow window
    assert shown[0].data.shape == (800, 1000)
    assert shown[0].data[0, 0] == frame[200, 100]
    window.close()
