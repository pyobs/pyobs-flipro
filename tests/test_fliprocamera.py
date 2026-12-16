"""Unit tests for the non-hardware logic in FliProCamera: constructor defaults, the
window/binning setters, and the _run_blocking/_run_blocking_or_raise thread wrappers.

Hardware I/O (opening, exposing, reading out) is out of scope here.
"""

import asyncio
import threading
import time
from unittest.mock import AsyncMock

import pytest
from pyobs.interfaces import IBinning, ICooling, IWindow

from pyobs_flipro import FliProCamera


def test_constructor_defaults() -> None:
    camera = FliProCamera(-20.0)
    assert camera._temp_setpoint == -20.0
    assert camera._cooling_enabled is False
    assert camera._window == (0, 0, 0, 0)
    assert camera._binning == (1, 1)
    assert camera._driver is None
    assert camera._device is None


@pytest.mark.asyncio
async def test_set_window() -> None:
    camera = FliProCamera(-20.0)
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]

    await camera.set_window(10, 20, 100, 200)

    assert camera._window == (10, 20, 100, 200)
    assert camera.comm.set_state.await_args is not None
    interface, state = camera.comm.set_state.await_args.args
    assert interface is IWindow
    assert (state.x, state.y, state.width, state.height) == (10, 20, 100, 200)


@pytest.mark.asyncio
async def test_set_binning() -> None:
    camera = FliProCamera(-20.0)
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]

    await camera.set_binning(2, 3)

    assert camera._binning == (2, 3)
    assert camera.comm.set_state.await_args is not None
    interface, state = camera.comm.set_state.await_args.args
    assert interface is IBinning
    assert (state.x, state.y) == (2, 3)


@pytest.mark.asyncio
async def test_cooling_hardware_requires_driver() -> None:
    camera = FliProCamera(-20.0)
    with pytest.raises(ValueError):
        await camera._set_cooling_hardware(True, -20.0)


@pytest.mark.asyncio
async def test_full_reset_restores_cooling() -> None:
    camera = FliProCamera(-15.0)
    camera.reset = AsyncMock()  # type: ignore[method-assign]
    camera.set_cooling = AsyncMock()  # type: ignore[method-assign]

    await camera.full_reset()

    camera.reset.assert_awaited_once()
    camera.set_cooling.assert_awaited_once_with(True, -15.0)


@pytest.mark.asyncio
async def test_full_reset_skips_cooling_when_no_setpoint() -> None:
    camera = FliProCamera(-15.0)
    camera._temp_setpoint = None
    camera.reset = AsyncMock()  # type: ignore[method-assign]
    camera.set_cooling = AsyncMock()  # type: ignore[method-assign]

    await camera.full_reset()

    camera.reset.assert_awaited_once()
    camera.set_cooling.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_blocking_runs_func_and_returns_true() -> None:
    ran: list[bool] = []

    def fast() -> None:
        ran.append(True)

    assert await FliProCamera(-20.0)._run_blocking(fast) is True
    assert ran == [True]


@pytest.mark.asyncio
async def test_run_blocking_times_out() -> None:
    done = threading.Event()

    def slow() -> None:
        done.wait()

    assert await FliProCamera(-20.0)._run_blocking(slow, timeout=0.01) is False
    done.set()
    await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_run_blocking_reraises() -> None:
    def boom() -> None:
        raise ValueError("boom")

    with pytest.raises(ValueError):
        await FliProCamera(-20.0)._run_blocking(boom)


@pytest.mark.asyncio
async def test_run_blocking_or_raise_returns_value() -> None:
    camera = FliProCamera(-20.0)
    assert await camera._run_blocking_or_raise(lambda: 42) == 42


@pytest.mark.asyncio
async def test_run_blocking_or_raise_reraises() -> None:
    camera = FliProCamera(-20.0)

    def boom() -> int:
        raise ValueError("boom")

    with pytest.raises(ValueError):
        await camera._run_blocking_or_raise(boom)


