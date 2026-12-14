from __future__ import annotations

import asyncio
import logging
import math
import queue
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, TypeVar, cast

from pyobs.events import ModeChangedEvent
from pyobs.images import Image
from pyobs.interfaces import IAbortable, IBinning, ICamera, ICooling, IGain, IMode, ITemperatures, IWindow
from pyobs.interfaces.IBinning import Binning, BinningCapabilities, BinningState
from pyobs.interfaces.IGain import GainState
from pyobs.interfaces.IMode import ModeCapabilities, ModeState
from pyobs.interfaces.ITemperatures import SensorReading, TemperaturesState
from pyobs.interfaces.IWindow import WindowCapabilities, WindowState
from pyobs.mixins import CoolingRampMixin
from pyobs.modules.camera.basecamera import BaseCamera
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ExposureStatus
from pyobs.utils.frameheader import FrameSettings, make_frame_header

if TYPE_CHECKING:
    from .fliprodriver import DeviceCaps, DeviceInfo, FliProDriver

log = logging.getLogger(__name__)

_T = TypeVar("_T")

# FLIPRO SDK calls are blocking and are all made on one dedicated thread (see _SdkThread and
# _run_blocking). If the camera has gone unresponsive, they can hang indefinitely, so they're
# bounded with a timeout rather than let a single dead camera freeze the whole module.
_SDK_CALL_TIMEOUT = 5.0

# listing the devices and opening the camera take about 6 s on the Kepler KL4040.
_CONNECT_TIMEOUT = 30.0

# reading out a frame after exposure can take longer than the other SDK calls above.
_READOUT_TIMEOUT = 30.0


# Kepler KL4040: the SDK lists four modes, 0 and 1 are 1x1, 2 and 3 are 2x2, even is rolling reset, odd is global reset.
_SHUTTERS = ["Rolling reset", "Global reset"]
_KEPLER_MODES = 4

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


class _SdkThread:
    """One long-lived daemon thread that runs all SDK calls of a camera, one after the other.

    The SDK must be called from the thread that opened the camera: on the Kepler KL4040, stop_exposure() kills the
    whole process if the thread that opened the camera has ended and another thread makes the call. A daemon thread
    is used because a hung SDK call would otherwise block the interpreter at shutdown.
    """

    def __init__(self) -> None:
        self._queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()

    def submit(self, func: Callable[[], None]) -> None:
        """Queue a call, it runs after all calls queued before it."""
        with self._start_lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="flipro-sdk", daemon=True)
                self._thread.start()
        self._queue.put(func)

    def _run(self) -> None:
        while True:
            self._queue.get()()


