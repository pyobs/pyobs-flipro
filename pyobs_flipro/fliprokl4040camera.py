from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from pyobs.events import ModeChangedEvent
from pyobs.interfaces import IGain, IMode
from pyobs.interfaces.IGain import GainCapabilities, GainDevice, GainState
from pyobs.interfaces.IMode import ModeCapabilities, ModeState
from pyobs.utils import exceptions as exc

from .fliprocamera import FliProCamera, _ExposureSetup

if TYPE_CHECKING:
    from .fliprodriver import FliProDriver

log = logging.getLogger(__name__)

# FPRO_CAM_DEVICE_TYPE_GSENSE4040 in libflipro.h
_DEVICE_TYPE_KL4040 = 0x01004040

# The SDK lists four modes: 0 and 1 are 1x1, 2 and 3 are 2x2, even is rolling reset, odd is global reset.
_SHUTTERS = ["Rolling reset", "Global reset"]
_MODE_COUNT = 4

# pyobs gain device index -> (label, SDK gain table). Device 0 is the high gain, the SDK lists the low gain first.
_GAIN_DEVICES = (("high", 1), ("low", 0))

# black level per mode, measured at -10 degC: with 15680 the high image clips at zero in the 2x2 modes at gain 16.5.
_DEFAULT_BLACK_LEVELS = {0: 15680, 1: 15800, 2: 15800, 3: 15800}

# a low gain above this value clips the low image at the black level
_LOW_GAIN_WARN = 6.0


def _nearest_gain(table: list[tuple[float, int]], gain: float) -> tuple[float, int]:
    """Entry (gain, device index) of a gain table that is closest to the given gain.

    The device indices of the table are not in the order of the gains, so the table is searched by value.

    Raises:
        ValueError: If the gain is outside of the table.
    """
    values = [g for g, _ in table]
    if not values or gain < min(values) or gain > max(values):
        raise ValueError(f"Gain {gain} is outside of the table ({min(values, default=0)} to {max(values, default=0)}).")
    return min(table, key=lambda entry: abs(entry[0] - gain))


