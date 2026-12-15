"""Characterize a FLI Kepler (FLI PRO) camera.

Run with the lens capped (the camera has no shutter) and without any other program using the camera, e.g.::

    uv run python tools/characterize.py info
    uv run python tools/characterize.py bias
    uv run python tools/characterize.py readout
    uv run python tools/characterize.py pixels --no-cooling
    uv run python tools/characterize.py temperature --temperatures 10 0 -10
    uv run python tools/characterize.py flat    # lens uncapped, pointed at a steady, defocused light source
    uv run python tools/characterize.py short   # same light source
    uv run python tools/characterize.py report

Without a camera, ``--mock`` runs every step against a simulated camera (see ``tools/mock_driver.py``).

The script uses the Cython driver of pyobs-flipro (``pyobs_flipro.fliprodriver``). A *setting* is a sensor mode (modes
with HDR deliver a low gain and a high gain image besides the merged one), an index into the low and the high gain
table (device indices, see ``FPROSensor_GetGainTable``) and a black level. Every image the camera delivers (``merged``,
``low``, ``high``) is analysed on its own.

Steps:

* ``info``: write ``meta.json`` (device, versions, capabilities, modes, gain tables, defaults) and nothing else.
* ``bias``: bias level, read noise and clipping vs. setting (mode, gain indices), and vs. black level at the reference
  setting, from pairs of minimum exposures.
* ``blackchan``: bias level, read noise and clipping vs. the black level of each channel (LDR, HDR) separately, the
  other channel stays at the reference black level; levels from ``--black-levels``, modes from ``--modes``.
* ``readout``: time per full frame vs. mode and binning, and the read noise per binning.
* ``temperature``: read noise, dark current and hot pixels vs. sensor temperature. The setpoint is moved in steps of at
  most 2 degC/min and the camera is warmed up again afterwards.
* ``flat``: photon transfer curve from pairs of frames of a steady, roughly uniform light source (e.g. a wall): gain in
  e-/ADU, read noise in e-, full scale and linearity, for every setting and every image. The bias level comes from the
  fit of level vs. exposure time. A saturating frame at the start of every setting gives the full scale of each image.
  Every pair is written to ``flat_raw.jsonl`` when it is measured; ``--resume`` continues an interrupted setting with
  the missing exposures of the same ladder, if the temperature and the light did not change.
* ``short``: signal vs. exposure time from the shortest exposure up to 100 ms with a steady light source, to find an
  offset in the exposure time. A reference exposure is repeated between the points to follow the light.
* ``pixels``: temporal noise of every pixel from a stack of full-frame bias frames: the share of pixels with excess
  noise (random telegraph signal), fixed offsets, and how many of the noisy ones flip between two levels.
* ``report``: plots (in ``images/``) and a CSV file for every JSON lines file. Needs no camera.

Results are appended to JSON lines files in ``characterization/<model>/<serial number>/``, so a run can be repeated or
resumed. See ``characterization/README.md``.

Not checked on a camera yet (inferred from the SDK header, verify with the first runs): that the temperature of the
cooler (``get_temperatures``) is the sensor temperature, as the pyobs module assumes; which images a mode delivers;
the shortest exposure (the row scan time from the capabilities is used); that windows are not needed (full frames are
read and cropped here, because ``read_exposure`` fails on windows that do not have the full width of the sensor).
"""

import argparse
import csv
import json
import math
import sys
import time
from collections import Counter, deque
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from astropy.io import fits

Frames = dict[str, np.ndarray]

STAT_ROI = 2048  # central window for the noise numbers
CUTOUT = 512  # central cutouts saved as FITS files
RAMP_STEP_C = 1.0
RAMP_STEP_S = 30.0  # together: 2 degC/min
MAX_POWER = 95  # cooler duty cycle in percent
STABLE_RANGE_C = 0.2
STABLE_TIME_S = 30.0
POLL_S = 5.0  # temperature readings while waiting for a stable sensor
LIMIT_TIME_S = 120.0  # the cooler must be above MAX_POWER for this long before the series stops
TARGET_JITTER_C = 0.5

TEMPERATURES = [10, 0, -10]
AMBIENT_C = 20.0  # used if the camera has no valid ambient temperature, see --ambient
DARK_EXPOSURES = [60.0, 300.0]
MERGED_FULL_SCALE = 65535  # 16 bit, merged from two 12 bit converters (datasheet)
PLANE_FULL_SCALE = 4095  # the low and high images are 12 bit
MIN_EXPOSURE_S = 2e-5  # the KL4040 rounds exposures up to 20 us (measured), see Camera.min_exposure_s
DISCARD_MAX_S = 10.0  # the first frame after a change of the exposure time is only discarded up to this exposure
BLACKCHAN_LEVELS = list(range(15000, 16301, 200))  # black levels of the blackchan step
GAIN_POSITIONS = 6  # number of entries of each gain table that the bias and flat steps use by default
FLAT_POINTS = 12
FLAT_RANGE = (0.03, 0.85)  # fractions of full scale covered by the exposure ladder
FLAT_MAX_EXPOSURE_S = 20.0
FLAT_PROBE_FACTOR = 3.0  # the saturating frame uses this multiple of the longest exposure of the ladder
RESUME_MAX_LEVEL_CHANGE = 0.05  # a flat series is only resumed if the light is within this fraction of the first part
RESUME_MAX_TEMP_CHANGE_C = 1.5  # ... and the temperature within this range
LINEAR_MAX_FRACTION = 0.6  # bias and rate are fitted below this fraction of full scale
FIT_MAX_FRACTION = 0.75  # the photon transfer fit uses signals below this fraction of full scale
SHORT_EXPOSURES_S = [0.0, 1e-5, 2e-5, 5e-5, 1e-4, 2e-4, 5e-4, 1e-3, 2e-3, 5e-3, 1e-2, 2e-2, 5e-2, 0.1]
SHORT_REFERENCE_S = 0.01  # repeated between the points to follow the light source
SHORT_FRAMES = 5
SHORT_FIT_MIN_S = 0.001  # the exposure offset is fitted from exposures from here on
READOUT_FRAMES = 5
PIXEL_FRAMES = 60
PIXEL_SAMPLE = 100_000  # pixels whose full time series is kept to look for two-level (telegraph) behaviour
PIXEL_NOISY_FACTOR = 5.0  # a pixel is noisy if its temporal std is this many times the median

LOW_TABLE, HIGH_TABLE = 0, 1  # FPROGAINTABLE
LDR_CHANNEL, HDR_CHANNEL = 0, 1  # FPROBLACKADJUSTCHAN


class CoolerLimit(Exception):
    """The cooler cannot reach the requested temperature."""


@dataclass(frozen=True)
class Setting:
    """Sensor mode, entries of the gain tables (device indices) and black level; None where the camera has none."""

    mode: int
    gain_low: int | None
    gain_high: int | None
    black: int | None
    black_hdr: int | None = None  # black level of the HDR channel if it differs from ``black``

    @property
    def label(self) -> str:
        suffix = "" if self.black_hdr is None else f"_BH{self.black_hdr}"
        return f"m{self.mode}_L{self.gain_low}_H{self.gain_high}_B{self.black}{suffix}"


