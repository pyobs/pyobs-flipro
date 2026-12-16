import asyncio
import logging
import sys
import time
from datetime import UTC, datetime
from typing import Any

import numpy as np
import qasync  # type: ignore[import-untyped]
from astropy.io import fits
from numpy.typing import NDArray
from pyobs.utils.frameheader import FrameSettings, make_frame_header
from pyobs.utils.gui.camera import BinningWidget, DataDisplayWidget, ExposeWidget, ExposureTimeWidget, ListPickerDialog
from pyobs.utils.gui.camera.windowingwidget import WindowingWidget
from PySide6 import QtCore, QtWidgets  # type: ignore[import-untyped]

from . import kl4040
from .fliprodriver import FliProDriver  # type: ignore[import-untyped]

log = logging.getLogger(__name__)


def make_header(
    driver: FliProDriver,
    date_obs: datetime,
    exposure_time: float,
    window: tuple[int, int, int, int],
    binning: tuple[int, int],
    data: NDArray[Any],
    gain: float | None = None,
    offset: float | None = None,
    cards: dict[str, tuple[Any, str]] | None = None,
) -> fits.Header:
    """Builds the FITS header for a frame, reading temperatures and cooling from the camera (blocking).

    Args:
        driver: Camera to read the settings from.
        date_obs: UTC time the exposure was started.
        exposure_time: Exposure time in seconds.
        window: Left, top, width and height of the window, as passed to the camera.
        binning: Binning in x and y.
        data: The frame.
        gain: Gain setting for the header.
        offset: Black level for the header.
        cards: More header cards, key to (value, comment).

    Returns:
        The header.
    """
    dev = driver.device
    _, temp_base, temp_cooler = driver.get_temperatures()  # get_sensor_temperature is not in degC on the KL4040
    header = make_frame_header(
        FrameSettings(
            date_obs=date_obs,
            exposure_time=exposure_time,
            instrument=f"{dev.friendly_name} {dev.serial_number}",
            binning=binning,
            window=window,
            temperature=temp_cooler,
            base_temperature=temp_base,
            cooler_power=driver.get_cooler_duty_cycle(),
            setpoint=driver.get_temperature_set_point(),
            gain=gain,
            offset=offset,
            data=data,
        )
    )
    for key, (value, comment) in (cards or {}).items():
        header[key] = (value, comment)
    return header


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, device_info) -> None:
        super().__init__()
        self.setWindowTitle("FLIPRO Camera")

        self._driver = FliProDriver(device_info)
        self._driver.open()
        caps = self._driver.get_capabilities()

        self._abort_event = asyncio.Event()

        # --- layout: controls on left, image on right ---
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        global_layout = QtWidgets.QHBoxLayout(central)

        controls = QtWidgets.QGroupBox("Controls")
        global_layout.addWidget(controls)
        layout = QtWidgets.QVBoxLayout(controls)

        self._sensor = (int(caps.uiMaxPixelImageWidth), int(caps.uiMaxPixelImageHeight))
        self._window_widget = WindowingWidget(caps.uiMaxPixelImageWidth, caps.uiMaxPixelImageHeight)
        layout.addWidget(self._window_widget)

        # a KL4040 has settings for mode, gains and black level, and only 1x1 and 2x2 binning
        self._kl4040_tables: list[list[tuple[float, int]]] | None = None
        if kl4040.is_kl4040(caps.uiDeviceType):
            try:
                _, self._kl4040_tables = kl4040.read_modes_and_tables(self._driver)
            except Exception:
                log.exception("Could not read the modes and gain tables, the KL4040 settings are not available.")
        # what the camera has been sent last, so the settings go out only when they change
        self._kl4040_sent: tuple[int, tuple[int, ...], int, int] | None = None

        binnings = [(1, 1), (2, 2)] if self._kl4040_tables is not None else [(1, 1), (2, 2), (3, 3), (4, 4)]
        self._binning_widget = BinningWidget(binnings)
        self._binning_widget.binning_changed.connect(self._window_widget.set_binning)
        layout.addWidget(self._binning_widget)

        if self._kl4040_tables is not None:
            layout.addWidget(self._make_kl4040_group(self._kl4040_tables, caps.uiBlackLevelMax))
            self._binning_widget.binning_changed.connect(self._kl4040_mode_changed)
            self._kl4040_mode_changed()

        self._exposure_time = ExposureTimeWidget()
        layout.addWidget(self._exposure_time)

        self._expose_widget = ExposeWidget()
        self._expose_widget.expose_clicked.connect(self._expose_clicked)
        self._expose_widget.abort_clicked.connect(self._abort_clicked)
        layout.addWidget(self._expose_widget)

        # temperature readout
        temp_group = QtWidgets.QGroupBox("Temperature")
        temp_layout = QtWidgets.QFormLayout(temp_group)
        self._label_ccd = QtWidgets.QLabel("—")
        self._label_base = QtWidgets.QLabel("—")
        self._label_setpoint = QtWidgets.QLabel("—")
        self._label_power = QtWidgets.QLabel("—")
        temp_layout.addRow("CCD:", self._label_ccd)
        temp_layout.addRow("Base:", self._label_base)
        temp_layout.addRow("Setpoint:", self._label_setpoint)
        temp_layout.addRow("Cooler:", self._label_power)
        layout.addWidget(temp_group)
        layout.addStretch()

        self._data_display = DataDisplayWidget()
        global_layout.addWidget(self._data_display)

        # periodic temperature refresh
        self._temp_timer = QtCore.QTimer()
        self._temp_timer.timeout.connect(self._refresh_temp)
        self._temp_timer.start(5000)
        self._refresh_temp()

    def _make_kl4040_group(self, tables: list[list[tuple[float, int]]], black_level_max: int) -> QtWidgets.QGroupBox:
        """Shutter, gains and black level of a KL4040, see kl4040.py."""
        group = QtWidgets.QGroupBox("KL4040 settings")
        form = QtWidgets.QFormLayout(group)

        self._combo_shutter = QtWidgets.QComboBox()
        self._combo_shutter.addItems(kl4040.SHUTTERS)
        self._combo_shutter.currentIndexChanged.connect(self._kl4040_mode_changed)
        form.addRow("Shutter:", self._combo_shutter)

        # the combo boxes show the gains of the tables by value, the device index of an entry is its data
        self._combo_gains: list[QtWidgets.QComboBox] = []
        for (label, _), table, default in zip(kl4040.GAIN_DEVICES, tables, kl4040.DEFAULT_GAINS):
            combo = QtWidgets.QComboBox()
            for gain, index in sorted(table):
                combo.addItem(f"{gain:g}", index)
            combo.setCurrentIndex(combo.findData(kl4040.nearest_gain(table, default)[1]))
            form.addRow(f"{label.capitalize()} gain:", combo)
            self._combo_gains.append(combo)

        self._spin_black_level = QtWidgets.QSpinBox()
        self._spin_black_level.setRange(0, black_level_max)
        form.addRow("Black level (high gain):", self._spin_black_level)
        self._spin_black_level_low = QtWidgets.QSpinBox()
        self._spin_black_level_low.setRange(0, black_level_max)
        self._spin_black_level_low.setToolTip("Moves the step of the merged image by about 17 ADU per ADU")
        form.addRow("Black level (low gain):", self._spin_black_level_low)
        return group

    def _kl4040_binning(self) -> int:
        return self._binning_widget._binnings[self._binning_widget.combo_binnings.currentIndex()][0]  # noqa: SLF001

    def _kl4040_mode(self) -> int:
        return kl4040.mode_index(self._combo_shutter.currentIndex(), self._kl4040_binning())

    def _kl4040_mode_changed(self, *_: Any) -> None:
        """A new mode comes with its own default black level."""
        level = kl4040.DEFAULT_BLACK_LEVELS[self._kl4040_mode()]
        self._spin_black_level.setValue(level)
        self._spin_black_level_low.setValue(level)

    def _send_kl4040_settings(self) -> tuple[float, float, dict[str, tuple[Any, str]]]:
        """Send mode, gains and black level to the camera if they changed, and return gain, offset and header cards."""
        mode = self._kl4040_mode()
        indices = [int(combo.currentData()) for combo in self._combo_gains]
        gains = [float(combo.currentText()) for combo in self._combo_gains]
        black_level, black_level_low = self._spin_black_level.value(), self._spin_black_level_low.value()
        key = (mode, tuple(indices), black_level, black_level_low)
        if key != self._kl4040_sent:
            kl4040.apply_settings(self._driver, mode, indices, black_level, black_level_low)
            self._kl4040_sent = key
        return gains[0], float(black_level), kl4040.header_cards(mode, gains, black_level, black_level_low)

    def _refresh_temp(self) -> None:
        try:
            _, t_base, t_cooler = self._driver.get_temperatures()
            setpoint = self._driver.get_temperature_set_point()
            duty = self._driver.get_cooler_duty_cycle()
            self._label_ccd.setText(f"{t_cooler:.1f} °C")
            self._label_base.setText(f"{t_base:.1f} °C")
            self._label_setpoint.setText(f"{setpoint:.1f} °C")
            self._label_power.setText(f"{duty:.0f} %")
        except Exception:
            pass

    @qasync.asyncSlot(int)  # type: ignore[misc]
    async def _expose_clicked(self, count: int) -> None:
        x, y, width, height = self._window_widget.values
        idx = self._binning_widget.combo_binnings.currentIndex()
        xbin, ybin = self._binning_widget._binnings[idx]  # noqa: SLF001

        # mode first, it comes with a binning
        gain, offset, cards = self._send_kl4040_settings() if self._kl4040_tables is not None else (None, None, {})
        # the window widget works in binned pixels, the camera wants the window in sensor pixels
        window = (x * xbin, y * ybin, width * xbin, height * ybin)
        area, crop = window, None
        if self._kl4040_tables is not None:
            # a KL4040 needs the full sensor as its window, the window is cut out of the frame
            window, crop = kl4040.window_crop(window, (xbin, ybin), self._sensor)
            area = (0, 0, *self._sensor)
        self._driver.set_binning(xbin, ybin)
        self._driver.set_image_area(*area)
        self._driver.set_exposure_time(int(self._exposure_time.value * 1e9))
        frame_size = self._driver.get_frame_size()

        loop = asyncio.get_running_loop()
        for i in range(count):
            if self._abort_event.is_set():
                break

            self._expose_widget.start_exposure(self._exposure_time.value)
            date_obs = datetime.now(UTC)
            self._driver.start_exposure()
            try:
                await loop.run_in_executor(None, self._wait_for_frame, self._exposure_time.value)
                data = self._driver.read_exposure(frame_size)
                if crop is not None:
                    data = np.ascontiguousarray(data[crop])
            finally:
                # also after a failed read, otherwise the camera keeps the exposure running
                self._driver.stop_exposure()
            header = make_header(
                self._driver,
                date_obs,
                self._exposure_time.value,
                window,
                (xbin, ybin),
                data,
                gain,
                offset,
                cards,
            )

            self._expose_widget.set_exposures_left(count - i - 1)
            self._data_display.set_data(fits.PrimaryHDU(data, header=header))
            self._refresh_temp()

        self._abort_event.clear()

    def _wait_for_frame(self, exposure_time: float) -> None:
        # is_available() stays False without an external trigger (Kepler KL4040), so wait for the exposure time
        # and let the blocking read_exposure wait for the rest
        time.sleep(exposure_time)

    @qasync.asyncSlot()  # type: ignore[misc]
    async def _abort_clicked(self) -> None:
        self._abort_event.set()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._temp_timer.stop()
        self._driver.close()
        super().closeEvent(event)


async def async_main(app: QtWidgets.QApplication) -> None:
    devices = FliProDriver.list_devices()
    if not devices:
        QtWidgets.QMessageBox.critical(None, "Error", "No FLIPRO camera found.")
        return

    if len(devices) > 1:
        picker = ListPickerDialog([d.friendly_name for d in devices])
        if picker.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        device = devices[picker.comboBox().currentIndex()]
    else:
        device = devices[0]

    app_close_event = asyncio.Event()
    app.aboutToQuit.connect(app_close_event.set)

    window = MainWindow(device)
    window.show()

    await app_close_event.wait()


def main() -> None:
    app = QtWidgets.QApplication(sys.argv)
    asyncio.run(async_main(app), loop_factory=qasync.QEventLoop)  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
