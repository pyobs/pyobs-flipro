"""What is specific to the FLI Kepler KL4040, shared by the pyobs module and the GUI.

This module needs neither Qt nor pyobs. The settings were measured on one KL4040 (see the characterization folder).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .fliprodriver import FliProDriver

# FPRO_CAM_DEVICE_TYPE_GSENSE4040 in libflipro.h
DEVICE_TYPE = 0x01004040

# The SDK lists four modes: 0 and 1 are 1x1, 2 and 3 are 2x2, even is rolling reset, odd is global reset.
SHUTTERS = ["Rolling reset", "Global reset"]
MODE_COUNT = 4

# pyobs gain device index -> (label, SDK gain table). Device 0 is the high gain, the SDK lists the low gain first.
GAIN_DEVICES = (("high", 1), ("low", 0))

# black level per mode, measured at -10 degC: with 15680 the high image clips at zero in the 2x2 modes at gain 16.5.
# These are the levels of the high gain image. In 1x1 the same level on the low gain image leaves no step in the merged
# image, in 2x2 the low gain image needs a level of its own (about 15605, see README), which is not a default.
DEFAULT_BLACK_LEVELS = {0: 15680, 1: 15680, 2: 15800, 3: 15800}

# SDK black level channel of the low gain image (0, "LDR") and of the high gain image (1, "HDR")
LOW_CHANNEL, HIGH_CHANNEL = 0, 1

# a black level below this value clips the low image at zero in mode 0, measured at -10 degC
LOW_BLACK_LEVEL_WARN = 15600

# defaults of the gains in the order of GAIN_DEVICES
DEFAULT_GAINS = (16.5, 2.8)

# a low gain above this value clips the low image at the black level
LOW_GAIN_WARN = 6.0

# Detector values of the merged image at the default gains, by binning: e-/ADU, read noise [e-], full well [e-].
# Measured on KL3201222 at -10 degC (characterization README, flats with a high image ladder of 2026-12-14/15).
# The e-/ADU is the part of the merged image that follows the high image, the part above the switch has about 14%
# more (1.14 in 1x1). The full well is the lower of the two shutter modes. Other gains were not measured for the merged
# image, so they get no values.
DETECTOR = {1: (1.0, 3.75, 72000), 2: (2.45, 9.5, 146000)}


def detector_cards(mode: int, gains: list[float]) -> dict[str, tuple[Any, str]]:
    """DET-GAIN, DET-RON and DET-SATU of the merged image, empty for settings that were not characterised."""
    if any(abs(g - d) > 0.01 for g, d in zip(gains, DEFAULT_GAINS)):
        return {}
    e_per_adu, read_noise, full_well = DETECTOR[2 if mode >= 2 else 1]
    return {
        "DET-GAIN": (e_per_adu, "Detector gain [e-/ADU]"),
        "DET-RON": (read_noise, "Detector readout noise [e-]"),
        "DET-SATU": (full_well, "Detector saturation limit [e-]"),
    }


def is_kl4040(device_type: int) -> bool:
    """Whether the ``uiDeviceType`` of the capabilities is a KL4040."""
    return device_type == DEVICE_TYPE


def nearest_gain(table: list[tuple[float, int]], gain: float) -> tuple[float, int]:
    """Entry (gain, device index) of a gain table that is closest to the given gain.

    The device indices of the table are not in the order of the gains, so the table is searched by value.

    Raises:
        ValueError: If the gain is outside of the table.
    """
    values = [g for g, _ in table]
    if not values or gain < min(values) or gain > max(values):
        raise ValueError(f"Gain {gain} is outside of the table ({min(values, default=0)} to {max(values, default=0)}).")
    return min(table, key=lambda entry: abs(entry[0] - gain))


def mode_index(shutter: int, binning: int) -> int:
    """SDK mode for the shutter (index in SHUTTERS) and the binning in x (1 or 2)."""
    return shutter + (2 if binning == 2 else 0)


def read_modes_and_tables(driver: FliProDriver) -> tuple[list[tuple[int, str]], list[list[tuple[float, int]]]]:
    """Read the modes and the gain tables, in the order of GAIN_DEVICES.

    Raises:
        ValueError: If the camera does not have four modes and two gain tables.
    """
    modes = driver.get_modes()
    tables = [driver.get_gain_table(table) for _, table in GAIN_DEVICES]
    if len(modes) != MODE_COUNT or any(len(t) == 0 for t in tables):
        raise ValueError(f"The KL4040 should have {MODE_COUNT} modes and two gain tables, it has {len(modes)} modes.")
    return modes, tables


def window_crop(
    window: tuple[int, int, int, int], binning: tuple[int, int], sensor: tuple[int, int]
) -> tuple[tuple[int, int, int, int], tuple[slice, slice]]:
    """Crop of a full binned frame for a window.

    A KL4040 stops delivering frames after it has read one with a window narrower than the sensor, until it is closed
    and opened again (measured on one camera). So the camera is always sent the full sensor as the window, and the
    window is cut out of the frame afterwards.

    Args:
        window: Left, top, width and height in unbinned sensor pixels.
        binning: Binning in x and y.
        sensor: Width and height of the sensor in unbinned pixels.

    Returns:
        The window as it is delivered, which differs from the given one only where the binning does not divide it
        (left, top, width and height in unbinned pixels), and the rows and columns of the full binned frame.

    Raises:
        ValueError: If the window is empty or not inside the sensor.
    """
    left, top, width, height = window
    if width < 1 or height < 1 or left < 0 or top < 0 or left + width > sensor[0] or top + height > sensor[1]:
        raise ValueError(f"The window {window} is not inside the {sensor[0]}x{sensor[1]} sensor.")
    xbin, ybin = binning
    first_col, first_row = left // xbin, top // ybin
    cols, rows = max(width // xbin, 1), max(height // ybin, 1)
    delivered = (first_col * xbin, first_row * ybin, cols * xbin, rows * ybin)
    return delivered, (slice(first_row, first_row + rows), slice(first_col, first_col + cols))


def apply_settings(
    driver: FliProDriver,
    mode: int,
    gain_indices: list[int],
    black_level: int,
    black_level_low: int | None = None,
    sent: tuple[int, list[int], list[int]] | None = None,
) -> None:
    """Send mode, gains and black levels to the camera, in this order, because the mode resets the black level.

    With the settings that were sent last, only what differs is sent. A new mode resets gains and black levels, so
    then all of them are sent.

    Args:
        driver: The camera.
        mode: SDK mode, see mode_index().
        gain_indices: Device indices of the gains, in the order of GAIN_DEVICES.
        black_level: Black level of the high gain image, and of the low gain image if black_level_low is None.
        black_level_low: Black level of the low gain image.
        sent: Mode, gain indices and black levels (high, low) that the camera has, or None if unknown.
    """
    black_levels = [black_level, black_level if black_level_low is None else black_level_low]
    everything = sent is None or sent[0] != mode
    if everything:
        driver.set_mode(mode)
    for i, ((_, table), index) in enumerate(zip(GAIN_DEVICES, gain_indices)):
        if everything or sent is not None and sent[1][i] != index:
            driver.set_gain_index(table, index)
    for i, channel in ((1, LOW_CHANNEL), (0, HIGH_CHANNEL)):
        if everything or sent is not None and sent[2][i] != black_levels[i]:
            driver.set_black_level(channel, black_levels[i])


def header_cards(
    mode: int, gains: list[float], black_level: int, black_level_low: int | None = None
) -> dict[str, tuple[Any, str]]:
    """Header cards besides GAIN (the high gain) and OFFSET (the black level), as key to (value, comment)."""
    return {
        "FLI-MODE": (mode, "FLI sensor mode"),
        "LOWGAIN": (gains[1], "Low gain [GAIN is the high gain]"),
        "FLI-BLK": (black_level, "Black level of the high gain image"),
        "FLI-BLKL": (black_level if black_level_low is None else black_level_low, "Black level of the low gain image"),
        **detector_cards(mode, gains),
    }