class FliProCamera(
    CoolingRampMixin, BaseCamera, ICamera, IAbortable, IWindow, IBinning, ICooling, ITemperatures, IGain, IMode
):
    """A pyobs module for FLIPRO cameras."""

    __module__ = "pyobs_flipro"

    def __init__(
        self,
        setpoint: float,
        gain: float = 16.5,
        low_gain: float = 2.8,
        black_level: dict[int, int] | None = None,
        **kwargs: Any,
    ):
        """Initializes a new FliProCamera.

        The cooling setpoint is ramped by CoolingRampMixin, see its cooling_* options (cooling_rate_warm,
        cooling_rate_cool, cooling_ramp_step, ...).

        Mode, gains and black level are only controlled for cameras with the four modes of the Kepler KL4040.

        Args:
            setpoint: Cooling temperature setpoint that full_reset() cools to.
            gain: Default high gain (device 0 of IGain).
            low_gain: Default low gain (device 1 of IGain).
            black_level: Default black level per SDK mode (0 to 3), overrides the built-in values.
        """
        CoolingRampMixin.__init__(self, **kwargs)

        # variables
        self._driver: FliProDriver | None = None
        self._device: DeviceInfo | None = None
        self._caps: DeviceCaps | None = None
        self._temp_setpoint: float | None = setpoint

        # window, binning, and full frame
        self._full_frame = (0, 0, 0, 0)
        self._window = (0, 0, 0, 0)
        self._binning = (1, 1)

        # cooling state
        self._cooling_enabled = False

        # mode, gains and black level, only used if the camera has the Kepler modes (see _configure_modes)
        self._kepler = False
        self._default_gains = [float(gain), float(low_gain)]
        self._default_black_levels = {**_DEFAULT_BLACK_LEVELS, **(black_level or {})}
        self._shutter = 0
        self._gains = list(self._default_gains)
        self._black_level = self._default_black_levels[0]
        self._gain_tables: list[list[tuple[float, int]]] = [[], []]  # by pyobs gain device
        self._mode_names: list[str] = []
        self._settings_dirty = True  # mode, gains and black levels still have to be sent to the camera

        # runs all FLIPRO SDK calls, one after the other, on the same thread
        self._sdk_thread = _SdkThread()

        # background task for polling cooling/temperature
        self.add_background_task(self._poll_cooling)

    async def _run_blocking(self, func: Callable[[], object], timeout: float = _SDK_CALL_TIMEOUT) -> bool:
        """Run a blocking FLIPRO SDK call on the SDK thread, so a hung call can't freeze the module.

        Calls run one after the other. If a call hangs, the ones queued behind it time out as well.

        Returns:
            True if func completed within timeout, False if it's still running or queued in the background.

        Raises:
            The exception raised by func, if any.
        """
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()

        def _set(exc: BaseException | None) -> None:
            if future.done():
                return
            if exc is not None:
                future.set_exception(exc)
            else:
                future.set_result(None)

        def _wrapper() -> None:
            try:
                func()
            except BaseException as e:
                loop.call_soon_threadsafe(_set, e)
            else:
                loop.call_soon_threadsafe(_set, None)

        self._sdk_thread.submit(_wrapper)
        try:
            await asyncio.wait_for(future, timeout=timeout)
            return True
        except TimeoutError:
            return False

    async def _run_blocking_or_raise(self, func: Callable[[], _T], timeout: float = _SDK_CALL_TIMEOUT) -> _T:
        """Run a blocking FLIPRO SDK call in a thread, returning its result or re-raising what it raised.

        Unlike _run_blocking(), this also carries the callable's return value/exception back to the
        caller -- several FLIPRO calls here drive control flow via their return value or a raised
        ValueError (e.g. device lookup, exposure availability), which a bare fire-and-forget thread
        call would otherwise silently lose.
        """
        outcome: list[Any] = []

        def _wrapper() -> None:
            try:
                outcome.append(func())
            except BaseException as e:
                outcome.append(e)

        if not await self._run_blocking(_wrapper, timeout=timeout):
            raise TimeoutError(f"Timed out waiting for FLIPRO SDK call after {timeout}s.")
        value = outcome[0]
        if isinstance(value, BaseException):
            raise value
        return cast(_T, value)

    async def open(self) -> None:
        """Open module."""
        await BaseCamera.open(self)
        from .fliprodriver import FliProDriver

        def _connect() -> None:
            # list devices
            devices = FliProDriver.list_devices()
            if len(devices) == 0:
                raise ValueError("No camera found.")

            # open first one
            self._device = devices[0]
            self._log_device_info()
            log.info('Opening connection to "%s"...', self._device.friendly_name)
            self._driver = FliProDriver(self._device)
            try:
                self._driver.open()
            except ValueError as e:
                raise ValueError(f"Could not open FLIPRO camera: {e}")

            # get caps
            try:
                self._caps = self._driver.get_capabilities()
            except Exception:
                self._driver.close()
                self._driver = None
                raise
            self._log_capabilities()

            # store full frame from caps
            self._full_frame = (0, 0, self._caps.uiMaxPixelImageWidth, self._caps.uiMaxPixelImageHeight)

        await self._run_blocking_or_raise(_connect, timeout=_CONNECT_TIMEOUT)

        # get window and binning from driver
        def _get_window_binning() -> None:
            assert self._driver is not None
            self._window = self._driver.get_image_area()
            self._binning = self._driver.get_binning()

        await self._run_blocking_or_raise(_get_window_binning)
        await self._configure_modes()

        # publish capabilities and initial states
        await self.comm.set_capabilities(
            IWindow,
            WindowCapabilities(
                full_frame_x=self._full_frame[0],
                full_frame_y=self._full_frame[1],
                full_frame_width=self._full_frame[2],
                full_frame_height=self._full_frame[3],
            ),
        )
        await self.comm.set_state(
            IWindow, WindowState(x=self._window[0], y=self._window[1], width=self._window[2], height=self._window[3])
        )
        binnings = [Binning(x=1, y=1), Binning(x=2, y=2)]
        if not self._kepler:
            binnings += [Binning(x=3, y=3), Binning(x=4, y=4)]
        await self.comm.set_capabilities(IBinning, BinningCapabilities(binnings=binnings))
        await self.comm.set_state(IBinning, BinningState(x=self._binning[0], y=self._binning[1]))
        if self._kepler:
            await self.comm.register_event(ModeChangedEvent)
            await self.comm.set_capabilities(IMode, ModeCapabilities(modes={"Shutter": list(_SHUTTERS)}))
            await self._publish_settings()

    async def _configure_modes(self) -> None:
        """Read the modes and the gain tables, and switch on the mode, gain and black level control for a Kepler."""
        driver = self._driver
        assert driver is not None

        def _read() -> tuple[list[tuple[int, str]], list[list[tuple[float, int]]]]:
            modes = driver.get_modes()
            tables = [driver.get_gain_table(table) for _, table in _GAIN_DEVICES]
            return modes, tables

        try:
            modes, tables = await self._run_blocking_or_raise(_read)
        except Exception as e:
            log.warning(
                "Could not read the modes and gain tables, mode, gain and black level are not controlled: %s", e
            )
            return
        self._mode_names = [name for _, name in modes]
        log.info("Modes: %s", ", ".join(f"{i}: {name}" for i, name in modes))
        for (label, _), table in zip(_GAIN_DEVICES, tables):
            log.info("Gain table %s: %s", label, ", ".join(f"{g:g}" for g, _ in sorted(table)))
        if len(modes) != _KEPLER_MODES or any(len(t) == 0 for t in tables):
            log.warning(
                "Camera does not have the %d Kepler modes, mode, gain and black level are not controlled.",
                _KEPLER_MODES,
            )
            return
        self._gain_tables = tables
        self._kepler = True
        self._restore_defaults()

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
        await self.comm.set_state(IGain, GainState(gain=self._gains[0], offset=float(self._black_level)))
        await self.comm.set_state(IMode, ModeState(modes={"Shutter": _SHUTTERS[self._shutter]}))

    def _mode_changed(self) -> None:
        """A new mode comes with its own default black level, an explicit set_offset() holds until the next change."""
        black_level = self._default_black_levels[self._mode_index()]
        if black_level != self._black_level:
            log.info("Black level is set to %d for mode %d.", black_level, self._mode_index())
        self._black_level = black_level
        self._settings_dirty = True

    def _check_kepler(self) -> None:
        if not self._kepler:
            raise ValueError("The camera has no controllable modes and gains.")

    async def set_gain(self, gain: float, device: int = 0, **kwargs: Any) -> None:
        """Set the gain of one of the two converters.

        Args:
            gain: New gain, the closest value of the gain table is used.
            device: 0 for the high gain, 1 for the low gain.

        Raises:
            ValueError: If the device is unknown or the gain is outside of the table.
        """
        self._check_kepler()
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
        self._check_kepler()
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
        """Set the shutter mode, binning picks between the 1x1 and 2x2 modes.

        Args:
            mode: "Rolling reset" or "Global reset".
            group: Only "Shutter" exists, empty means the same.

        Raises:
            InvalidArgumentError: If the group or the mode is unknown, or the camera has no modes.
        """
        if not self._kepler:
            raise exc.InvalidArgumentError("The camera has no controllable modes.")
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
        if self._kepler:
            self._restore_defaults()
            await self._publish_settings()

    async def full_reset(self, **kwargs: Any) -> None:
        """Reset the device completely, including cooling."""
        await self.reset(**kwargs)
        if self._temp_setpoint is not None:
            await self.set_cooling(True, self._temp_setpoint)

    async def close(self) -> None:
        """Close the module."""
        await super().close()

        if self._driver is not None:
            driver = self._driver
            self._driver = None

            def _close() -> None:
                driver.close()

            try:
                if not await self._run_blocking(_close):
                    log.error("Timed out closing FLIPRO camera after %.1fs.", _SDK_CALL_TIMEOUT)
            except Exception:
                log.exception("Failed to close FLIPRO camera.")

    def _log_device_info(self) -> None:
        log.info("Device info:")
        log.info("  - Friendly Name: %s", self._device.friendly_name)
        log.info("  - Serial No:     %s", self._device.serial_number)
        log.info("  - Device Path:   %s", self._device.device_path)
        log.info("  - Conn Type:     %s", self._device.conn_type)
        log.info("  - Vendor ID:     %s", self._device.vendor_id)
        log.info("  - Prod ID:       %s", self._device.prod_id)
        log.info("  - USB Speed:     %s", self._device.usb_speed)

    def _log_capabilities(self) -> None:
        log.info("Capabilities:")
        log.info("  - Version:                    %s", self._caps.uiCapVersion)
        log.info("  - Device Type:                %s", self._caps.uiDeviceType)
        log.info("  - Max Pixel Image Width:      %s", self._caps.uiMaxPixelImageWidth)
        log.info("  - Max Pixel Image Height:     %s", self._caps.uiMaxPixelImageHeight)
        log.info("  - Available Pixel Depths:     %s", self._caps.uiAvailablePixelDepths)
        log.info("  - Binning Table Size:         %s", self._caps.uiBinningsTableSize)
        log.info("  - Black Level Max:            %s", self._caps.uiBlackLevelMax)
        log.info("  - Black Sun Max:              %s", self._caps.uiBlackSunMax)
        log.info("  - Low Gain:                   %s", self._caps.uiLowGain)
        log.info("  - High Gain:                  %s", self._caps.uiHighGain)
        log.info("  - Row Scan Time:              %s", self._caps.uiRowScanTime)
        log.info("  - Dummy Pixel Num:            %s", self._caps.uiDummyPixelNum)
        log.info("  - Horizontal Scan Invertable: %s", self._caps.bHorizontalScanInvertable)
        log.info("  - Vertical Scan Invertable:   %s", self._caps.bVerticalScanInvertable)
        log.info("  - NV Storage Available:       %s", self._caps.uiNVStorageAvailable)
        log.info("  - Pre Frame Reference Rows:   %s", self._caps.uiPreFrameReferenceRows)
        log.info("  - Post Frame Reference Rows:  %s", self._caps.uiPostFrameReferenceRows)
        log.info("  - Meta Data Size:             %s", self._caps.uiMetaDataSize)

    async def _expose(self, exposure_time: float, open_shutter: bool, abort_event: asyncio.Event) -> Image:
        """Actually do the exposure, should be implemented by derived classes.

        Args:
            exposure_time: The requested exposure time in seconds.
            open_shutter: Whether or not to open the shutter.
            abort_event: Event that gets triggered when exposure should be aborted.

        Returns:
            The actual image.

        Raises:
            GrabImageError: If exposure was not successful.
        """

        # check driver
        if self._driver is None:
            raise ValueError("No camera driver.")
        driver = self._driver

        # settings as they are when the exposure starts
        kepler = self._kepler
        settings_dirty = self._settings_dirty
        mode_index, gains, black_level = self._mode_index(), list(self._gains), self._black_level
        gain_indices = [_nearest_gain(t, g)[1] for t, g in zip(self._gain_tables, gains)] if kepler else []

        def _start() -> int:
            # mode first, then gains and black level, which the mode may reset
            if kepler and settings_dirty:
                log.info("Set mode %d, gains %s and black level %d.", mode_index, gains, black_level)
                driver.set_mode(mode_index)
                for (_, table), index in zip(_GAIN_DEVICES, gain_indices):
                    driver.set_gain_index(table, index)
                driver.set_black_level(0, black_level)
                driver.set_black_level(1, black_level)

            # set binning
            log.info("Set binning to %dx%d.", self._binning[0], self._binning[1])
            driver.set_binning(*self._binning)

            # set window, size is given in unbinned pixels
            width = int(math.floor(self._window[2]) / self._binning[0])
            height = int(math.floor(self._window[3]) / self._binning[1])
            log.info(
                "Set window to %dx%d (binned %dx%d) at %d,%d.",
                self._window[2],
                self._window[3],
                width,
                height,
                self._window[0],
                self._window[1],
            )
            driver.set_image_area(self._window[0], self._window[1], self._window[2], self._window[3])

            # set exposure time
            driver.set_exposure_time(int(exposure_time * 1e9))

            # calculate frame size
            frame_size = driver.get_frame_size()

            # start exposure
            driver.start_exposure()
            return frame_size

        # get date obs
        log.info(
            "Starting exposure with %s shutter for %.2f seconds...", "open" if open_shutter else "closed", exposure_time
        )
        date_obs = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")

        frame_size = await self._run_blocking_or_raise(_start)
        if (
            kepler
            and settings_dirty
            and (mode_index, gains, black_level)
            == (
                self._mode_index(),
                self._gains,
                self._black_level,
            )
        ):
            self._settings_dirty = False

        # wait exposure
        await self._wait_exposure(abort_event, exposure_time, open_shutter)

        # readout
        log.info("Exposure finished, reading out...")
        await self._change_exposure_status(ExposureStatus.READOUT)

        def _readout() -> tuple[Any, float, float, float, float]:
            img = driver.read_exposure(frame_size)
            driver.stop_exposure()
            temp = driver.get_sensor_temperature()
            cooler_duty = driver.get_cooler_duty_cycle()
            temp_set = driver.get_temperature_set_point()
            _, temp_base, _ = driver.get_temperatures()
            return img, temp, cooler_duty, temp_set, temp_base

        img, temp, cooler_duty, temp_set, temp_base = await self._run_blocking_or_raise(
            _readout, timeout=_READOUT_TIMEOUT
        )

        # create FITS image and set header
        image = Image(img)
        dev = driver.device
        image.header.update(
            make_frame_header(
                FrameSettings(
                    date_obs=date_obs,
                    exposure_time=exposure_time,
                    instrument=f"{dev.friendly_name} {dev.serial_number}",
                    binning=self._binning,
                    window=self._window,
                    temperature=temp,
                    base_temperature=temp_base,
                    cooler_power=cooler_duty,
                    setpoint=temp_set,
                    gain=gains[0] if kepler else None,
                    offset=float(black_level) if kepler else None,
                    data=img,
                )
            )
        )
        if kepler:
            image.header["FLI-MODE"] = (mode_index, "FLI sensor mode")
            image.header["FLI-LGAIN"] = (gains[1], "Low gain [GAIN is the high gain]")
            image.header["FLI-BLK"] = (black_level, "Black level of both channels")

        # biassec/trimsec
        self.set_biassec_trimsec(image.header, *self._full_frame)

        # return FITS image
        log.info("Readout finished.")
        return image

    async def _wait_exposure(self, abort_event: asyncio.Event, exposure_time: float, open_shutter: bool) -> None:
        """Wait for exposure to finish."""
        if self._driver is None:
            raise ValueError("No camera driver.")

        # is_available() stays False without an external trigger (seen on the Kepler KL4040), so it can't be
        # polled. Wait for the exposure time instead, and let the blocking read in _expose wait for the rest.
        # This waits on the event loop, so the SDK thread stays free for cooling polls and an abort.
        try:
            await asyncio.wait_for(abort_event.wait(), timeout=exposure_time)
            aborted = True
        except TimeoutError:
            aborted = False
        if aborted:
            # stop the capture even if the abort event was set without abort(), otherwise the camera keeps
            # capturing and the next frame fails
            try:
                await self._abort_exposure()
            except Exception:
                log.exception("Could not stop the exposure.")
            await self._change_exposure_status(ExposureStatus.IDLE)
            raise InterruptedError("Aborted exposure.")

    async def _abort_exposure(self) -> None:
        """Abort the running exposure."""
        if self._driver is None:
            raise ValueError("No camera driver.")
        await self._run_blocking_or_raise(self._driver.stop_exposure)

    async def set_window(self, left: int, top: int, width: int, height: int, **kwargs: Any) -> None:
        """Set the camera window.

        Args:
            left: X offset of window.
            top: Y offset of window.
            width: Width of window.
            height: Height of window.
        """
        self._window = (left, top, width, height)
        log.info("Setting window to %dx%d at %d,%d...", width, height, left, top)
        await self.comm.set_state(IWindow, WindowState(x=left, y=top, width=width, height=height))

    async def set_binning(self, x: int, y: int, **kwargs: Any) -> None:
        """Set the camera binning.

        Args:
            x: X binning.
            y: Y binning.
        """
        if self._kepler and (x, y) not in ((1, 1), (2, 2)):
            raise ValueError("Only 1x1 and 2x2 binning is possible.")
        self._binning = (x, y)
        log.info("Setting binning to %dx%d...", x, y)
        if self._kepler:
            self._mode_changed()
            await self._publish_settings()
        await self.comm.set_state(IBinning, BinningState(x=x, y=y))

    async def _set_cooling_hardware(self, enabled: bool, setpoint: float | None) -> None:
        if self._driver is None:
            raise ValueError("No camera driver.")
        driver = self._driver

        # the camera has no off switch, so cooling is disabled by setting the off temperature (or just above the
        # sensor, if that is warmer, so that the cooler does not cool below ambient)
        actual_setpoint = float(setpoint) if enabled and setpoint is not None else await self._off_value()

        def _set() -> None:
            driver.set_temperature_set_point(actual_setpoint)

        await self._run_blocking_or_raise(_set)
        self._cooling_enabled = enabled
        await self.comm.set_state(ICooling, self._cooling_state(None, enabled, actual_setpoint))

    async def _get_cooling_hardware(self) -> tuple[bool, float | None, int | None]:
        if self._driver is None:
            raise ValueError("No camera driver.")
        driver = self._driver

        def _get() -> tuple[float, float]:
            return driver.get_temperature_set_point(), driver.get_cooler_duty_cycle()

        setpoint, duty = await self._run_blocking_or_raise(_get)
        # a setpoint below the off temperature means that the cooler is on, e.g. after a restart of the module
        enabled = self._cooling_enabled or float(setpoint) < self._cooling_ramp.off_temperature
        return enabled, float(setpoint), round(duty)

    async def _off_value(self) -> float:
        """Setpoint that stands for "off": the off temperature, or just above the sensor if that is warmer."""
        try:
            sensor = await self._get_sensor_temperature()
        except Exception as e:
            log.warning("Could not read the sensor temperature for switching off: %s", e)
            sensor = None
        return self._cooling_ramp.off_setpoint(sensor)

    async def _get_sensor_temperature(self) -> float | None:
        if self._driver is None:
            raise ValueError("No camera driver.")
        driver = self._driver

        _, _, t_cooler = await self._run_blocking_or_raise(driver.get_temperatures)
        return float(t_cooler)

    async def _poll_cooling(self) -> None:
        """Background task: periodically reads cooling status and publishes ICooling and ITemperatures state."""
        failed = False
        while True:
            try:
                if self._driver is not None:
                    driver = self._driver

                    def _poll() -> tuple[float, float, tuple[Any, float, float]]:
                        setpoint = driver.get_temperature_set_point()
                        duty = driver.get_cooler_duty_cycle()
                        temps = driver.get_temperatures()
                        return setpoint, duty, temps

                    setpoint, duty, (_, t_base, t_cooler) = await self._run_blocking_or_raise(_poll)

                    await self.comm.set_state(
                        ICooling, self._cooling_state(round(duty), self._cooling_enabled, setpoint)
                    )
                    await self.comm.set_state(
                        ITemperatures,
                        TemperaturesState(
                            readings=[
                                SensorReading(name="CCD", value=t_cooler),
                                SensorReading(name="Base", value=t_base),
                            ]
                        ),
                    )
            except Exception as e:
                if not failed:
                    log.warning("Could not read the cooling status: %s", e)
                failed = True
            else:
                if failed:
                    log.info("Reading the cooling status works again.")
                failed = False
            await asyncio.sleep(10)


__all__ = ["FliProCamera"]