class Camera:
    def __init__(
        self, driver: Any, info: Any, min_exposure_s: float | None = None, ambient: float | None = None
    ) -> None:
        self.driver = driver
        self.info = info
        driver.open()
        self.caps = driver.get_capabilities()
        self.width, self.height = int(self.caps.uiMaxPixelImageWidth), int(self.caps.uiMaxPixelImageHeight)
        driver.set_image_area(0, 0, self.width, self.height)
        driver.set_binning(1, 1)
        self.setup_errors: dict[str, str] = {}
        for name, call in (
            ("dummy_pixels", lambda: driver.set_dummy_pixel_enable(False)),
            ("high_gain_only", lambda: driver.set_high_gain_only(False)),
        ):
            try:
                call()
            except ValueError as e:
                self.setup_errors[name] = str(e)
        self.version = driver.get_device_version()
        self.api_version = self._api_version()
        # the row scan time is the shortest exposure of a rolling shutter (inferred)
        row_s = float(self.caps.uiRowScanTime) * 1e-9
        self.min_exposure_s = min_exposure_s if min_exposure_s is not None else max(row_s, MIN_EXPOSURE_S)
        # the ambient temperature of the camera reads -59.9 degC on the KL4040, so it is only used if it is plausible
        reading = float(driver.get_temperatures()[0])
        self.ambient = ambient if ambient is not None else reading if -20.0 < reading < 50.0 else AMBIENT_C
        self._cooler_on = float(driver.get_temperature_set_point()) < self.ambient - 1.0

        count, current = driver.get_mode_count()
        self.modes: dict[int, dict[str, Any]] = {}
        for index, name in driver.get_modes():
            driver.set_mode(index)
            self.modes[index] = {"name": name, "hdr": bool(driver.get_hdr_enable())}
        driver.set_mode(current)
        self.tables: dict[str, list[tuple[float, int]]] = {
            "low": self._table(LOW_TABLE),
            "high": self._table(HIGH_TABLE),
        }
        self.current: Setting | None = self.read_setting()
        self.default = self.current
        self._fresh = True
        self._last_exposure: float | None = None
        self.exposure_actual_s = 0.0

    @staticmethod
    def _api_version() -> str | None:
        try:
            from pyobs_flipro.fliprodriver import FliProDriver

            return str(FliProDriver.get_api_version())
        except Exception:
            return None

    def _table(self, table: int) -> list[tuple[float, int]]:
        try:
            return list(self.driver.get_gain_table(table))
        except ValueError:
            return []

    def _optional(self, call: Any) -> int | None:
        try:
            return int(call())
        except ValueError:
            return None

    def read_setting(self) -> Setting:
        d = self.driver
        return Setting(
            mode=int(d.get_mode_count()[1]),
            gain_low=self._optional(lambda: d.get_gain_index(LOW_TABLE)) if self.tables["low"] else None,
            gain_high=self._optional(lambda: d.get_gain_index(HIGH_TABLE)) if self.tables["high"] else None,
            black=self._optional(lambda: d.get_black_level(LDR_CHANNEL)),
        )

    def hdr(self, setting: Setting) -> bool:
        return bool(self.modes[setting.mode]["hdr"])

    def apply(self, setting: Setting) -> None:
        d = self.driver
        cur = self.current
        new_mode = cur is None or cur.mode != setting.mode
        if new_mode:
            d.set_mode(setting.mode)
        if setting.gain_low is not None and (new_mode or cur is None or cur.gain_low != setting.gain_low):
            d.set_gain_index(LOW_TABLE, setting.gain_low)
        if setting.gain_high is not None and (new_mode or cur is None or cur.gain_high != setting.gain_high):
            d.set_gain_index(HIGH_TABLE, setting.gain_high)
        if setting.black is not None and (
            new_mode or cur is None or (cur.black, cur.black_hdr) != (setting.black, setting.black_hdr)
        ):
            d.set_black_level(LDR_CHANNEL, setting.black)
            if self.hdr(setting):
                try:
                    d.set_black_level(HDR_CHANNEL, setting.black if setting.black_hdr is None else setting.black_hdr)
                except ValueError:
                    pass  # not supported on all devices
        if new_mode or cur != setting:
            self._fresh = True
        self.current = setting

    def describe(self, setting: Setting) -> dict[str, Any]:
        """The setting with the values behind the device indices, for the records."""
        values = {i: g for g, i in self.tables["low"]}
        values_high = {i: g for g, i in self.tables["high"]}
        return {
            **asdict(setting),
            "label": setting.label,
            "mode_name": self.modes[setting.mode]["name"],
            "hdr": self.hdr(setting),
            "gain_low_value": values.get(setting.gain_low) if setting.gain_low is not None else None,
            "gain_high_value": values_high.get(setting.gain_high) if setting.gain_high is not None else None,
        }

    def _wait(self, exposure_s: float) -> None:
        """Wait for the exposure. is_available() stays False without an external trigger, so the read blocks instead."""
        time.sleep(exposure_s)

    def _clean(self, raw: dict[str, Any]) -> Frames:
        frames: Frames = {}
        for name, data in raw.items():
            if data is None:
                continue
            if data.ndim != 2:
                raise RuntimeError(
                    f"The {name} image has {data.size} pixels, expected {self.width}x{self.height} (binning 1). "
                    "See read_exposure_unpacked."
                )
            frames[name] = data
        if not frames:
            raise RuntimeError("The camera delivered no image.")
        return frames

    def _expose(self, exposure_s: float) -> Frames:
        d = self.driver
        d.set_exposure_time(int(round(max(exposure_s, 0.0) * 1e9)))
        self.exposure_actual_s = float(d.get_exposure_time()) * 1e-9
        size = d.get_frame_size()
        d.start_exposure()
        self._wait(exposure_s)
        try:
            raw = d.read_exposure_unpacked(size)
        finally:
            d.stop_exposure()
        return self._clean(raw)

    def grab(self, exposure_s: float) -> Frames:
        """Full frames of every image the camera delivers. The first frame after a change is discarded."""
        exposure_s = max(exposure_s, self.min_exposure_s)
        changed = self._last_exposure is None or exposure_s != self._last_exposure
        if self._fresh or (changed and exposure_s <= DISCARD_MAX_S):
            self._expose(exposure_s if exposure_s <= DISCARD_MAX_S else self.min_exposure_s)
        self._fresh = False
        self._last_exposure = exposure_s
        return self._expose(exposure_s)

    def timed_frames(self, n: int) -> list[tuple[float, float, Frames]]:
        """Exposure plus readout time, download time and frames of ``n`` minimum exposures."""
        d = self.driver
        d.set_exposure_time(int(round(self.min_exposure_s * 1e9)))
        frames = []
        for i in range(n + 1):  # the first frame after a change is discarded
            size = d.get_frame_size()
            t0 = time.time()
            d.start_exposure()
            self._wait(self.min_exposure_s)
            t1 = time.time()
            try:
                raw = d.read_exposure_unpacked(size)
            finally:
                d.stop_exposure()
            t2 = time.time()
            if i > 0:
                frames.append((t1 - t0, t2 - t1, self._clean(raw)))
        self._fresh = True
        return frames

    def temperature(self) -> float:
        """Temperature of the cooler as the pyobs module reports the sensor temperature (inferred)."""
        return float(self.driver.get_temperatures()[2])

    def temperatures(self) -> dict[str, float]:
        ambient, base, cooler = self.driver.get_temperatures()
        return {
            "ambient": float(ambient),
            "base": float(base),
            "cooler": float(cooler),
            "sensor": float(self.driver.get_sensor_temperature()),
        }

    def power(self) -> int:
        return int(self.driver.get_cooler_duty_cycle())

    def cooler_on(self) -> bool:
        return self._cooler_on

    def setpoint(self) -> float:
        return float(self.driver.get_temperature_set_point())

    def set_cooler(self, on: bool, target: int | None = None) -> None:
        # the camera has no off switch: off is a setpoint at ambient, or above the sensor if that is warmer
        if on:
            self.driver.set_temperature_set_point(float(self.setpoint() if target is None else target))
        else:
            self.driver.set_temperature_set_point(max(self.ambient, self.temperature()) + 1.0)
        self._cooler_on = on

    def close(self) -> None:
        self.driver.close()


class Output:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        (folder / "frames").mkdir(parents=True, exist_ok=True)
        (folder / "images").mkdir(exist_ok=True)

    def write(self, name: str, record: dict[str, Any]) -> None:
        with open(self.folder / f"{name}.jsonl", "a") as f:
            f.write(json.dumps(record) + "\n")

    def read(self, name: str) -> list[dict[str, Any]]:
        path = self.folder / f"{name}.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def save_cutout(self, name: str, data: np.ndarray, **header: Any) -> None:
        hdu = fits.PrimaryHDU(crop(data, CUTOUT))
        for key, value in header.items():
            hdu.header[key[:8].upper()] = value
        hdu.writeto(self.folder / "frames" / f"{name}.fits", overwrite=True)


def crop(data: np.ndarray, size: int = STAT_ROI) -> np.ndarray:
    h, w = min(size, data.shape[0]), min(size, data.shape[1])
    y, x = (data.shape[0] - h) // 2, (data.shape[1] - w) // 2
    return data[y : y + h, x : x + w]


def pair_stats(a: np.ndarray, b: np.ndarray) -> dict[str, float]:
    """Noise from the difference of two frames (removes fixed pattern), mean level, clipping."""
    d = a.astype(np.float64) - b.astype(np.float64)
    mad = 1.4826 * float(np.median(np.abs(d - np.median(d))))
    return {
        "mean": float((a.mean() + b.mean()) / 2),
        "median": float((np.median(a) + np.median(b)) / 2),
        "noise_std_adu": float(d.std() / math.sqrt(2)),
        "noise_mad_adu": mad / math.sqrt(2),
        "clipped_frac": float(((a == 0).mean() + (b == 0).mean()) / 2),
    }


def channel_stats(a: Frames, b: Frames) -> dict[str, dict[str, float]]:
    return {name: pair_stats(crop(a[name]), crop(b[name])) for name in a if name in b}


