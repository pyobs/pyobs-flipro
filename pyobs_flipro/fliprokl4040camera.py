from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from pyobs.events import ModeChangedEvent
from pyobs.interfaces import IGain, IMode
from pyobs.interfaces.IGain import GainCapabilities, GainDevice, GainState
from pyobs.interfaces.IMode import ModeCapabilities, ModeState
from pyobs.utils import exceptions as exc

from . import kl4040
from .fliprocamera import FliProCamera, _ExposureSetup
from .kl4040 import GAIN_DEVICES, LOW_GAIN_WARN, SHUTTERS, mode_index, nearest_gain

if TYPE_CHECKING:
    from .fliprodriver import FliProDriver

log = logging.getLogger(__name__)


class FliProKL4040Camera(FliProCamera, IGain, IMode):
    """A pyobs module for the FLI Kepler KL4040, which adds control of mode, gains and black level.

    The shutter mode (rolling or global reset) is the IMode group "Shutter", and the binning (1x1 or 2x2) picks the SDK
    mode. IGain device 0 is the high gain, device 1 the low gain, and each has its own offset, the black level of the
    image of that gain. The low gain image needs a level of its own in 2x2, see the README.
    """

    __module__ = "pyobs_flipro"

    def __init__(
        self,
        setpoint: float,
        gain: float = 16.5,
        low_gain: float = 2.8,
        black_level: dict[int, int] | None = None,
        black_level_low: dict[int, int] | None = None,
        **kwargs: Any,
    ):
        """Initializes a new FliProKL4040Camera.

        Args:
            setpoint: Cooling temperature setpoint that full_reset() cools to.
            gain: Default high gain (device 0 of IGain).
            low_gain: Default low gain (device 1 of IGain).
            black_level: Default black level of the high gain image per SDK mode (0 to 3), overrides the built-in
                values.
            black_level_low: Default black level of the low gain image per SDK mode, a mode without an entry uses the
                level of the high gain image. Changes the step of the merged image by about 17 ADU per ADU.
        """
        FliProCamera.__init__(self, setpoint, **kwargs)
        self._default_gains = [float(gain), float(low_gain)]
        self._default_black_levels = {**kl4040.DEFAULT_BLACK_LEVELS, **(black_level or {})}
        self._default_black_levels_low = dict(black_level_low or {})
        for name, levels in (("black_level", self._default_black_levels), ("black_level_low", black_level_low or {})):
            if not set(levels) <= set(range(kl4040.MODE_COUNT)) or not all(isinstance(v, int) for v in levels.values()):
                raise ValueError(f"{name} needs integer levels for the SDK modes 0 to {kl4040.MODE_COUNT - 1}.")
        self._shutter = 0
        self._gains = list(self._default_gains)
        self._black_levels = self._mode_black_levels(0)  # by pyobs gain device: high, low
        self._gain_tables: list[list[tuple[float, int]]] = [[], []]  # by pyobs gain device
        self._settings_dirty = True  # mode, gains and black levels still have to be sent to the camera

    def _binning_sizes(self) -> list[int]:
        return [1, 2]

    async def _on_connected(self) -> None:
        """Check that this is a KL4040, read the modes and gain tables, and publish mode and gain."""
        assert self._caps is not None and self._driver is not None
        driver = self._driver
        if not kl4040.is_kl4040(self._caps.uiDeviceType):
            raise ValueError(
                f"FliProKL4040Camera needs a Kepler KL4040 (device type {kl4040.DEVICE_TYPE:#x}), "
                f"the camera has {self._caps.uiDeviceType:#x}. Use FliProCamera."
            )

        modes, self._gain_tables = await self._run_blocking_or_raise(lambda: kl4040.read_modes_and_tables(driver))
        log.info("Modes: %s", ", ".join(f"{i}: {name}" for i, name in modes))
        for (label, _), table in zip(GAIN_DEVICES, self._gain_tables):
            log.info("Gain table %s: %s", label, ", ".join(f"{g:g}" for g, _ in sorted(table)))

        self._check_black_levels()
        self._restore_defaults()
        await self.comm.register_event(ModeChangedEvent)
        await self.comm.set_capabilities(IMode, ModeCapabilities(modes={"Shutter": list(SHUTTERS)}))
        await self.comm.set_capabilities(
            IGain,
            GainCapabilities(
                devices=[
                    GainDevice(label=label, values=sorted(g for g, _ in table))
                    for (label, _), table in zip(GAIN_DEVICES, self._gain_tables)
                ]
            ),
        )
        await self._publish_settings()

    def _mode_black_levels(self, mode: int) -> list[int]:
        """Default black levels of the high and the low gain image in a mode."""
        high = self._default_black_levels[mode]
        return [high, self._default_black_levels_low.get(mode, high)]

    def _check_black_levels(self) -> None:
        """Refuse default black levels outside of the range of the camera, warn about a low image that clips."""
        assert self._caps is not None
        maximum = self._caps.uiBlackLevelMax
        for mode in range(kl4040.MODE_COUNT):
            for device, level in enumerate(self._mode_black_levels(mode)):
                if not 0 <= level <= maximum:
                    raise ValueError(f"The black level {level} of mode {mode} is outside of 0 to {maximum}.")
                if device == 1 and level < kl4040.LOW_BLACK_LEVEL_WARN:
                    log.warning("Black level %d of the low gain image in mode %d may clip it at zero.", level, mode)

    def _restore_defaults(self) -> None:
        """Default mode (rolling reset, 1x1), gains and black level, to be sent with the next exposure."""
        self._shutter = 0
        self._binning = (1, 1)
        self._gains = [nearest_gain(t, g)[0] for t, g in zip(self._gain_tables, self._default_gains)]
        self._black_levels = self._mode_black_levels(0)
        self._settings_dirty = True

    def _mode_index(self) -> int:
        """SDK mode for the shutter and the binning."""
        return mode_index(self._shutter, self._binning[0])

    async def _publish_settings(self) -> None:
        await self.comm.set_state(
            IGain,
            GainState(
                gain=self._gains[0],
                offset=float(self._black_levels[0]),
                gains=list(self._gains),
                offsets=[float(level) for level in self._black_levels],
            ),
        )
        await self.comm.set_state(IMode, ModeState(modes={"Shutter": SHUTTERS[self._shutter]}))

    def _mode_changed(self) -> None:
        """A new mode comes with its own default black level, an explicit set_offset() holds until the next change."""
        black_levels = self._mode_black_levels(self._mode_index())
        if black_levels != self._black_levels:
            log.info("Black levels are set to %s for mode %d.", black_levels, self._mode_index())
        self._black_levels = black_levels
        self._settings_dirty = True

    def _exposure_setup(self) -> _ExposureSetup:
        """Mode first, then gains and black level, which the mode resets. Only sent when something changed."""
        mode, gains, black_levels = self._mode_index(), list(self._gains), list(self._black_levels)
        gain_indices = [nearest_gain(t, g)[1] for t, g in zip(self._gain_tables, gains)]
        settings = (mode, gains, black_levels)

        def _apply(driver: FliProDriver) -> None:
            log.info("Set mode %d, gains %s and black levels %s.", mode, gains, black_levels)
            kl4040.apply_settings(driver, mode, gain_indices, black_levels[0], black_levels[1])

        def _started() -> None:
            # a setting that changed during the exposure stays dirty
            if settings == (self._mode_index(), self._gains, self._black_levels):
                self._settings_dirty = False

        return _ExposureSetup(
            apply=_apply if self._settings_dirty else None,
            gain=gains[0],
            offset=float(black_levels[0]),
            header=kl4040.header_cards(mode, gains, black_levels[0], black_levels[1]),
            started=_started if self._settings_dirty else None,
        )

    def _hardware_window(
        self, window: tuple[int, int, int, int], binning: tuple[int, int]
    ) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int], tuple[slice, slice] | None]:
        """The camera always reads the full sensor and the window is cut out of the frame, see kl4040.window_crop()."""
        sensor = (self._full_frame[2], self._full_frame[3])
        delivered, crop = kl4040.window_crop(window, binning, sensor)
        return self._full_frame, delivered, crop

    async def set_window(self, left: int, top: int, width: int, height: int, **kwargs: Any) -> None:
        """Set the window, which is cut out of the full frame (see kl4040.window_crop()).

        Args:
            left: X offset of window.
            top: Y offset of window.
            width: Width of window.
            height: Height of window.

        Raises:
            ValueError: If the window is empty or not inside the sensor.
        """
        if self._full_frame[2] > 0:
            kl4040.window_crop((left, top, width, height), self._binning, (self._full_frame[2], self._full_frame[3]))
        await super().set_window(left, top, width, height, **kwargs)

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
        used, _ = nearest_gain(self._gain_tables[device], gain)
        if device == 1 and used > LOW_GAIN_WARN:
            log.warning("A low gain above %g clips the low gain image at the black level.", LOW_GAIN_WARN)
        self._gains[device] = used
        self._settings_dirty = True
        log.info("Set %s gain to %g.", GAIN_DEVICES[device][0], used)
        await self._publish_settings()

    async def set_offset(self, offset: float, device: int = 0, **kwargs: Any) -> None:
        """Set the black level of the image of one of the two gains.

        The black level of the low gain image moves the step of the merged image at the gain switch by about 17 ADU
        per ADU, the one of the high gain image hardly changes it.

        Args:
            offset: New black level, an integer from 0 to the maximum of the camera.
            device: 0 for the high gain image, 1 for the low gain image.

        Raises:
            ValueError: If the device is unknown or the offset is not an integer in the range of the camera.
        """
        if device not in (0, 1):
            raise ValueError(f"Unknown gain device {device}, only 0 (high) and 1 (low) exist.")
        maximum = self._caps.uiBlackLevelMax if self._caps is not None else 0
        if offset != int(offset) or not 0 <= offset <= maximum:
            raise ValueError(f"The black level must be an integer from 0 to {maximum}.")
        if device == 1 and offset < kl4040.LOW_BLACK_LEVEL_WARN:
            log.warning("A black level of %d may clip the low gain image at zero.", offset)
        self._black_levels[device] = int(offset)
        self._settings_dirty = True
        log.info("Set black level of the %s gain image to %d.", GAIN_DEVICES[device][0], self._black_levels[device])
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
        if mode not in SHUTTERS:
            raise exc.InvalidArgumentError(f"Invalid mode for group Shutter: {mode!r}")
        self._shutter = SHUTTERS.index(mode)
        self._mode_changed()
        await self._publish_settings()
        await self.comm.send_event(ModeChangedEvent("Shutter", mode))

    async def reset(self, **kwargs: Any) -> None:
        """Reset exposure settings, and mode, gains and black level to their defaults."""
        await super().reset(**kwargs)
        self._restore_defaults()
        await self._publish_settings()


__all__ = ["FliProKL4040Camera"]
