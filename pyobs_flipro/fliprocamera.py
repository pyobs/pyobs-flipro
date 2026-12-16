from __future__ import annotations

import asyncio
import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, TypeVar, cast

import numpy as np
from pyobs.images import Image
from pyobs.interfaces import IAbortable, IBinning, ICamera, ICooling, ITemperatures, IWindow
from pyobs.interfaces.IBinning import Binning, BinningCapabilities, BinningState
from pyobs.interfaces.ITemperatures import SensorReading, TemperaturesState
from pyobs.interfaces.IWindow import WindowCapabilities, WindowState
from pyobs.mixins import CoolingRampMixin
from pyobs.modules.camera.basecamera import BaseCamera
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


@dataclass
class _ExposureSetup:
    """What a camera model adds to one exposure, see FliProCamera._exposure_setup().

    Attributes:
        apply: Called with the driver on the SDK thread before the binning and window are set.
        gain: Gain for the FITS header.
        offset: Offset for the FITS header.
        header: More FITS header cards, key to (value, comment).
        started: Called on the event loop once the exposure has started.
    """

    apply: Callable[[FliProDriver], None] | None = None
    gain: float | None = None
    offset: float | None = None
    header: dict[str, tuple[Any, str]] = field(default_factory=dict)
    started: Callable[[], None] | None = None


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


class FliProCamera(CoolingRampMixin, BaseCamera, ICamera, IAbortable, IWindow, IBinning, ICooling, ITemperatures):
    """A pyobs module for FLIPRO cameras."""

    __module__ = "pyobs_flipro"

    def __init__(self, setpoint: float, **kwargs: Any):
        """Initializes a new FliProCamera.

        The cooling setpoint is ramped by CoolingRampMixin, see its cooling_* options (cooling_rate_warm,
        cooling_rate_cool, cooling_ramp_step, ...).

        Args:
            setpoint: Cooling temperature setpoint that full_reset() cools to.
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
        await self._on_connected()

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
        await self.comm.set_capabilities(
            IBinning, BinningCapabilities(binnings=[Binning(x=b, y=b) for b in self._binning_sizes()])
        )
        await self.comm.set_state(IBinning, BinningState(x=self._binning[0], y=self._binning[1]))

        # ICooling and ITemperatures have a state as well, which the module checks for at the end of its startup, so it
        # is published here and not only by the first run of the polling task
        try:
            await self._publish_cooling_status()
        except Exception as e:
            log.warning("Could not read the cooling status: %s", e)

    def _binning_sizes(self) -> list[int]:
        """Binning sizes offered, the same in x and y. A camera model with fewer can override this."""
        return [1, 2, 3, 4]

    async def _on_connected(self) -> None:
        """Called by open() once the camera is open and its window and binning are read, before capabilities are
        published. A camera model can check the camera and read more settings here, and raise if it does not fit."""

    def _hardware_window(
        self, window: tuple[int, int, int, int], binning: tuple[int, int]
    ) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int], tuple[slice, slice] | None]:
        """Called on the event loop at the start of each exposure with the window and binning that were set.

        Returns:
            The window that is sent to the camera, the window that the image shows (for the header) and the rows and
            columns to cut from the frame (None for the whole frame). Both windows are in unbinned sensor pixels.
            A camera model can send a different window to the camera and crop the frame. The default sends the window.
        """
        return window, window, None

    def _exposure_setup(self) -> _ExposureSetup:
        """Called on the event loop at the start of each exposure. A camera model returns what it needs sent to the
        camera and written to the header, with values as they are now (the settings may change during the exposure)."""
        return _ExposureSetup()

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

        setup = self._exposure_setup()
        area, window, crop = self._hardware_window(self._window, self._binning)

        def _start() -> int:
            # settings of the camera model
            if setup.apply is not None:
                setup.apply(driver)

            # set binning
            log.info("Set binning to %dx%d.", self._binning[0], self._binning[1])
            driver.set_binning(*self._binning)

            # set window, in unbinned pixels
            log.info(
                "Set window to %dx%d (binned %dx%d) at %d,%d%s.",
                window[2],
                window[3],
                window[2] // self._binning[0],
                window[3] // self._binning[1],
                window[0],
                window[1],
                "" if crop is None else f", read as {area[2]}x{area[3]} at {area[0]},{area[1]} and cropped",
            )
            driver.set_image_area(*area)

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
        if setup.started is not None:
            setup.started()

        # wait exposure
        await self._wait_exposure(abort_event, exposure_time, open_shutter)

        # readout
        log.info("Exposure finished, reading out...")
        await self._change_exposure_status(ExposureStatus.READOUT)

        def _readout() -> tuple[Any, float, float, float, float]:
            img = driver.read_exposure(frame_size)
            driver.stop_exposure()
            if crop is not None:
                img = np.ascontiguousarray(img[crop])  # copy, so that the full frame is freed
            cooler_duty = driver.get_cooler_duty_cycle()
            temp_set = driver.get_temperature_set_point()
            # the cooler temperature is in degC and is what the setpoint controls, FPROCtrl_GetSensorTemperature is not
            # in degC on the KL4040 (-242 at a setpoint of -10 degC)
            _, temp_base, temp = driver.get_temperatures()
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
                    window=window,
                    temperature=temp,
                    base_temperature=temp_base,
                    cooler_power=cooler_duty,
                    setpoint=temp_set,
                    gain=setup.gain,
                    offset=setup.offset,
                    data=img,
                )
            )
        )
        for key, (value, comment) in setup.header.items():
            image.header[key] = (value, comment)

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
        self._binning = (x, y)
        log.info("Setting binning to %dx%d...", x, y)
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
        return self._cooler_is_on(setpoint), float(setpoint), round(duty)

    def _cooler_is_on(self, setpoint: float) -> bool:
        """Whether the cooler is on: switched on by the module, or a setpoint below the off temperature, which the
        camera keeps after a restart of the module (then the ramp has nothing to write and the module never switches it
        on itself)."""
        return self._cooling_enabled or float(setpoint) < self._cooling_ramp.off_temperature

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

    async def _publish_cooling_status(self) -> None:
        """Reads cooling status and temperatures from the camera and publishes ICooling and ITemperatures state."""
        if self._driver is None:
            return
        driver = self._driver

        def _poll() -> tuple[float, float, tuple[Any, float, float]]:
            setpoint = driver.get_temperature_set_point()
            duty = driver.get_cooler_duty_cycle()
            temps = driver.get_temperatures()
            return setpoint, duty, temps

        setpoint, duty, (_, t_base, t_cooler) = await self._run_blocking_or_raise(_poll)

        await self.comm.set_state(ICooling, self._cooling_state(round(duty), self._cooler_is_on(setpoint), setpoint))
        await self.comm.set_state(
            ITemperatures,
            TemperaturesState(
                readings=[
                    SensorReading(name="CCD", value=t_cooler),
                    SensorReading(name="Base", value=t_base),
                ]
            ),
        )

    async def _poll_cooling(self) -> None:
        """Background task: periodically reads cooling status and publishes ICooling and ITemperatures state."""
        failed = False
        while True:
            try:
                await self._publish_cooling_status()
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