def bias_pair(cam: Camera, setting: Setting) -> tuple[Frames, Frames, dict[str, dict[str, float]]]:
    cam.apply(setting)
    a = cam.grab(0.0)
    b = cam.grab(0.0)
    return a, b, channel_stats(a, b)


def reference_channel(frames: Frames) -> str:
    return "merged" if "merged" in frames else sorted(frames)[0]


def wait_stable(cam: Camera, out: Output, target: int | None, label: str) -> None:
    """Wait until the sensor temperature stops changing (and has reached the target)."""
    history: deque[tuple[float, float]] = deque()
    high_since: float | None = None
    while True:
        now, temp, power = time.time(), cam.temperature(), cam.power()
        out.write("templog", {"time": now, "label": label, "temp": temp, "power": power, "target": target})
        history.append((now, temp))
        # keep slightly more than the required time, samples come every POLL_S
        while history and now - history[0][0] > STABLE_TIME_S + 5:
            history.popleft()
        temps = [t for _, t in history]
        full = now - history[0][0] >= STABLE_TIME_S * 0.9
        at_target = target is None or abs(float(np.mean(temps)) - target) <= 0.5
        # without a target (warm sensor) only a slow drift is needed
        tolerance = TARGET_JITTER_C if target is not None else 2.5 * STABLE_RANGE_C
        if full and at_target and max(temps) - min(temps) <= tolerance:
            return
        if target is None or power <= MAX_POWER or temp - target <= 1.0:
            high_since = None
        elif high_since is None:
            high_since = now
        if high_since is not None and now - high_since >= LIMIT_TIME_S:
            raise CoolerLimit(f"cooler at {power}% and sensor at {temp:.1f} degC, target {target} degC")
        print(f"  {label}: T={temp:.1f} degC power={power}% target={target}", flush=True)
        time.sleep(POLL_S)


def ramp_to(cam: Camera, out: Output, target: int) -> None:
    """Move the setpoint to the new value in steps, at most 2 degC/min."""
    current = round(cam.setpoint()) if cam.cooler_on() else round(cam.temperature())
    cam.set_cooler(True, current)
    while current != target:
        current += int(math.copysign(RAMP_STEP_C, target - current))
        cam.set_cooler(True, current)
        time.sleep(RAMP_STEP_S)
        out.write(
            "templog",
            {"time": time.time(), "label": "ramp", "temp": cam.temperature(), "power": cam.power(), "target": current},
        )


def warm_up(cam: Camera, out: Output, ambient: int) -> None:
    print(f"Warming up to {ambient} degC at 2 degC/min and switching the cooler off.", flush=True)
    if cam.cooler_on():
        ramp_to(cam, out, ambient)
    cam.set_cooler(False)


def settle(cam: Camera, out: Output, target_temp: int | None) -> None:
    if target_temp is None:
        if cam.cooler_on():
            print("Switching the cooler off and waiting for a stable sensor temperature.", flush=True)
            cam.set_cooler(False)
        wait_stable(cam, out, None, "warm")
    else:
        print(f"Cooling to {target_temp} degC ...", flush=True)
        ramp_to(cam, out, target_temp)
        wait_stable(cam, out, target_temp, f"stabilize {target_temp}")


def positions(table: list[tuple[float, int]], wanted: list[int] | None) -> list[int]:
    """Device indices of the table entries at the given positions, by default a few spread over the table."""
    if not table:
        return []
    if wanted is None:
        n = min(GAIN_POSITIONS, len(table))
        wanted = sorted({round(i * (len(table) - 1) / max(n - 1, 1)) for i in range(n)})
    return [table[p][1] for p in wanted if 0 <= p < len(table)]


def sweep_settings(
    cam: Camera, modes: list[int] | None, gain_positions: list[int] | None, default: Setting
) -> list[Setting]:
    """Settings that vary one gain table at a time: the high table in every mode, the low table in HDR modes."""
    settings: list[Setting] = []
    for mode in modes if modes is not None else sorted(cam.modes):
        base = replace(default, mode=mode)
        highs = positions(cam.tables["high"], gain_positions) or [base.gain_high]
        settings += [replace(base, gain_high=g) for g in highs]
        if cam.modes[mode]["hdr"]:
            lows = positions(cam.tables["low"], gain_positions)
            settings += [replace(base, gain_low=g) for g in lows if g != base.gain_low]
    unique: list[Setting] = []
    for s in settings:
        if s not in unique:
            unique.append(s)
    return unique


def run_bias(cam: Camera, out: Output, settings: list[Setting], black_levels: list[int], reference: Setting) -> None:
    settings = settings + [replace(reference, black=b) for b in black_levels if b != reference.black]
    for setting in settings:
        a, _, stats = bias_pair(cam, setting)
        record = {
            "time": time.time(),
            "temp": cam.temperature(),
            "setting": cam.describe(setting),
            "label": setting.label,
            "channels": stats,
        }
        out.write("bias", record)
        for name, s in stats.items():
            print(
                f"{setting.label} {name:6s} mean={s['mean']:8.1f} noise={s['noise_std_adu']:6.2f} ADU "
                f"clipped={s['clipped_frac']:.4f}",
                flush=True,
            )
        if setting.black == reference.black:
            for name, data in a.items():
                out.save_cutout(f"bias_{setting.label}_{name}", data, mode=setting.mode, temp=record["temp"])


def run_blackchan(cam: Camera, out: Output, modes: list[int], levels: list[int], reference: Setting) -> None:
    """Bias level, noise and clipping vs. the black level of each channel, the other channel stays at the reference."""
    for mode in modes:
        for channel in ("ldr", "hdr"):
            for level in levels:
                base = replace(reference, mode=mode)
                setting = replace(base, black=level) if channel == "ldr" else replace(base, black_hdr=level)
                _, _, stats = bias_pair(cam, setting)
                record = {
                    "time": time.time(),
                    "temp": cam.temperature(),
                    "setting": cam.describe(setting),
                    "label": setting.label,
                    "channel": channel,
                    "level": level,
                    "channels": stats,
                }
                out.write("blackchan", record)
                print(
                    f"{setting.label} {channel} {level}: "
                    + ", ".join(f"{n} mean={c['mean']:.1f} clip={c['clipped_frac']:.3f}" for n, c in stats.items()),
                    flush=True,
                )


def run_readout(cam: Camera, out: Output, settings: list[Setting], binnings: list[int]) -> None:
    """Time per full frame vs. mode and binning, and the read noise."""
    for setting in settings:
        cam.apply(setting)
        for bins in binnings:
            try:
                cam.driver.set_binning(bins, bins)
            except ValueError as e:
                print(f"  binning {bins} not possible: {e}", flush=True)
                continue
            try:
                frames = cam.timed_frames(READOUT_FRAMES)
            finally:
                cam.driver.set_binning(1, 1)
            exposure_s = float(np.median([f[0] for f in frames]))
            download_s = float(np.median([f[1] for f in frames]))
            a, b = frames[0][2], frames[1][2]
            noise = channel_stats(a, b)
            ref = reference_channel(a)
            record = {
                "time": time.time(),
                "setting": cam.describe(setting),
                "label": setting.label,
                "bins": bins,
                "width": a[ref].shape[1],
                "height": a[ref].shape[0],
                "exposure_s": exposure_s,
                "download_s": download_s,
                "frame_s": exposure_s + download_s,
                "usb_speed": getattr(cam.info, "usb_speed", None),
                "channels": noise,
            }
            out.write("readout", record)
            print(
                f"  {setting.label} bin={bins} {record['width']}x{record['height']}: exposure+readout "
                f"{exposure_s:.3f} s, download {download_s:.3f} s, noise={noise[ref]['noise_std_adu']:.2f} ADU",
                flush=True,
            )