class FliProKL4040Camera(FliProCamera, IGain, IMode):
    """A pyobs module for the FLI Kepler KL4040, which adds control of mode, gains and black level.

    The shutter mode (rolling or global reset) is the IMode group "Shutter", and the binning (1x1 or 2x2) picks the SDK
    mode. IGain device 0 is the high gain, device 1 the low gain; the offset is the black level of both channels.
    """

    __module__ = "pyobs_flipro"

    def __init__(
        self,
        setpoint: float,
        gain: float = 16.5,
        low_gain: float = 2.8,
        black_level: dict[int, int] | None = None,
        **kwargs: Any,
    ):
        """Initializes a new FliProKL4040Camera.

        Args:
            setpoint: Cooling temperature setpoint that full_reset() cools to.
            gain: Default high gain (device 0 of IGain).
            low_gain: Default low gain (device 1 of IGain).
            black_level: Default black level per SDK mode (0 to 3), overrides the built-in values.
        """
        FliProCamera.__init__(self, setpoint, **kwargs)
        self._default_gains = [float(gain), float(low_gain)]
        self._default_black_levels = {**_DEFAULT_BLACK_LEVELS, **(black_level or {})}
        self._shutter = 0
        self._gains = list(self._default_gains)
        self._black_level = self._default_black_levels[0]
        self._gain_tables: list[list[tuple[float, int]]] = [[], []]  # by pyobs gain device
        self._settings_dirty = True  # mode, gains and black levels still have to be sent to the camera

    def _binning_sizes(self) -> list[int]:
        return [1, 2]

    async def _on_connected(self) -> None:
        """Check that this is a KL4040, read the modes and gain tables, and publish mode and gain."""
        assert self._caps is not None and self._driver is not None
        driver = self._driver
        if self._caps.uiDeviceType != _DEVICE_TYPE_KL4040:
            raise ValueError(
                f"FliProKL4040Camera needs a Kepler KL4040 (device type {_DEVICE_TYPE_KL4040:#x}), "
                f"the camera has {self._caps.uiDeviceType:#x}. Use FliProCamera."
            )

        def _read() -> tuple[list[tuple[int, str]], list[list[tuple[float, int]]]]:
            return driver.get_modes(), [driver.get_gain_table(table) for _, table in _GAIN_DEVICES]

        modes, self._gain_tables = await self._run_blocking_or_raise(_read)
        log.info("Modes: %s", ", ".join(f"{i}: {name}" for i, name in modes))
        for (label, _), table in zip(_GAIN_DEVICES, self._gain_tables):
            log.info("Gain table %s: %s", label, ", ".join(f"{g:g}" for g, _ in sorted(table)))
        if len(modes) != _MODE_COUNT or any(len(t) == 0 for t in self._gain_tables):
            raise ValueError(f"The KL4040 should have {_MODE_COUNT} modes and two gain tables, it has {len(modes)}.")

        self._restore_defaults()
        await self.comm.register_event(ModeChangedEvent)
        await self.comm.set_capabilities(IMode, ModeCapabilities(modes={"Shutter": list(_SHUTTERS)}))
        await self.comm.set_capabilities(
            IGain,
            GainCapabilities(
                devices=[
                    GainDevice(label=label, values=sorted(g for g, _ in table))
                    for (label, _), table in zip(_GAIN_DEVICES, self._gain_tables)
                ]
            ),
        )
        await self._publish_settings()

    def _restore_defaults(self) -> None:
        """Default mode (rolling reset, 1x1), gains and black level, to be sent with the next exposure."""
        self._shutter = 0
        self._binning = (1, 1)
        self._gains = [_nearest_gain(t, g)[0] for t, g in zip(self._gain_tables, self._default_gains)]
        self._black_level = self._default_black_levels[0]
        self._settings_dirty = True

    def _mode_index(self) -> int:
        """SDK mode for the shutter and the binning."""
        return self._shutter + (2 if self._binning[0] == 2 else 0)

    async def _publish_settings(self) -> None:
        await self.comm.set_state(
            IGain, GainState(gain=self._gains[0], offset=float(self._black_level), gains=list(self._gains))
        )
        await self.comm.set_state(IMode, ModeState(modes={"Shutter": _SHUTTERS[self._shutter]}))

    def _mode_changed(self) -> None:
        """A new mode comes with its own default black level, an explicit set_offset() holds until the next change."""
        black_level = self._default_black_levels[self._mode_index()]
        if black_level != self._black_level:
            log.info("Black level is set to %d for mode %d.", black_level, self._mode_index())
        self._black_level = black_level
        self._settings_dirty = True

    def _exposure_setup(self) -> _ExposureSetup:
        """Mode first, then gains and black level, which the mode resets. Only sent when something changed."""
        mode_index, gains, black_level = self._mode_index(), list(self._gains), self._black_level
        gain_indices = [_nearest_gain(t, g)[1] for t, g in zip(self._gain_tables, gains)]
        settings = (mode_index, gains, black_level)

        def _apply(driver: FliProDriver) -> None:
            log.info("Set mode %d, gains %s and black level %d.", mode_index, gains, black_level)
            driver.set_mode(mode_index)
            for (_, table), index in zip(_GAIN_DEVICES, gain_indices):
                driver.set_gain_index(table, index)
            driver.set_black_level(0, black_level)
            driver.set_black_level(1, black_level)

        def _started() -> None:
            # a setting that changed during the exposure stays dirty
            if settings == (self._mode_index(), self._gains, self._black_level):
                self._settings_dirty = False

        return _ExposureSetup(
            apply=_apply if self._settings_dirty else None,
            gain=gains[0],
            offset=float(black_level),
            header={
                "FLI-MODE": (mode_index, "FLI sensor mode"),
                "LOWGAIN": (gains[1], "Low gain [GAIN is the high gain]"),
                "FLI-BLK": (black_level, "Black level of both channels"),
            },
            started=_started if self._settings_dirty else None,
        )

    async def set_binning(self, x: int, y: int, **kwargs: Any) -> None:
        """Set the camera binning, 1x1 or 2x2, which also picks the SDK mode.

        Args:
            x: X binning.
            y: Y binning.

        Raises:
            ValueError: If the binning is not 1x1 or 2x2.
        """
        if (x, y) not in ((1, 1), (2, 2)):
            raise ValueError("Only 1x1 and 2x2 binning is possible.")
        await super().set_binning(x, y, **kwargs)
        self._mode_changed()
        await self._publish_settings()

    async def set_gain(self, gain: float, device: int = 0, **kwargs: Any) -> None:
        """Set the gain of one of the two converters.

        Args:
            gain: New gain, the closest value of the gain table is used.
            device: 0 for the high gain, 1 for the low gain.

        Raises:
            ValueError: If the device is unknown or the gain is outside of the table.
        """
        if device not in (0, 1):
            raise ValueError(f"Unknown gain device {device}, only 0 (high) and 1 (low) exist.")
        used, _ = _nearest_gain(self._gain_tables[device], gain)
        if device == 1 and used > _LOW_GAIN_WARN:
            log.warning("A low gain above %g clips the low gain image at the black level.", _LOW_GAIN_WARN)
        self._gains[device] = used
        self._settings_dirty = True
        log.info("Set %s gain to %g.", _GAIN_DEVICES[device][0], used)
        await self._publish_settings()

    async def set_offset(self, offset: float, device: int = 0, **kwargs: Any) -> None:
        """Set the black level, which is one setting for the whole camera.

        Args:
            offset: New black level, an integer from 0 to the maximum of the camera.
            device: Only 0 is accepted.

        Raises:
            ValueError: If the device is not 0 or the offset is not an integer in the range of the camera.
        """
        if device != 0:
            raise ValueError("The black level is one setting for the whole camera, only device 0 is accepted.")
        maximum = self._caps.uiBlackLevelMax if self._caps is not None else 0
        if offset != int(offset) or not 0 <= offset <= maximum:
            raise ValueError(f"The black level must be an integer from 0 to {maximum}.")
        self._black_level = int(offset)
        self._settings_dirty = True
        log.info("Set black level to %d.", self._black_level)
        await self._publish_settings()

    async def set_mode(self, mode: str, group: str = "", **kwargs: Any) -> None:
        """Set the shutter mode, the binning picks between the 1x1 and 2x2 modes.

        Args:
            mode: "Rolling reset" or "Global reset".
            group: Only "Shutter" exists, empty means the same.

        Raises:
            InvalidArgumentError: If the group or the mode is unknown.
        """
        if group not in ("", "Shutter"):
            raise exc.InvalidArgumentError(f"Invalid group: {group!r}")
        if mode not in _SHUTTERS:
            raise exc.InvalidArgumentError(f"Invalid mode for group Shutter: {mode!r}")
        self._shutter = _SHUTTERS.index(mode)
        self._mode_changed()
        await self._publish_settings()
        await self.comm.send_event(ModeChangedEvent("Shutter", mode))

    async def reset(self, **kwargs: Any) -> None:
        """Reset exposure settings, and mode, gains and black level to their defaults."""
        await super().reset(**kwargs)
        self._restore_defaults()
        await self._publish_settings()


__all__ = ["FliProKL4040Camera"]
