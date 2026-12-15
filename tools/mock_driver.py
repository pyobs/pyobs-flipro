"""A simulated FLI camera for ``characterize.py --mock`` and the tests.

It has the methods of ``pyobs_flipro.fliprodriver.FliProDriver`` that the characterization uses. The physics are a
rough model: Poisson electrons from a steady light and from dark current, read noise, a bias, and the gain of each
image. Two modes: 0 delivers the merged image, 1 (HDR) also a low and a high gain image of 12 bit. None of the numbers
stands for the real camera.
"""

from dataclasses import dataclass
from typing import Any

import numpy as np

AMBIENT = 20.0
BIAS_ADU = 500
READ_NOISE_E = 3.0
LIGHT_E_PER_S = 20000.0
LIGHT_OFFSET_S = 5e-5  # every exposure collects this much more light than set (a rolling shutter timing offset)
FULL_WELL_E = 70000.0


@dataclass
class MockDevice:
    friendly_name: str = "Mock KL4040"
    serial_number: str = "MOCK0001"
    device_path: str = "/dev/mock"
    conn_type: str = "USB"
    vendor_id: int = 0
    prod_id: int = 0
    usb_speed: str = "SUPERSPEED"


def mock_devices() -> list[MockDevice]:
    return [MockDevice()]


class MockCaps:
    def __init__(self, width: int, height: int) -> None:
        self.uiMaxPixelImageWidth = width
        self.uiMaxPixelImageHeight = height
        self.uiBlackLevelMax = 255
        self.uiLowGain = 4
        self.uiHighGain = 4
        self.uiRowScanTime = 10000  # ns
        self.uiDummyPixelNum = 0
        self.uiPreFrameReferenceRows = 0
        self.uiPostFrameReferenceRows = 0