def run_temperature(
    cam: Camera, out: Output, settings: list[Setting], temperatures: list[int], exposures: list[float]
) -> None:
    """Dark frames at every temperature; all settings (e.g. modes) are measured at each temperature, so that the
    cooler is ramped and stabilised only once per temperature."""
    ambient = round(cam.ambient)
    try:
        for target in temperatures:
            print(f"Cooling to {target} degC ...", flush=True)
            ramp_to(cam, out, target)
            try:
                wait_stable(cam, out, target, f"stabilize {target}")
            except CoolerLimit as e:
                print(f"Stopping the series: {e}", flush=True)
                out.write("temperature", {"time": time.time(), "target": target, "limit": str(e)})
                break
            for setting in settings:
                _, _, bias = bias_pair(cam, setting)
                for exposure in exposures:
                    da, db = cam.grab(exposure), cam.grab(exposure)
                    dark = channel_stats(da, db)
                    channels = {}
                    for name, d in dark.items():
                        hot = float((da[name] > np.median(da[name]) + 20 * bias[name]["noise_mad_adu"]).mean())
                        channels[name] = {
                            "bias_noise_adu": bias[name]["noise_std_adu"],
                            "bias_mean": bias[name]["mean"],
                            "dark_noise_adu": d["noise_std_adu"],
                            "dark_adu_per_s_mean": (d["mean"] - bias[name]["mean"]) / exposure,
                            "dark_adu_per_s_median": (d["median"] - bias[name]["median"]) / exposure,
                            "hot_frac": hot,
                        }
                    record = {
                        "target": target,
                        "temp": cam.temperature(),
                        "temps": cam.temperatures(),
                        "power": cam.power(),
                        "time": time.time(),
                        "setting": cam.describe(setting),
                        "label": setting.label,
                        "exposure": exposure,
                        "channels": channels,
                    }
                    out.write("temperature", record)
                    for name, data in da.items():
                        out.save_cutout(
                            f"dark_m{setting.mode}_T{target}_t{int(exposure)}_{name}",
                            data,
                            temp=record["temp"],
                            exptime=exposure,
                        )
                    for name, c in channels.items():
                        print(
                            f"{setting.label} T={record['temp']:.1f} t={exposure:.0f}s {name:6s} "
                            f"bias noise={c['bias_noise_adu']:.2f} ADU "
                            f"dark={c['dark_adu_per_s_mean']:.5f} ADU/s (mean) hot={c['hot_frac']:.5f}",
                            flush=True,
                        )
    finally:
        warm_up(cam, out, ambient)


def flat_ladder(cam: Camera, ref: str, bias_guess: float, full_scale: float = MERGED_FULL_SCALE) -> list[float]:
    """Exposure times (s) that cover FLAT_RANGE of the full scale of the reference image, from a probe of the light."""
    t = 0.01
    rate = 0.0
    for _ in range(5):
        level = float(np.median(crop(cam.grab(t)[ref])))
        rate = (level - bias_guess) / t
        if rate <= 0:
            raise SystemExit("No light on the sensor, check the lens cap and the light source.")
        if 0.2 * full_scale < level < 0.6 * full_scale:
            break
        t = float(np.clip(0.4 * (full_scale - bias_guess) / rate, cam.min_exposure_s, FLAT_MAX_EXPOSURE_S))
    levels = np.geomspace(*FLAT_RANGE, FLAT_POINTS) * (full_scale - bias_guess)
    exposures = [round(float(level / rate), 6) for level in levels]
    usable = [e for e in exposures if cam.min_exposure_s <= e <= FLAT_MAX_EXPOSURE_S]
    if len(usable) < FLAT_POINTS:
        print(f"  {len(usable)} of {FLAT_POINTS} exposures are within the camera limits.", flush=True)
    return usable


def flat_pair_raw(a: Frames, b: Frames, full_scale: dict[str, float]) -> dict[str, dict[str, float]]:
    """Moments of one pair of flat frames. All the fits are made later from these, see ``flat_records``."""
    channels = {}
    for name, fs in full_scale.items():
        ca, cb = crop(a[name]).astype(np.float64), crop(b[name]).astype(np.float64)
        d = ca - cb
        channels[name] = {
            "mean_a": float(ca.mean()),
            "mean_b": float(cb.mean()),
            "var_a": float(ca.var()),
            "var_b": float(cb.var()),
            "cov_ab": float(((ca - ca.mean()) * (cb - cb.mean())).mean()),
            "mad_diff_adu": 1.4826 * float(np.median(np.abs(d - np.median(d)))),
            "sat_frac": float(((ca >= fs).mean() + (cb >= fs).mean()) / 2),
            "max_adu": int(max(ca.max(), cb.max())),
        }
    return channels