def make_cooling_camera(sensor: float = 5.0) -> FliProCamera:
    """Camera with a fake driver whose sensor follows the setpoint."""
    from unittest.mock import MagicMock

    camera = FliProCamera(-20.0)
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    state = {"setpoint": 20.0, "temp": sensor}

    def set_point(value: float) -> None:
        state["setpoint"] = value
        state["temp"] = value + 0.5

    driver = MagicMock()
    driver.set_temperature_set_point.side_effect = set_point
    driver.get_temperature_set_point.side_effect = lambda: state["setpoint"]
    driver.get_cooler_duty_cycle.return_value = 30.0
    driver.get_temperatures.side_effect = lambda: (0.0, 10.0, state["temp"])
    camera._driver = driver
    return camera


@pytest.mark.asyncio
async def test_set_cooling_queues_ramp_and_keeps_configured_setpoint() -> None:
    camera = make_cooling_camera()

    await camera.set_cooling(True, 0.0)

    assert camera.cooling_ramping
    assert camera._temp_setpoint == -20.0
    camera._driver.set_temperature_set_point.assert_not_called()  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_ramp_starts_at_sensor_temperature_and_steps_down() -> None:
    camera = make_cooling_camera(sensor=5.0)
    await camera.set_cooling(True, 2.0)

    while camera.cooling_ramping:
        await camera._cooling_tick()

    values = [c.args[0] for c in camera._driver.set_temperature_set_point.call_args_list]  # type: ignore[union-attr]
    assert values == [5.0, 4.0, 3.0, 2.0]
    assert camera._cooling_enabled is True


@pytest.mark.asyncio
async def test_disable_after_cooling_warms_up_then_sets_off_value() -> None:
    camera = make_cooling_camera(sensor=5.0)
    await camera.set_cooling(True, 3.0)
    while camera.cooling_ramping:
        await camera._cooling_tick()
    camera._driver.set_temperature_set_point.reset_mock()  # type: ignore[union-attr]

    await camera.set_cooling(False, None)  # type: ignore[arg-type]
    for _ in range(100):
        if not camera.cooling_ramping:
            break
        await camera._cooling_tick()

    values = [c.args[0] for c in camera._driver.set_temperature_set_point.call_args_list]  # type: ignore[union-attr]
    assert values[0] == 4.0  # raised step by step first
    assert values[-1] == 21.5  # just above the sensor, which follows the setpoint to 20.5 degC
    assert camera._cooling_enabled is False


@pytest.mark.asyncio
async def test_disable_with_warm_ambient_stays_above_sensor() -> None:
    camera = make_cooling_camera(sensor=24.0)  # setpoint is 20 degC, but ambient is warmer
    camera._cooling_enabled = True
    await camera.set_cooling(False, None)  # type: ignore[arg-type]
    while camera.cooling_ramping:
        await camera._cooling_tick()

    values = [c.args[0] for c in camera._driver.set_temperature_set_point.call_args_list]  # type: ignore[union-attr]
    assert values[-1] == 25.0  # not 20 degC, which would cool 4 K below ambient


@pytest.mark.asyncio
async def test_cooler_is_on_when_setpoint_is_below_off_temperature() -> None:
    camera = make_cooling_camera(sensor=-20.0)
    camera._driver.get_temperature_set_point.side_effect = lambda: -20.0  # type: ignore[union-attr]
    assert (await camera._get_cooling_hardware())[0] is True  # e.g. after a restart of the module

    camera._driver.get_temperature_set_point.side_effect = lambda: 20.0  # type: ignore[union-attr]
    assert (await camera._get_cooling_hardware())[0] is False


@pytest.mark.asyncio
async def test_published_cooling_state_is_enabled_when_the_camera_is_already_cold() -> None:
    camera = make_cooling_camera(sensor=-10.0)
    camera._driver.get_temperature_set_point.side_effect = lambda: -10.0  # type: ignore[union-attr]
    await camera._publish_cooling_status()
    assert camera._cooling_enabled is False  # the module wrote nothing, so the flag was never set
    states = [c.args[1] for c in camera.comm.set_state.await_args_list if c.args[0] is ICooling]  # type: ignore[attr-defined]
    assert states[-1].enabled is True and states[-1].setpoint == -10.0

    camera._driver.get_temperature_set_point.side_effect = lambda: 20.0  # type: ignore[union-attr]
    await camera._publish_cooling_status()
    states = [c.args[1] for c in camera.comm.set_state.await_args_list if c.args[0] is ICooling]  # type: ignore[attr-defined]
    assert states[-1].enabled is False