class MockDriver:
    GAINS = [1.0, 2.0, 4.0, 8.0]

    def __init__(self, device: Any = None, width: int = 128, height: int = 128, seed: int = 1) -> None:
        self.device = device or MockDevice()
        self.width, self.height = width, height
        self.rng = np.random.default_rng(seed)
        self.mode = 0
        self.gain = {0: 0, 1: 0}
        self.black = {0: 50, 1: 50}
        self.bins = (1, 1)
        self.exposure_ns = 0
        self.setpoint = AMBIENT + 5.0
        self.light = LIGHT_E_PER_S
        self.frame: dict[str, np.ndarray | None] = {}
        self.opened = False
        self.area = (0, 0, width, height)
        # a window narrower than the sensor breaks the real KL4040 after one frame, until it is closed and opened again
        self.broken = False

    # ---- connection ----
    def open(self) -> None:
        self.opened = True
        self.broken = False

    def close(self) -> None:
        self.opened = False

    def get_capabilities(self) -> MockCaps:
        return MockCaps(self.width, self.height)

    def get_device_version(self) -> dict[str, str]:
        return {"firmware": "mock", "fpga": "mock", "controller": "mock", "host_hardware": "0"}

    # ---- modes, gain, black level ----
    def get_mode_count(self) -> tuple[int, int]:
        return 2, self.mode

    def get_mode(self, index: int) -> str:
        return ["LDR", "HDR"][index]

    def get_modes(self) -> list[tuple[int, str]]:
        return [(i, self.get_mode(i)) for i in range(2)]

    def set_mode(self, index: int) -> None:
        if index not in (0, 1):
            raise ValueError("Could not set mode.")
        self.mode = index
        self.gain = {0: 0, 1: 0}  # a new mode resets the gains
        self.black = {0: 50, 1: 50}

    def get_hdr_enable(self) -> bool:
        return self.mode == 1

    def get_gain_table(self, table: int) -> list[tuple[float, int]]:
        return [(g, i) for i, g in enumerate(self.GAINS)]

    def get_gain_index(self, table: int) -> int:
        return self.gain[table]

    def set_gain_index(self, table: int, index: int) -> None:
        if not 0 <= index < len(self.GAINS):
            raise ValueError("Could not set gain index.")
        self.gain[table] = index

    def get_black_level(self, channel: int) -> int:
        return self.black[channel]

    def set_black_level(self, channel: int, value: int) -> None:
        if channel == 1 and self.mode == 0:
            raise ValueError("Could not set black level.")
        self.black[channel] = value

    def set_dummy_pixel_enable(self, enable: bool) -> None:
        pass

    def set_high_gain_only(self, enable: bool) -> None:
        pass

    # ---- frame ----
    def get_image_area(self) -> tuple[int, int, int, int]:
        return self.area

    def set_image_area(self, col: int, row: int, width: int, height: int) -> None:
        if width < 1 or height < 1 or col + width > self.width or row + height > self.height:
            raise ValueError("Could not set image area.")
        self.area = (col, row, width, height)

    def get_binning(self) -> tuple[int, int]:
        return self.bins

    def set_binning(self, x: int, y: int) -> None:
        if x not in (1, 2) or y not in (1, 2):
            raise ValueError("Could not set binning.")
        self.bins = (x, y)

    def get_exposure_time(self) -> int:
        return self.exposure_ns

    def set_exposure_time(self, exptime_ns: int) -> None:
        self.exposure_ns = max(int(exptime_ns), 10000)

    def get_frame_size(self) -> int:
        return self.area[2] * self.area[3] * 2

    def start_exposure(self) -> None:
        t = self.exposure_ns * 1e-9
        bx, by = self.bins
        shape = (self.area[3] // by, self.area[2] // bx)
        n = bx * by
        electrons = self.rng.poisson((self.light * (t + LIGHT_OFFSET_S) + self.dark_rate() * t) * n * np.ones(shape))
        electrons = np.minimum(electrons, FULL_WELL_E * n)
        gain = self.GAINS[self.gain[1]]
        gain_low = self.GAINS[self.gain[0]]

        def adu(e_per_adu: float, black: int, maxval: int) -> np.ndarray:
            noise = self.rng.normal(0.0, READ_NOISE_E * np.sqrt(n), shape)
            value = BIAS_ADU // (65536 // (maxval + 1)) + black + (electrons + noise) / e_per_adu
            return np.clip(np.round(value), 0, maxval).astype(np.uint16)

        self.frame = {"merged": adu(1.0 / gain, self.black[0], 65535), "low": None, "high": None}
        if self.mode == 1:
            self.frame["low"] = adu(16.0 / gain_low, self.black[1], 4095)
            self.frame["high"] = adu(16.0 / gain, self.black[0], 4095)

    def is_available(self) -> bool:
        return False  # as the real camera without an external trigger

    def stop_exposure(self) -> None:
        pass

    def read_exposure_unpacked(self, frame_size: int) -> dict[str, np.ndarray | None]:
        if self.broken:
            raise ValueError("Could not fetch frame.")
        if self.area[2] < self.width:
            self.broken = True
        return dict(self.frame)

    # ---- temperature ----
    def get_temperatures(self) -> tuple[float, float, float]:
        cooler = min(self.setpoint, AMBIENT)
        return AMBIENT, cooler + 2.0, cooler

    def get_sensor_temperature(self) -> int:
        """Raw count, not degC, like on the Kepler KL4040: -23 at 18.4, -88 at 10, -167 at 0 and -242 at -10 degC."""
        return round(7.7 * self.get_temperatures()[2] - 165.0)

    def get_temperature_set_point(self) -> float:
        return self.setpoint

    def set_temperature_set_point(self, temp: float) -> None:
        self.setpoint = float(temp)

    def get_cooler_duty_cycle(self) -> int:
        return int(np.clip((AMBIENT - self.get_temperatures()[2]) * 2.5, 0, 100))

    def dark_rate(self) -> float:
        """Dark current in e-/s per pixel, halving every 5 degC."""
        return 0.08 * 2.0 ** ((self.get_temperatures()[2] + 10.0) / 5.0)