def flat_records(plan: dict[str, Any], raws: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The ``flat`` records of one setting from its raw records: level = bias + rate * exposure is fitted in the
    linear regime (the intercept is the bias without a cap), the drift of the light between the two frames of a pair is
    taken out and the noise follows from the moments of the two frames."""
    full_scale = plan["full_scale"]
    exposures = np.array([r["exposure"] for r in raws])
    fits: dict[str, tuple[float, float]] = {}
    means: dict[str, np.ndarray] = {}
    for name in full_scale:
        means[name] = np.array([(r["channels"][name]["mean_a"] + r["channels"][name]["mean_b"]) / 2 for r in raws])
        low = means[name] < LINEAR_MAX_FRACTION * full_scale[name]
        if low.sum() < 3:
            low = np.ones_like(low)
        rate, bias_fit = np.polyfit(exposures[low], means[name][low], 1)
        fits[name] = (float(rate), float(bias_fit))

    records = []
    for i, raw in enumerate(raws):
        channels = {}
        for name, (rate, bias_fit) in fits.items():
            c = raw["channels"][name]
            ratio = (c["mean_a"] - bias_fit) / (c["mean_b"] - bias_fit)  # lamp drift between the two frames
            variance = c["var_a"] + ratio**2 * c["var_b"] - 2 * ratio * c["cov_ab"]  # of the scaled difference
            channels[name] = {
                "bias_fit": bias_fit,
                "rate_adu_s": rate,
                "signal_adu": float(means[name][i] - bias_fit),
                "variance_adu2": variance / 2,
                "variance_mad_adu2": (c["mad_diff_adu"] / math.sqrt(2)) ** 2,  # of the unscaled difference
                "drift_pct": float((ratio - 1) * 100),
                "sat_frac": c["sat_frac"],
                "max_adu": c["max_adu"],
                "nonlin_pct": float(
                    (means[name][i] - (bias_fit + rate * raw["exposure"])) / (rate * raw["exposure"]) * 100
                ),
            }
        records.append(
            {
                "time": raw["time"],
                "temp": raw["temp"],
                "setting": raw["setting"],
                "label": raw["label"],
                "exposure": raw["exposure"],
                "exposure_actual": raw["exposure_actual"],
                "plan_time": plan["time"],
                "channels": channels,
            }
        )
    return records


def flat_plan(cam: Camera, out: Output, setting: Setting) -> dict[str, Any] | None:
    """Ladder, full scale and a check of the light for one setting, stored in ``flat_plan.jsonl``."""
    _, _, bias = bias_pair(cam, setting)
    probe = cam.grab(cam.min_exposure_s)
    ref = reference_channel(probe)
    ladder = flat_ladder(cam, ref, bias[ref]["median"])
    # the high gain image saturates at a small fraction of the merged ladder, so it gets a ladder of its own; the fits
    # of every plane use the points below its own linear limit
    if "high" in probe and ref != "high" and "high" in bias:
        own = flat_ladder(cam, "high", bias["high"]["median"], PLANE_FULL_SCALE)
        if len(own) >= 4:
            print(f"  high plane: {len(own)} exposures from {own[0]:.6f} to {own[-1]:.4f} s", flush=True)
            ladder = ladder + own
        else:
            print(f"  high plane: only {len(own)} usable exposures, no ladder of its own.", flush=True)
    ladder = sorted(set(ladder))
    if len(ladder) < 4:
        print(f"{setting.label}: too few usable exposures, skipping.", flush=True)
        return None
    print(f"{setting.label}: {len(ladder)} exposures from {ladder[0]:.6f} to {ladder[-1]:.4f} s", flush=True)

    # a saturating frame gives the full scale of every image
    saturated = cam.grab(min(FLAT_PROBE_FACTOR * ladder[-1], FLAT_MAX_EXPOSURE_S))
    full_scale = {name: float(crop(data).max()) for name, data in saturated.items()}
    if full_scale.get("merged", MERGED_FULL_SCALE) < 0.9 * MERGED_FULL_SCALE:
        print(f"  the saturating frame reached only {full_scale['merged']:.0f} ADU in the merged image.", flush=True)
    now = time.time()
    out.write(
        "flat_full_scale",
        {"time": now, "setting": cam.describe(setting), "label": setting.label, "full_scale": full_scale},
    )
    check_exposure = ladder[len(ladder) // 2]
    plan = {
        "time": now,
        "temp": cam.temperature(),
        "setting": cam.describe(setting),
        "label": setting.label,
        "ref": ref,
        "ladder": ladder,
        "full_scale": full_scale,
        "bias_guess": bias[ref]["median"],
        "check_exposure": check_exposure,
        "check_signal": float(np.median(crop(cam.grab(check_exposure)[ref]))) - bias[ref]["median"],
    }
    out.write("flat_plan", plan)
    return plan


def flat_resume_check(cam: Camera, plan: dict[str, Any]) -> None:
    """Stops if the temperature or the light is not the one of the interrupted run: the two parts would not fit."""
    temp = cam.temperature()
    if abs(temp - plan["temp"]) > RESUME_MAX_TEMP_CHANGE_C:
        raise SystemExit(
            f"Cannot resume {plan['label']}: the camera is at {temp:.1f} degC, it was at {plan['temp']:.1f}."
        )
    signal = float(np.median(crop(cam.grab(plan["check_exposure"])[plan["ref"]]))) - plan["bias_guess"]
    change = signal / plan["check_signal"] - 1
    if abs(change) > RESUME_MAX_LEVEL_CHANGE:
        raise SystemExit(
            f"Cannot resume {plan['label']}: the light changed by {change * 100:+.0f}% since the first part. "
            "Run without --resume to start this setting again."
        )


def run_flat(cam: Camera, out: Output, settings: list[Setting], resume: bool = False) -> None:
    """Every exposure pair is written to ``flat_raw.jsonl`` when it is measured. With ``resume`` a setting that was
    interrupted continues with the missing exposures of its ladder, if the temperature and the light did not change."""
    for setting in settings:
        cam.apply(setting)
        plans = [r for r in out.read("flat_plan") if r["label"] == setting.label]
        plan = plans[-1] if resume and plans else None
        if plan is not None:
            if any(r.get("plan_time") == plan["time"] for r in out.read("flat")):
                print(f"{setting.label}: already complete, skipping.", flush=True)
                continue
            flat_resume_check(cam, plan)
        else:
            plan = flat_plan(cam, out, setting)
            if plan is None:
                continue
        ladder = plan["ladder"]
        raws = [r for r in out.read("flat_raw") if r["plan_time"] == plan["time"]]
        done = {r["exposure"] for r in raws}
        if done:
            print(f"{setting.label}: resuming, {len(done)} of {len(ladder)} exposures measured.", flush=True)
        for exposure in ladder:
            if exposure in done:
                continue
            a, b = cam.grab(exposure), cam.grab(exposure)
            raw = {
                "time": time.time(),
                "temp": cam.temperature(),
                "setting": cam.describe(setting),
                "label": setting.label,
                "plan_time": plan["time"],
                "exposure": exposure,
                "exposure_actual": cam.exposure_actual_s,
                "channels": flat_pair_raw(a, b, plan["full_scale"]),
            }
            out.write("flat_raw", raw)
            raws.append(raw)
            if exposure in (ladder[0], ladder[-1]):
                which = "low" if exposure == ladder[0] else "high"
                for name in plan["full_scale"]:
                    out.save_cutout(f"flat_{setting.label}_{name}_{which}", a[name], exptime=exposure)
            print(
                f"  {len(raws)}/{len(ladder)} t={exposure:9.6f}s "
                + " ".join(f"{n}: {(c['mean_a'] + c['mean_b']) / 2:8.1f} ADU" for n, c in raw["channels"].items()),
                flush=True,
            )

        by_exposure = {r["exposure"]: r for r in raws}
        for record in flat_records(plan, [by_exposure[e] for e in ladder]):
            out.write("flat", record)
            print(
                f"  t={record['exposure']:9.6f}s "
                + " ".join(
                    f"{n}: {c['signal_adu']:8.1f} ADU var={c['variance_adu2']:9.1f} nonlin={c['nonlin_pct']:+.2f}%"
                    for n, c in record["channels"].items()
                ),
                flush=True,
            )


def run_short(cam: Camera, out: Output, setting: Setting, reference_s: float = SHORT_REFERENCE_S) -> None:
    """Mean level of the central window vs. exposure time for short exposures, with a reference exposure between."""
    cam.apply(setting)
    min_s = cam.min_exposure_s

    def levels(frames: list[Frames]) -> dict[str, list[float]]:
        return {name: [float(crop(f[name]).mean()) for f in frames] for name in frames[0]}

    bias = {n: float(np.mean(v)) for n, v in levels([cam.grab(min_s) for _ in range(SHORT_FRAMES)]).items()}
    ref0 = {n: float(np.mean(v)) for n, v in levels([cam.grab(reference_s) for _ in range(2)]).items()}
    ref = "merged" if "merged" in bias else sorted(bias)[0]
    if ref0[ref] - bias[ref] <= 20:
        raise SystemExit("Too little light on the sensor, check the lens cap and the light source.")
    rate = (ref0[ref] - bias[ref]) / reference_s
    for exposure in SHORT_EXPOSURES_S:
        exposure = max(exposure, min_s)
        if bias[ref] + rate * exposure > 0.85 * MERGED_FULL_SCALE:
            print(f"  t={exposure:.6f}s skipped, would saturate", flush=True)
            continue
        frames = [cam.grab(exposure) for _ in range(SHORT_FRAMES)]
        actual = cam.exposure_actual_s
        lv = levels(frames)
        after = levels([cam.grab(reference_s) for _ in range(2)])
        record = {
            "time": time.time(),
            "temp": cam.temperature(),
            "setting": cam.describe(setting),
            "label": setting.label,
            "exposure": exposure,
            "exposure_actual": actual,
            "channels": {
                n: {
                    "level": float(np.mean(lv[n])),
                    "level_std": float(np.std(lv[n])),
                    "level_min_exposure": bias[n],
                    "ref_level": float(np.mean(after[n])),
                }
                for n in lv
            },
        }
        out.write("short", record)
        c = record["channels"][ref]
        print(
            f"  t={exposure:9.6f}s level={c['level']:9.2f} +- {c['level_std']:.2f} ADU "
            f"reference={c['ref_level'] - bias[ref]:8.1f} ADU",
            flush=True,
        )


def pixel_stats(
    sample: np.ndarray, s: np.ndarray, s2: np.ndarray, lo: np.ndarray, hi: np.ndarray, first: np.ndarray, n: int
) -> dict[str, Any]:
    """Statistics of the temporal noise of every pixel, from sums over ``n`` frames.

    ``sample`` has the time series (frames x pixels) of a random subset of pixels, ``first`` is the first frame.
    """
    mean = s / n
    std = np.sqrt(np.maximum((s2 - n * mean**2) / (n - 1), 0.0))
    level, med_std = float(np.median(mean)), float(np.median(std))
    record: dict[str, Any] = {
        "frames": n,
        "level": level,
        "std_median": med_std,
        "std_mean": float(std.mean()),
        "std_rms": float(np.sqrt((std**2).mean())),
        "std_percentiles": {str(q): float(v) for q, v in zip((1, 50, 99, 99.9), np.percentile(std, (1, 50, 99, 99.9)))},
        "noisy_frac": {str(k): float((std > k * med_std).mean()) for k in (1.25, 1.5, 2, 3, 5)},
        "offset_high": {str(a): int((mean > level + a).sum()) for a in (10, 20, 40)},
        "offset_low": {str(a): int((mean < level - a).sum()) for a in (10, 20, 40)},
    }
    # tails of a single frame, with a robust sigma (a Gaussian would give a few pixels at 5 sigma)
    sigma = 1.4826 * float(np.median(np.abs(first - np.median(first))))
    record["single_frame_tails"] = {
        str(k): {
            "high": int((first > np.median(first) + k * sigma).sum()),
            "low": int((first < np.median(first) - k * sigma).sum()),
        }
        for k in (5, 8, 20)
    }
    # noisy pixels of the sample: do they sit on two levels?
    sample_std = sample.std(axis=0, ddof=1)
    noisy = sample[:, sample_std > PIXEL_NOISY_FACTOR * med_std].astype(np.float64)
    two_level = 0
    for series in noisy.T:
        split = (series.min() + series.max()) / 2
        up, down = series[series > split], series[series <= split]
        share = min(len(up), len(down)) / len(series)
        if share < 0.1 or len(up) < 2 or len(down) < 2:
            continue
        pooled = math.sqrt((up.var(ddof=1) * (len(up) - 1) + down.var(ddof=1) * (len(down) - 1)) / (len(series) - 2))
        if pooled > 0 and (up.mean() - down.mean()) / pooled > 3:
            two_level += 1
    record["sample_noisy"] = int(noisy.shape[1])
    record["sample_noisy_two_level"] = two_level
    record["range_over_45adu"] = int(((hi.astype(np.int64) - lo) > 45).sum())
    return record


def run_pixels(
    cam: Camera, out: Output, settings: list[Setting], target_temp: int | None, channel: str, frames: int = PIXEL_FRAMES
) -> None:
    """Pixel noise statistics of one series of bias frames per setting; the sensor is settled and warmed up once."""
    ambient = round(cam.ambient)
    try:
        settle(cam, out, target_temp)
        for setting in settings:
            pixels_series(cam, out, setting, target_temp, channel, frames)
    finally:
        if target_temp is not None:
            warm_up(cam, out, ambient)


def pixels_series(
    cam: Camera, out: Output, setting: Setting, target_temp: int | None, channel: str, frames: int
) -> None:
    cam.apply(setting)
    height, width = cam.grab(0.0)[channel].shape  # the 2x2 modes give half the size of cam.height and cam.width
    rng = np.random.default_rng(1)
    index = rng.choice(width * height, min(PIXEL_SAMPLE, width * height), replace=False)
    s, s2 = np.zeros((height, width)), np.zeros((height, width))
    lo, hi = np.full((height, width), 65535, np.uint16), np.zeros((height, width), np.uint16)
    sample, first = [], None
    temp0 = cam.temperature()
    for _ in range(frames):
        data = cam.grab(0.0)[channel]
        x = data.astype(np.float64)
        s += x
        s2 += x * x
        lo, hi = np.minimum(lo, data), np.maximum(hi, data)
        sample.append(data.reshape(-1)[index])
        if first is None:
            first = x
    assert first is not None
    record: dict[str, Any] = {
        "time": time.time(),
        "target": target_temp,
        "temp": cam.temperature(),
        "temp_start": temp0,
        "power": cam.power(),
        "setting": cam.describe(setting),
        "label": setting.label,
        "channel": channel,
        **pixel_stats(np.array(sample), s, s2, lo, hi, first, frames),
    }
    out.write("pixels", record)
    print(
        f"T={record['temp']:.1f} degC {channel}: median pixel noise {record['std_median']:.2f} ADU, "
        f"rms {record['std_rms']:.2f}, "
        f"noisy (>{PIXEL_NOISY_FACTOR:.0f}x): {record['noisy_frac']['5']:.2e}, two-level in sample: "
        f"{record['sample_noisy_two_level']} of {record['sample_noisy']}",
        flush=True,
    )


def fit_gain(rows: list[dict[str, float]], weighted: bool = False) -> dict[str, float] | None:
    """Fit variance = read_noise^2 + g * signal. The slope g is ADU per electron.

    The variance of a variance estimate grows with the variance itself, so ``weighted`` uses weights of 1/variance.
    Without it a wide signal range makes the intercept (read noise) meaningless. With it the intercept is not reliable
    either, so take the read noise from the bias frames and the gain from this fit.
    """
    if len(rows) < 3:
        return None
    s = np.array([r["signal_adu"] for r in rows])
    v = np.array([r["variance_adu2"] for r in rows])
    w = 1.0 / v if weighted else np.ones_like(v)
    slope, intercept = np.polyfit(s, v, 1, w=w)
    residual = (v - (slope * s + intercept)) * w
    s_mean = np.sum(w**2 * s) / np.sum(w**2)
    err = float(np.sqrt(np.sum(residual**2) / max(len(s) - 2, 1) / np.sum(w**2 * (s - s_mean) ** 2)))
    return {
        "adu_per_e": float(slope),
        "e_per_adu": float(1.0 / slope) if slope > 0 else float("nan"),
        "slope_err": err,
        "read_noise_adu": float(math.sqrt(max(intercept, 0.0))),
        "signal_max_adu": float(s.max()),
    }


def flat_points(
    flat: list[dict[str, Any]], full_scale: dict[str, dict[str, float]], label: str, channel: str
) -> list[dict[str, float]]:
    """Points of the photon transfer curve that are usable for the fit: not saturated, below FIT_MAX_FRACTION."""
    fs = full_scale.get(label, {}).get(channel, MERGED_FULL_SCALE if channel == "merged" else None)
    rows = []
    for r in flat:
        c = r["channels"].get(channel)
        if r["label"] != label or c is None:
            continue
        if c["sat_frac"] == 0 and 0 < c["signal_adu"] <= FIT_MAX_FRACTION * (fs if fs else float("inf")):
            rows.append({"signal_adu": c["signal_adu"], "variance_adu2": c["variance_adu2"]})
    return rows


MERGED_SEGMENTS = ("merged_high", "merged_low")  # the merged image is linear in two parts, see merged_points
SEGMENT_MIN_POINTS = 5
SEGMENT_MAX_REL_ERR = 0.2


def merged_points(
    flat: list[dict[str, Any]], full_scale: dict[str, dict[str, float]], label: str, segment: str
) -> list[dict[str, float]]:
    """Points of the photon transfer curve of the merged image, in the part that follows the high or the low image.

    The camera merges the two images: at low signal the merged image follows the high gain image, at high signal the low
    gain image, and near the switch the variance jumps by orders of magnitude. One straight line does not fit that. The
    high part uses exposures where the high image is below the fit limit, the low part where it is at least half
    saturated (the exposures in between, with the switch, are left out).
    """
    fs_high = full_scale.get(label, {}).get("high")
    rows = []
    for r in flat:
        merged, high = r["channels"].get("merged"), r["channels"].get("high")
        if r["label"] != label or merged is None or high is None or merged["sat_frac"] != 0:
            continue
        if segment == "merged_high":
            ok = high["sat_frac"] == 0 and 0 < high["signal_adu"] <= FIT_MAX_FRACTION * (fs_high or float("inf"))
        else:
            ok = high["sat_frac"] >= 0.5 and 0 < merged["signal_adu"] <= FIT_MAX_FRACTION * MERGED_FULL_SCALE
        if ok:
            rows.append({"signal_adu": merged["signal_adu"], "variance_adu2": merged["variance_adu2"]})
    return rows


def default_gains(out: Output) -> tuple[Any, Any] | None:
    """Gain indices (low, high) of the camera's default setting, from meta.json."""
    try:
        d = json.loads((out.folder / "meta.json").read_text())["default_setting"]
        return d["gain_low"], d["gain_high"]
    except (OSError, KeyError, TypeError, ValueError):
        return None


def gains_of(flat: list[dict[str, Any]], label: str) -> tuple[Any, Any]:
    setting = next(r["setting"] for r in flat if r["label"] == label)
    return setting["gain_low"], setting["gain_high"]


def full_scale_table(out: Output) -> dict[str, dict[str, float]]:
    return {r["label"]: r["full_scale"] for r in out.read("flat_full_scale")}


def segment_ok(fit: dict[str, float], points: int) -> bool:
    """A fit of one part of the merged image counts if it has enough points and a small slope error."""
    gain = fit["e_per_adu"]
    return points >= SEGMENT_MIN_POINTS and math.isfinite(gain) and fit["slope_err"] * gain <= SEGMENT_MAX_REL_ERR


def full_well_e(fs: dict[str, dict[str, float]], label: str, channel: str, e_per_adu: float) -> float | None:
    if label not in fs or channel == "merged_high":
        return None  # the high part ends at the switch, not at full scale
    return fs[label].get("merged" if channel == "merged_low" else channel, 0) * e_per_adu


def gain_table(out: Output) -> list[dict[str, Any]]:
    """Gain, read noise and full scale per setting and image, from the flat and bias data."""
    flat, bias, fs = out.read("flat"), out.read("bias"), full_scale_table(out)
    rows = []
    for label in sorted({r["label"] for r in flat}):
        setting = next(r["setting"] for r in flat if r["label"] == label)
        channels = sorted({n for r in flat if r["label"] == label for n in r["channels"]})
        if "merged" in channels and "high" in channels:
            channels = [c for c in channels if c != "merged"] + list(MERGED_SEGMENTS)
        for channel in channels:
            segment = channel in MERGED_SEGMENTS
            points = merged_points(flat, fs, label, channel) if segment else flat_points(flat, fs, label, channel)
            fit = fit_gain(points, weighted=True)
            if fit is None or (segment and not segment_ok(fit, len(points))):
                continue
            noise_channel = "merged" if segment else channel
            noise = [
                b["channels"][noise_channel]["noise_std_adu"]
                for b in bias
                if b["label"] == label and noise_channel in b["channels"]
            ]
            if channel == "merged_low":
                noise = []  # the bias is in the high part
            read_noise_e = float(np.mean(noise)) * fit["e_per_adu"] if noise else None
            rows.append(
                {
                    "label": label,
                    "mode": setting["mode"],
                    "mode_name": setting["mode_name"],
                    "gain_low_value": setting["gain_low_value"],
                    "gain_high_value": setting["gain_high_value"],
                    "channel": channel,
                    "e_per_adu": fit["e_per_adu"],
                    "slope_err": fit["slope_err"],
                    "read_noise_adu_bias": float(np.mean(noise)) if noise else None,
                    "read_noise_e": read_noise_e,
                    "full_scale_adu": fs.get(label, {}).get("merged" if segment else channel),
                    "full_well_e": full_well_e(fs, label, channel, fit["e_per_adu"]),
                }
            )
    return rows


def export_csv(folder: Path) -> list[Path]:
    """Writes every JSON lines file in the folder as a CSV file of the same name.

    Nested values are flattened into columns named ``<key>_<subkey>``, lists are joined with spaces, and a ``utc``
    column is added in front if the records have a ``time``.
    """

    def flat(record: dict[str, Any], prefix: str = "") -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in record.items():
            if isinstance(value, dict):
                out.update(flat(value, f"{prefix}{key}_"))
            elif isinstance(value, list):
                out[f"{prefix}{key}"] = " ".join(str(v) for v in value)
            else:
                out[f"{prefix}{key}"] = value
        return out

    written = []
    for path in sorted(folder.glob("*.jsonl")):
        rows = [flat(json.loads(line)) for line in path.read_text().splitlines() if line.strip()]
        keys: list[str] = []
        for row in rows:
            if "time" in row:
                row["utc"] = datetime.fromtimestamp(row["time"], UTC).strftime("%Y-%m-%dT%H:%M:%S")
            keys += [k for k in row if k not in keys]
        if "utc" in keys:
            keys.remove("utc")
            keys.insert(0, "utc")
        csv_path = path.with_suffix(".csv")
        with open(csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=keys)
            writer.writeheader()
            writer.writerows(rows)
        written.append(csv_path)
    return written


def make_report(out: Output) -> None:
    """Draws the plots into ``images/`` and writes the CSV files, from the measured data."""
    import matplotlib  # type: ignore

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # type: ignore

    images = out.folder / "images"
    written: list[Path] = []

    def save(fig: Any, name: str) -> None:
        fig.savefig(images / name, dpi=110)
        plt.close(fig)
        written.append(images / name)

    bias, flat, temp, short = out.read("bias"), out.read("flat"), out.read("temperature"), out.read("short")
    temp = [r for r in temp if "channels" in r]
    fs = full_scale_table(out)
    channels = ["merged", "low", "high"]

    if bias:
        mode_of = {r["label"]: r["setting"]["mode"] for r in bias}
        labels = sorted(dict.fromkeys(r["label"] for r in bias), key=lambda label: mode_of[label])  # stable
        fig, axs = plt.subplots(3, 1, figsize=(max(14.0, 0.2 * len(labels)), 11), sharex=True)
        for name in channels:
            rows = [(labels.index(r["label"]), r["channels"][name]) for r in bias if name in r["channels"]]
            if not rows:
                continue
            x = [i for i, _ in rows]
            axs[0].plot(x, [c["mean"] for _, c in rows], "o", label=name)
            axs[1].plot(x, [c["noise_std_adu"] for _, c in rows], "o", label=name)
            axs[2].plot(x, [c["clipped_frac"] for _, c in rows], "o", label=name)
        for ax, label in zip(axs, ["bias level [ADU]", "read noise [ADU]", "clipped pixel fraction"], strict=True):
            ax.set_xticks(range(len(labels)), [label.split("_", 1)[1] for label in labels], rotation=90, fontsize=6)
            ax.tick_params(labelbottom=ax is axs[-1])
            ax.set_ylabel(label)
            ax.grid(alpha=0.3)
            first = {
                mode: next(i for i, label in enumerate(labels) if mode_of[label] == mode) for mode in mode_of.values()
            }
            for mode, i in first.items():
                if i > 0:
                    ax.axvline(i - 0.5, color="k", alpha=0.4)
                ax.text(i - 0.3, 1.01, f"mode {mode}", transform=ax.get_xaxis_transform(), fontsize=8)
        axs[0].set_yscale("log")
        axs[1].set_yscale("log")
        axs[0].legend()
        fig.tight_layout()
        save(fig, "bias.png")

    if flat:
        # one column per mode, the reference setting of the mode (the one with most exposures) with its images
        modes = sorted({r["setting"]["mode"] for r in flat})
        default = default_gains(out)
        fig, axs = plt.subplots(2, len(modes), figsize=(4.5 * len(modes), 8), squeeze=False)
        for col, mode in enumerate(modes):
            counts = Counter(r["label"] for r in flat if r["setting"]["mode"] == mode)
            at_default = {k: n for k, n in counts.items() if (gains_of(flat, k)) == default} or counts
            label = Counter(at_default).most_common(1)[0][0]
            for name in channels:
                rows = [r["channels"][name] for r in flat if r["label"] == label and name in r["channels"]]
                if not rows:
                    continue
                s = [max(c["signal_adu"], 0.1) for c in rows]
                (line,) = axs[0, col].loglog(s, [c["variance_adu2"] for c in rows], "o", ms=3, label=name)
                if name != "merged":  # the merged image jumps where the camera switches images
                    lin = sorted((c["signal_adu"], c["nonlin_pct"]) for c in rows if c["signal_adu"] > 0)
                    axs[1, col].semilogx(*zip(*lin, strict=True), "o-", ms=3, color=line.get_color(), label=name)
                parts = (name,) if name != "merged" else MERGED_SEGMENTS
                for part in parts:
                    good = (
                        merged_points(flat, fs, label, part) if name == "merged" else flat_points(flat, fs, label, name)
                    )
                    fit = fit_gain(good, weighted=True)
                    if fit is None or (name == "merged" and not segment_ok(fit, len(good))):
                        continue
                    positive = [
                        r["signal_adu"] for r in good if r["signal_adu"] > 0
                    ]  # the merged signal can be negative
                    if len(positive) < 2:
                        continue
                    xs = np.geomspace(min(positive), max(positive), 20)
                    axs[0, col].loglog(
                        xs, fit["adu_per_e"] * xs + fit["read_noise_adu"] ** 2, "-", color=line.get_color(), alpha=0.6
                    )
            axs[0, col].set_title(f"mode {mode}, {label.split('_', 1)[1]}", fontsize=9)
            axs[0, col].set_xlabel("signal [ADU]")
            axs[1, col].set_xlabel("signal [ADU]")
            axs[1, col].set_ylim(-20, 20)
        axs[0, 0].set_ylabel("noise variance of one frame [ADU^2]")
        axs[1, 0].set_ylabel("deviation from linear in exposure time [%]")
        for ax in axs.flat:
            ax.grid(alpha=0.3)
        axs[0, 0].legend(fontsize=8)
        fig.tight_layout()
        save(fig, "flat.png")
        rows = gain_table(out)
        if rows:
            path = out.folder / "gain_fit.csv"
            with open(path, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            written.append(path)

    if temp:
        fig, axs = plt.subplots(1, 3, figsize=(15, 4))
        for name in channels:
            rows = [r for r in temp if name in r["channels"]]
            if not rows:
                continue
            ts = sorted({r["target"] for r in rows})
            axs[0].plot(
                ts,
                [np.mean([r["channels"][name]["bias_noise_adu"] for r in rows if r["target"] == t]) for t in ts],
                "o-",
                label=name,
            )
            for e in sorted({r["exposure"] for r in rows}):
                sel = [r for r in rows if r["exposure"] == e]
                axs[1].plot(
                    [r["temp"] for r in sel],
                    [max(r["channels"][name]["dark_adu_per_s_mean"], 1e-6) for r in sel],
                    "o-",
                    label=f"{name} {e:.0f} s",
                )
                axs[2].plot(
                    [r["temp"] for r in sel],
                    [r["channels"][name]["hot_frac"] for r in sel],
                    "o-",
                    label=f"{name} {e:.0f} s",
                )
        axs[0].set_ylabel("read noise [ADU]")
        axs[1].set_yscale("log")
        axs[1].set_ylabel("dark signal, mean [ADU/s/pixel]")
        axs[2].set_yscale("log")
        axs[2].set_ylabel("hot pixel fraction")
        for ax in axs:
            ax.set_xlabel("sensor temperature [degC]" if ax is not axs[0] else "target [degC]")
            ax.grid(alpha=0.3)
        axs[0].legend()
        axs[1].legend(fontsize=6)
        fig.tight_layout()
        save(fig, "temperature.png")

    if short:
        labels = sorted(
            {r["label"] for r in short}, key=lambda lab: next(r["setting"]["mode"] for r in short if r["label"] == lab)
        )
        fig, axes = plt.subplots(2, len(labels), figsize=(4.2 * len(labels), 7.5), squeeze=False)
        for col, label in enumerate(labels):
            ax_level, ax_rate = axes[0][col], axes[1][col]
            for name in channels:
                rows = [r for r in short if r["label"] == label and name in r["channels"]]
                if len(rows) < 3:
                    continue
                t = np.array([r["exposure_actual"] or r["exposure"] for r in rows])
                level = np.array([r["channels"][name]["level"] for r in rows])
                bias_level = rows[0]["channels"][name]["level_min_exposure"]
                (line,) = ax_level.loglog(t * 1000, np.maximum(level - bias_level, 1e-3), "o-", ms=3, label=name)
                fit_rows = [r for r in rows if r["exposure"] >= SHORT_FIT_MIN_S]
                if len(fit_rows) >= 2:
                    rate, level0 = np.polyfit(
                        [r["exposure_actual"] or r["exposure"] for r in fit_rows],
                        [r["channels"][name]["level"] for r in fit_rows],
                        1,
                    )
                    print(
                        f"Short exposures, {label} {name}: exposure offset {(level0 - bias_level) / rate * 1e6:+.0f} us"
                    )
                    ax_level.loglog(
                        t * 1000, np.maximum(rate * t + level0 - bias_level, 1e-3), "--", color=line.get_color(), lw=0.8
                    )
                step = np.diff(t) > 0
                slope = np.diff(level)[step] / np.diff(t)[step]
                mid = np.sqrt(t[1:] * t[:-1])[step]
                if len(slope) and slope[-1] > 0:
                    ax_rate.semilogx(mid * 1000, slope / slope[-1], "o-", ms=3, color=line.get_color(), label=name)
            ax_level.set_title(label, fontsize=9)
            ax_level.set_xlabel("exposure time [ms]")
            ax_level.set_ylabel("level above bias [ADU]")
            ax_level.grid(alpha=0.3, which="both")
            ax_level.legend(fontsize=7, title="dashed: line from >= 1 ms", title_fontsize=7)
            ax_rate.axhline(1.0, color="gray", lw=0.8)
            ax_rate.set_ylim(-0.5, 1.5)
            ax_rate.set_xlabel("middle of the interval between two exposures [ms]")
            ax_rate.set_ylabel("rate / rate of the last interval")
            ax_rate.grid(alpha=0.3, which="both")
        fig.tight_layout()
        save(fig, "short.png")

    written += export_csv(out.folder)
    for path in written:
        print(f"Wrote {path}")


def find_report_folder(root: Path) -> Path:
    """The single unit folder (``<model>/<serial number>``) below ``root`` that has a ``meta.json``."""
    folders = sorted(p.parent for p in root.glob("*/*/meta.json"))
    if len(folders) != 1:
        found = ", ".join(str(f) for f in folders) or "none"
        raise SystemExit(f"Expected exactly one camera folder in {root}, found: {found}. Use --folder.")
    return folders[0]


def open_camera(args: argparse.Namespace) -> Camera:
    if args.mock:
        from mock_driver import LIGHT_E_PER_S, MockDriver, mock_devices  # type: ignore

        devices = mock_devices()
        driver: Any = MockDriver(devices[0])
        driver.light = LIGHT_E_PER_S if args.step in ("flat", "short") else 0.0  # the lens is capped otherwise
    else:
        from pyobs_flipro.fliprodriver import FliProDriver

        devices = FliProDriver.list_devices()
        if args.serial:
            devices = [d for d in devices if d.serial_number == args.serial]
        if not devices:
            raise SystemExit("No camera found.")
        driver = FliProDriver(devices[0])
    return Camera(driver, devices[0], args.min_exposure, args.ambient)


def write_meta(cam: Camera, out: Output) -> None:
    info = cam.info
    meta = {
        "friendly_name": info.friendly_name,
        "serial": info.serial_number,
        "connection": str(info.conn_type),
        "usb_speed": str(info.usb_speed),
        "vendor_id": info.vendor_id,
        "product_id": info.prod_id,
        "api_version": cam.api_version,
        "device_version": cam.version,
        "capabilities": vars(cam.caps),
        "min_exposure_s": cam.min_exposure_s,
        "modes": cam.modes,
        "gain_tables": cam.tables,
        "default_setting": cam.describe(cam.default) if cam.default else None,
        "ambient": cam.ambient,
        "temperatures": cam.temperatures(),
        "setup_errors": cam.setup_errors,
    }
    (out.folder / "meta.json").write_text(json.dumps(meta, indent=1, default=str))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "step", choices=["info", "bias", "blackchan", "readout", "temperature", "flat", "short", "pixels", "report"]
    )
    parser.add_argument("--mock", action="store_true", help="simulated camera, see tools/mock_driver.py")
    parser.add_argument("--resume", action="store_true", help="flat step: continue a setting that was interrupted")
    parser.add_argument("--serial", help="serial number of the camera, if more than one is connected")
    parser.add_argument("--out", default="characterization", help="root folder, results go to <out>/<model>/<serial>")
    parser.add_argument("--folder", type=Path, help="unit folder for the report step, if there is more than one")
    parser.add_argument("--modes", type=int, nargs="+", help="sensor modes for the bias, readout and flat steps")
    parser.add_argument("--gain-positions", type=int, nargs="+", help="positions in the gain tables, default a few")
    parser.add_argument("--black-levels", type=int, nargs="+", default=[], help="black levels for the bias step")
    parser.add_argument("--mode", type=int, help="mode of the reference setting (default: the mode the camera is in)")
    parser.add_argument("--gain-low", type=int, help="device index of the low gain table, reference setting")
    parser.add_argument("--gain-high", type=int, help="device index of the high gain table, reference setting")
    parser.add_argument("--black-level", type=int, help="black level, reference setting")
    parser.add_argument("--temperatures", type=int, nargs="+", default=TEMPERATURES)
    parser.add_argument("--dark-exposures", type=float, nargs="+", default=DARK_EXPOSURES)
    parser.add_argument("--target-temp", type=int, default=-10, help="cooler target for the pixels step in degC")
    parser.add_argument("--no-cooling", action="store_true", help="pixels step with the cooler off")
    parser.add_argument(
        "--reference", type=float, default=SHORT_REFERENCE_S, help="reference exposure in s, short step"
    )
    parser.add_argument("--binnings", type=int, nargs="+", default=[1, 2], help="binnings for the readout step")
    parser.add_argument("--frames", type=int, default=PIXEL_FRAMES, help="frames for the pixels step")
    parser.add_argument("--channel", default="merged", help="image for the pixels step")
    parser.add_argument("--ambient", type=float, help="room temperature in degC (default: from the camera, or 20)")
    parser.add_argument("--min-exposure", type=float, help="shortest exposure in s (default: row scan time)")
    args = parser.parse_args()

    if args.step == "report":
        # no camera needed, use the saved data
        make_report(Output(args.folder or find_report_folder(Path(args.out))))
        return

    cam = open_camera(args)
    name = str(cam.info.friendly_name).replace(" ", "_")
    out = Output(Path(args.out) / name / (cam.info.serial_number or "unknown_serial"))
    write_meta(cam, out)

    reference = cam.default
    assert reference is not None
    reference = replace(
        reference,
        mode=reference.mode if args.mode is None else args.mode,
        gain_low=reference.gain_low if args.gain_low is None else args.gain_low,
        gain_high=reference.gain_high if args.gain_high is None else args.gain_high,
        black=reference.black if args.black_level is None else args.black_level,
    )
    try:
        if args.step == "bias":
            run_bias(
                cam, out, sweep_settings(cam, args.modes, args.gain_positions, reference), args.black_levels, reference
            )
        elif args.step == "blackchan":
            run_blackchan(
                cam,
                out,
                args.modes if args.modes else [reference.mode],
                args.black_levels or BLACKCHAN_LEVELS,
                reference,
            )
        elif args.step == "readout":
            modes = args.modes if args.modes is not None else sorted(cam.modes)
            run_readout(cam, out, [replace(reference, mode=m) for m in modes], args.binnings)
        elif args.step == "flat":
            run_flat(cam, out, sweep_settings(cam, args.modes, args.gain_positions, reference), args.resume)
        elif args.step == "short":
            run_short(cam, out, reference, args.reference)
        elif args.step == "pixels":
            run_pixels(
                cam,
                out,
                [replace(reference, mode=m) for m in (args.modes if args.modes else [reference.mode])],
                None if args.no_cooling else args.target_temp,
                args.channel,
                args.frames,
            )
        elif args.step == "temperature":
            run_temperature(
                cam,
                out,
                [replace(reference, mode=m) for m in (args.modes if args.modes else [reference.mode])],
                args.temperatures,
                args.dark_exposures,
            )
    finally:
        cam.close()


if __name__ == "__main__":
    sys.exit(main())