@pytest.mark.asyncio
async def test_poll_cooling_logs_a_failure_once(caplog: pytest.LogCaptureFixture) -> None:
    from unittest.mock import patch

    camera = make_cooling_camera()
    camera._driver.get_temperatures.side_effect = RuntimeError("no camera")  # type: ignore[union-attr]
    with patch(
        "pyobs_flipro.fliprocamera.asyncio.sleep", AsyncMock(side_effect=[None, None, asyncio.CancelledError()])
    ):
        with caplog.at_level("INFO"), pytest.raises(asyncio.CancelledError):
            await camera._poll_cooling()
    assert [r.levelname for r in caplog.records if "cooling status" in r.getMessage()] == ["WARNING"]


@pytest.mark.asyncio
async def test_wait_exposure_does_not_poll_is_available() -> None:
    from unittest.mock import MagicMock

    camera = FliProCamera(-20.0)
    camera._driver = MagicMock()
    camera._driver.is_available.return_value = False  # as on the Kepler without an external trigger

    start = time.monotonic()
    await camera._wait_exposure(asyncio.Event(), 0.05, False)

    assert time.monotonic() - start >= 0.05
    camera._driver.is_available.assert_not_called()


@pytest.mark.asyncio
async def test_wait_exposure_aborts() -> None:
    from unittest.mock import MagicMock

    camera = FliProCamera(-20.0)
    camera._driver = MagicMock()
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    camera._change_exposure_status = AsyncMock()  # type: ignore[method-assign]
    abort = asyncio.Event()
    abort.set()

    start = time.monotonic()
    with pytest.raises(InterruptedError):
        await camera._wait_exposure(abort, 10.0, False)

    assert time.monotonic() - start < 1.0
    camera._driver.stop_exposure.assert_called_once()


@pytest.mark.asyncio
async def test_wait_exposure_abort_still_raises_if_stop_fails() -> None:
    from unittest.mock import MagicMock

    camera = FliProCamera(-20.0)
    camera._driver = MagicMock()
    camera._driver.stop_exposure.side_effect = ValueError("Could not stop exposure.")
    camera._change_exposure_status = AsyncMock()  # type: ignore[method-assign]
    abort = asyncio.Event()
    abort.set()

    with pytest.raises(InterruptedError):
        await camera._wait_exposure(abort, 10.0, False)

    camera._change_exposure_status.assert_awaited()


@pytest.mark.asyncio
async def test_all_sdk_calls_run_on_the_same_thread() -> None:
    camera = FliProCamera(-20.0)

    idents = [await camera._run_blocking_or_raise(threading.get_ident) for _ in range(3)]

    assert len(set(idents)) == 1
    assert idents[0] != threading.get_ident()


@pytest.mark.asyncio
async def test_sdk_calls_run_one_after_the_other() -> None:
    camera = FliProCamera(-20.0)
    order: list[str] = []

    def first() -> None:
        time.sleep(0.05)
        order.append("first")

    def second() -> None:
        order.append("second")

    await asyncio.gather(camera._run_blocking(first), camera._run_blocking(second))

    assert order == ["first", "second"]


@pytest.mark.asyncio
async def test_call_that_timed_out_does_not_break_later_calls() -> None:
    camera = FliProCamera(-20.0)
    done = threading.Event()

    assert await camera._run_blocking(done.wait, timeout=0.01) is False
    done.set()

    assert await camera._run_blocking_or_raise(lambda: 42) == 42


@pytest.mark.asyncio
async def test_open_waits_longer_for_the_connect_than_for_other_calls() -> None:
    import sys
    from unittest.mock import MagicMock, patch

    camera = FliProCamera(-20.0)
    camera.comm.set_capabilities = AsyncMock()  # type: ignore[method-assign]
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    timeouts: list[float] = []

    async def fake(func: object, timeout: float = 5.0) -> None:
        timeouts.append(timeout)
        raise ValueError("stop here")

    camera._run_blocking_or_raise = fake  # type: ignore[assignment,method-assign]
    # open() imports the driver, which needs the camera library and is not available in CI
    fake_driver_module = MagicMock()
    with (
        patch.dict(sys.modules, {"pyobs_flipro.fliprodriver": fake_driver_module}),
        patch("pyobs_flipro.fliprocamera.BaseCamera.open", AsyncMock()),
        pytest.raises(ValueError),
    ):
        await camera.open()

    assert timeouts[0] >= 20.0


@pytest.mark.asyncio
async def test_expose_writes_the_cooler_temperature_to_the_header() -> None:
    import numpy as np

    camera = FliProCamera(-20.0)

    class Driver:
        device = type("D", (), {"friendly_name": "FLI", "serial_number": "1"})()

        def get_frame_size(self) -> int:
            return 4

        def read_exposure(self, size: int) -> object:
            return np.zeros((2, 2), dtype=np.uint16)

        def get_sensor_temperature(self) -> int:
            return -242  # not degC on the KL4040, at a cooler temperature of -10 degC

        def get_temperatures(self) -> tuple[float, float, float]:
            return -59.9, 30.0, -10.0

        def get_temperature_set_point(self) -> float:
            return -10.0

        def get_cooler_duty_cycle(self) -> int:
            return 85

        def __getattr__(self, name: str) -> object:
            return lambda *args: 0

    camera._driver = Driver()  # type: ignore[assignment]
    camera._full_frame = (0, 0, 2, 2)
    camera._window = (0, 0, 2, 2)
    camera._wait_exposure = AsyncMock()  # type: ignore[method-assign]
    camera._change_exposure_status = AsyncMock()  # type: ignore[method-assign]

    image = await camera._expose(0.1, False, asyncio.Event())

    assert image.header["DET-TEMP"] == -10.0
    assert image.header["DET-TBAS"] == 30.0


async def _open_with_fake_driver(camera: FliProCamera) -> None:
    """Runs open() with a fake camera library: the connect step finds one device, other SDK calls go to a fake."""
    import sys
    from unittest.mock import MagicMock, patch

    camera.comm.set_capabilities = AsyncMock()  # type: ignore[method-assign]
    camera._log_device_info = MagicMock()  # type: ignore[method-assign]
    camera._log_capabilities = MagicMock()  # type: ignore[method-assign]
    fake_module = MagicMock()
    fake_module.FliProDriver.list_devices.return_value = [MagicMock()]
    fake_driver = fake_module.FliProDriver.return_value
    fake_driver.get_capabilities.return_value = MagicMock(uiMaxPixelImageWidth=4096, uiMaxPixelImageHeight=4096)
    fake_driver.get_image_area.return_value = (0, 0, 4096, 4096)
    fake_driver.get_binning.return_value = (1, 1)
    fake_driver.get_temperature_set_point.return_value = 20.0
    fake_driver.get_cooler_duty_cycle.return_value = 0.0
    fake_driver.get_temperatures.return_value = (0.0, 20.0, 20.0)
    with (
        patch.dict(sys.modules, {"pyobs_flipro.fliprodriver": fake_module}),
        patch("pyobs_flipro.fliprocamera.BaseCamera.open", AsyncMock()),
    ):
        await camera.open()


@pytest.mark.asyncio
async def test_open_publishes_cooling_and_temperature_state() -> None:
    from pyobs.interfaces import ICooling, ITemperatures

    camera = FliProCamera(-20.0)
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    await _open_with_fake_driver(camera)
    published = [call.args[0] for call in camera.comm.set_state.await_args_list]
    assert ICooling in published and ITemperatures in published


@pytest.mark.asyncio
async def test_open_goes_on_when_the_first_cooling_status_fails(caplog: pytest.LogCaptureFixture) -> None:
    camera = FliProCamera(-20.0)
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    camera._publish_cooling_status = AsyncMock(side_effect=RuntimeError("no temperatures"))  # type: ignore[method-assign]
    with caplog.at_level("WARNING"):
        await _open_with_fake_driver(camera)
    assert any("Could not read the cooling status" in r.getMessage() for r in caplog.records)


def test_base_camera_sends_the_window_as_it_is() -> None:
    camera = FliProCamera(-20.0)
    area, window, crop = camera._hardware_window((10, 20, 100, 200), (2, 2))
    assert area == window == (10, 20, 100, 200) and crop is None
